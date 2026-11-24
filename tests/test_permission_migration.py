import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from tests import conftest
from app.models import RolePermission
from app.permissions import DEFAULT_PERMISSIONS, FLAGS


def _load_migration(name):
    path = Path(__file__).resolve().parents[1] / "migrations" / "versions" / name
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def migration_db():
    engine = sa.create_engine("sqlite:///:memory:")
    try:
        with engine.begin() as connection:
            connection.execute(sa.text("PRAGMA foreign_keys=ON"))
            connection.execute(sa.text("CREATE TABLE sentinel (id INTEGER PRIMARY KEY)"))
            connection.execute(sa.text("INSERT INTO sentinel VALUES (42)"))
            with Operations.context(MigrationContext.configure(connection)):
                _load_migration("0012_roles.py").upgrade()
                yield connection, _load_migration("0013_role_permissions.py")
    finally:
        engine.dispose()


def test_migration_schema_and_default_matrix(migration_db):
    connection, migration = migration_db
    migration.upgrade()
    inspector = sa.inspect(connection)
    columns = inspector.get_columns("role_permissions")
    assert {column["name"] for column in columns} == set(RolePermission.__table__.columns.keys())
    assert all(not column["nullable"] for column in columns)
    assert inspector.get_pk_constraint("role_permissions")["constrained_columns"] == ["id"]
    fk = inspector.get_foreign_keys("role_permissions")
    assert len(fk) == 1
    assert fk[0]["constrained_columns"] == ["role_id"]
    assert fk[0]["referred_table"] == "roles"
    assert fk[0]["referred_columns"] == ["id"]
    assert inspector.get_unique_constraints("role_permissions") == [
        {"name": "uq_role_permissions_role_module", "column_names": ["role_id", "module"]}
    ]
    rows = connection.execute(sa.text(
        "SELECT r.role, p.* FROM role_permissions p JOIN roles r ON r.id = p.role_id"
    )).mappings().all()
    assert len(rows) == 15
    for row in rows:
        assert tuple(bool(row[flag]) for flag in FLAGS) == DEFAULT_PERMISSIONS[row["role"]][row["module"]]
        assert row["created_at"] and row["updated_at"]


def test_migration_idempotent_preserves_customized_permissions(migration_db):
    connection, migration = migration_db
    migration.upgrade()
    connection.execute(sa.text("UPDATE role_permissions SET can_view = false, updated_at = '2020-01-01' "
                               "WHERE module = 'documents'"))
    connection.execute(sa.text("DELETE FROM role_permissions WHERE id = "
                               "(SELECT MIN(id) FROM role_permissions WHERE module = 'dashboard')"))
    old = dict(connection.execute(sa.text("SELECT id, updated_at FROM role_permissions")).all())
    migration.upgrade()
    migration.upgrade()
    assert connection.scalar(sa.text("SELECT COUNT(*) FROM role_permissions")) == 15
    assert connection.scalar(sa.text("SELECT COUNT(*) FROM role_permissions WHERE module = 'documents' AND can_view")) == 0
    new = dict(connection.execute(sa.text("SELECT id, updated_at FROM role_permissions")).all())
    assert all(new[row_id] == timestamp for row_id, timestamp in old.items())


def test_migration_constraints_and_deny_by_default(migration_db):
    connection, migration = migration_db
    migration.upgrade()
    role_id = connection.scalar(sa.text("SELECT id FROM roles WHERE role = 'user'"))
    with pytest.raises(sa.exc.IntegrityError), connection.begin_nested():
        connection.execute(sa.text("INSERT INTO role_permissions (role_id, module) VALUES (:role, 'documents')"),
                           {"role": role_id})
    with pytest.raises(sa.exc.IntegrityError), connection.begin_nested():
        connection.execute(sa.text("INSERT INTO role_permissions (role_id, module) VALUES (-1, 'documents')"))
    connection.execute(sa.text("INSERT INTO role_permissions (role_id, module) VALUES (:role, 'future_module')"),
                       {"role": role_id})
    row = connection.execute(sa.text("SELECT * FROM role_permissions WHERE module = 'future_module'")).mappings().one()
    assert all(not row[flag] for flag in FLAGS)
    assert row["created_at"] and row["updated_at"]


def test_downgrade_preserves_roles_and_unrelated_tables(migration_db):
    connection, migration = migration_db
    before = connection.execute(sa.text("SELECT * FROM roles ORDER BY id")).all()
    migration.upgrade()
    migration.downgrade()
    assert sa.inspect(connection).get_table_names() == ["roles", "sentinel"]
    assert connection.execute(sa.text("SELECT * FROM roles ORDER BY id")).all() == before
    assert connection.scalar(sa.text("SELECT id FROM sentinel")) == 42


@pytest.mark.parametrize("dialect", ["postgresql", "sqlite"])
def test_permission_table_rls_sql(dialect):
    statements = []

    def capture(statement, *args, **kwargs):
        statements.append(str(statement.compile(dialect=engine.dialect)))

    engine = sa.create_mock_engine(f"{dialect}://", capture)
    RolePermission.__table__.create(engine, checkfirst=False)
    rls = [statement for statement in statements if "ROW LEVEL SECURITY" in statement]
    assert rls == (["ALTER TABLE role_permissions ENABLE ROW LEVEL SECURITY"] if dialect == "postgresql" else [])


def _upgrade_through_0014(connection):
    _load_migration("0012_roles.py").upgrade()
    _load_migration("0013_role_permissions.py").upgrade()
    migration = _load_migration("0014_user_role_link_and_rbac_modules.py")
    migration.upgrade()
    return migration


@pytest.fixture
def users_migration_db():
    engine = sa.create_engine("sqlite:///:memory:")
    try:
        with engine.begin() as connection:
            connection.execute(sa.text("PRAGMA foreign_keys=ON"))
            connection.execute(sa.text("CREATE TABLE sentinel (id INTEGER PRIMARY KEY)"))
            connection.execute(sa.text("INSERT INTO sentinel VALUES (42)"))
            with Operations.context(MigrationContext.configure(connection)):
                yield connection
    finally:
        engine.dispose()


def _create_users(connection, rows):
    connection.execute(sa.text(
        "CREATE TABLE users (id INTEGER PRIMARY KEY, email VARCHAR NOT NULL, role VARCHAR NOT NULL)"
    ))
    for user_id, email, role in rows:
        connection.execute(sa.text("INSERT INTO users (id, email, role) VALUES (:id, :email, :role)"),
                           {"id": user_id, "email": email, "role": role})


def test_0014_adds_role_id_and_backfills_matching_roles(users_migration_db):
    connection = users_migration_db
    _create_users(connection, [
        (1, "root@example.com", "super_admin"),
        (2, "admin@example.com", "admin"),
        (3, "user@example.com", "user"),
        (4, "ghost@example.com", "unknown_role"),
    ])
    _upgrade_through_0014(connection)

    inspector = sa.inspect(connection)
    columns = {column["name"]: column for column in inspector.get_columns("users")}
    assert "role_id" in columns and columns["role_id"]["nullable"]
    assert "ix_users_role_id" in {index["name"] for index in inspector.get_indexes("users")}
    roles = dict(connection.execute(sa.text("SELECT role, id FROM roles")).all())
    links = dict(connection.execute(sa.text("SELECT id, role_id FROM users")).all())
    assert links == {1: roles["super_admin"], 2: roles["admin"], 3: roles["user"], 4: None}
    assert connection.scalar(sa.text("SELECT id FROM sentinel")) == 42


def test_0014_keeps_existing_role_links_and_adds_new_modules(users_migration_db):
    connection = users_migration_db
    _create_users(connection, [(1, "user@example.com", "user")])
    _load_migration("0012_roles.py").upgrade()
    _load_migration("0013_role_permissions.py").upgrade()
    connection.execute(sa.text("ALTER TABLE users ADD COLUMN role_id INTEGER"))
    # A pre-existing manual link must survive the backfill.
    connection.execute(sa.text("UPDATE users SET role = 'admin' WHERE id = 1"))
    connection.execute(sa.text("UPDATE users SET role_id = (SELECT id FROM roles WHERE role = 'user') WHERE id = 1"))
    connection.execute(sa.text("UPDATE role_permissions SET can_view = false, updated_at = '2020-01-01' "
                               "WHERE module = 'documents'"))
    existing = {
        row["id"]: row["updated_at"] for row in connection.execute(sa.text(
            "SELECT id, updated_at FROM role_permissions "
            "WHERE module NOT IN ('knowledge_base', 'requests')"
        )).mappings()
    }

    migration = _load_migration("0014_user_role_link_and_rbac_modules.py")
    migration.upgrade()
    migration.upgrade()

    assert connection.scalar(sa.text("SELECT COUNT(*) FROM role_permissions")) == 21
    assert connection.scalar(sa.text("SELECT role_id FROM users WHERE id = 1")) == \
        connection.scalar(sa.text("SELECT id FROM roles WHERE role = 'user'"))
    rows = connection.execute(sa.text(
        "SELECT r.role, p.module, p.can_view, p.can_create, p.can_edit, p.can_delete "
        "FROM role_permissions p JOIN roles r ON r.id = p.role_id "
        "WHERE p.module IN ('knowledge_base', 'requests')"
    )).mappings().all()
    assert {(row["role"], row["module"]) for row in rows} == {
        (role, module) for role in ("super_admin", "admin", "user")
        for module in ("knowledge_base", "requests")
    }
    for row in rows:
        assert tuple(bool(row[flag]) for flag in FLAGS) == \
            DEFAULT_PERMISSIONS[row["role"]][row["module"]]
    current = {
        row["id"]: row["updated_at"] for row in connection.execute(sa.text(
            "SELECT id, updated_at FROM role_permissions WHERE id IN :ids"
        ).bindparams(sa.bindparam("ids", expanding=True)), {"ids": list(existing)}).mappings()
    }
    assert current == existing
    assert connection.scalar(sa.text("SELECT id FROM sentinel")) == 42


def test_0014_downgrade_removes_only_new_modules_and_role_link(users_migration_db):
    connection = users_migration_db
    _create_users(connection, [(1, "user@example.com", "user")])
    migration = _upgrade_through_0014(connection)
    keep = connection.execute(sa.text(
        "SELECT * FROM role_permissions WHERE module NOT IN ('knowledge_base', 'requests') ORDER BY id"
    )).all()

    migration.downgrade()

    assert connection.scalar(sa.text("SELECT COUNT(*) FROM role_permissions")) == 15
    assert connection.execute(sa.text(
        "SELECT * FROM role_permissions ORDER BY id"
    )).all() == keep
    assert "role_id" not in {column["name"] for column in sa.inspect(connection).get_columns("users")}
    assert connection.scalar(sa.text("SELECT COUNT(*) FROM users")) == 1
    assert connection.scalar(sa.text("SELECT id FROM sentinel")) == 42
