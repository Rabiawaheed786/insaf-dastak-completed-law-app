from datetime import datetime, timedelta, timezone
import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlmodel import Session, select

# Import conftest before app modules: .env may point at a live database.
from tests.conftest import _tmp, signup
from app.db import engine, seed_roles
from app.models import Role, User


ROLE_NAMES = {"super_admin", "admin", "user"}
CREATED = datetime(2020, 1, 2, 3, 4, 5)
UPDATED = datetime(2021, 2, 3, 4, 5, 6)


def _utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _snapshot(db):
    return {
        row.role: (row.id, row.status, row.created_at, row.updated_at)
        for row in db.exec(select(Role)).all()
    }


@pytest.fixture(autouse=True)
def _only_conftest_sqlite():
    # Autouse runs before client, whose reset drops tables. Never use .env's DB.
    assert engine.url.get_backend_name() == "sqlite"
    assert Path(engine.url.database).resolve() == (Path(_tmp) / "test.db").resolve()


def test_startup_seeds_role_catalogue_fields(client):
    with Session(engine) as db:
        rows = db.exec(select(Role)).all()

    assert len(rows) == 3
    assert {row.role for row in rows} == ROLE_NAMES
    assert len({row.id for row in rows}) == 3
    now = _utcnow()
    for row in rows:
        assert isinstance(row.id, int) and row.id > 0
        assert row.status == "active"
        for timestamp in (row.created_at, row.updated_at):
            assert isinstance(timestamp, datetime)
            assert timestamp.tzinfo is None
            assert now - timedelta(minutes=1) <= timestamp <= now

    assert Role.__tablename__ == "roles"
    assert set(Role.__table__.columns.keys()) == {
        "id", "role", "status", "created_at", "updated_at"
    }
    assert not Role.__table__.foreign_keys
    assert not User.__table__.c.role.foreign_keys
    assert any(
        constraint["name"] == "uq_roles_role" and constraint["column_names"] == ["role"]
        for constraint in sa.inspect(engine).get_unique_constraints("roles")
    )


@pytest.mark.parametrize("dialect", ["postgresql", "sqlite"])
def test_role_creation_enables_rls_only_on_postgresql(dialect):
    statements = []

    def capture(statement, *args, **kwargs):
        statements.append(str(statement.compile(dialect=mock_engine.dialect)))

    mock_engine = sa.create_mock_engine(f"{dialect}://", capture)
    Role.__table__.create(mock_engine, checkfirst=False)
    rls = [statement for statement in statements if "ROW LEVEL SECURITY" in statement]
    assert rls == (["ALTER TABLE roles ENABLE ROW LEVEL SECURITY"] if dialect == "postgresql" else [])


@pytest.mark.parametrize("name", sorted(ROLE_NAMES))
def test_role_name_is_unique(client, name):
    with Session(engine) as db:
        before = _snapshot(db)
        db.add(Role(role=name, status="inactive"))
        with pytest.raises(sa.exc.IntegrityError):
            db.commit()
        db.rollback()
        assert _snapshot(db) == before


def test_role_server_defaults_work_without_orm(client):
    before = _utcnow().replace(microsecond=0)
    with engine.begin() as connection:
        connection.execute(sa.text("INSERT INTO roles (role) VALUES ('auditor')"))

    with Session(engine) as db:
        row = db.exec(select(Role).where(Role.role == "auditor")).one()
        assert isinstance(row.id, int)
        assert row.status == "active"
        assert before <= row.created_at <= _utcnow()
        assert before <= row.updated_at <= _utcnow()


@pytest.mark.parametrize("existing_name", sorted(ROLE_NAMES))
def test_partial_and_repeated_seeding_preserves_existing_rows(client, existing_name):
    with Session(engine) as db:
        db.execute(sa.delete(Role))
        db.add_all([
            Role(id=41, role=existing_name, status="inactive",
                 created_at=CREATED, updated_at=UPDATED),
            Role(id=73, role="auditor", status="inactive",
                 created_at=CREATED, updated_at=UPDATED),
        ])
        db.commit()
        original = _snapshot(db)
        seed_roles(db)

    # A fresh session checks that the seeder committed, not merely flushed.
    with Session(engine) as db:
        first = _snapshot(db)
        assert set(first) == ROLE_NAMES | {"auditor"}
        for name, fields in original.items():
            assert first[name] == fields
        for name in ROLE_NAMES - {existing_name}:
            assert first[name][1] == "active"
            assert first[name][2] > UPDATED
            assert first[name][3] > UPDATED
        seed_roles(db)
        seed_roles(db)

    with Session(engine) as db:
        assert _snapshot(db) == first


def test_seeding_recovers_from_duplicate_after_stale_lookup(client, monkeypatch):
    with Session(engine) as db:
        original = _snapshot(db)
        real_exec = db.exec
        first_lookup = True

        def stale_once(statement, *args, **kwargs):
            nonlocal first_lookup
            if first_lookup:
                first_lookup = False
                # A stale lookup forces a real unique-constraint failure inside the savepoint.
                return real_exec(select(Role).where(Role.id == -1))
            return real_exec(statement, *args, **kwargs)

        monkeypatch.setattr(db, "exec", stale_once)
        db.add(Role(role="auditor", status="inactive"))
        seed_roles(db)
        assert not first_lookup

    with Session(engine) as db:
        after = _snapshot(db)
        assert set(after) == ROLE_NAMES | {"auditor"}
        assert after["auditor"][1] == "inactive"
        for name, fields in original.items():
            assert after[name] == fields


def test_orm_update_advances_updated_at_only(client):
    with Session(engine) as db:
        role = db.exec(select(Role).where(Role.role == "admin")).one()
        role.created_at = CREATED
        role.updated_at = UPDATED
        db.commit()
        role_id = role.id

        before = _utcnow()
        role.status = "inactive"
        db.commit()
        after = _utcnow()

    with Session(engine) as db:
        role = db.get(Role, role_id)
        assert role.role == "admin"
        assert role.status == "inactive"
        assert role.created_at == CREATED
        assert role.updated_at > UPDATED
        assert before <= role.updated_at <= after
        assert role.updated_at.tzinfo is None


@pytest.mark.parametrize("catalogue_state", ["active", "inactive", "absent"])
def test_signup_role_and_auth_do_not_depend_on_catalogue(client, catalogue_state):
    with Session(engine) as db:
        role = db.exec(select(Role).where(Role.role == "user")).one()
        if catalogue_state == "absent":
            db.delete(role)
        else:
            role.status = catalogue_state
        db.commit()
        catalogue = _snapshot(db)

    response = signup(client)
    assert response.status_code == 201
    assert response.json()["role"] == "user"
    user_id = response.json()["id"]
    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["role"] == "user"
    assert client.get("/api/admin/users").status_code == 403

    with Session(engine) as db:
        user = db.get(User, user_id)
        assert user.role == "user"
        assert isinstance(user.role, str)
        assert _snapshot(db) == catalogue


@pytest.fixture
def roles_migration():
    path = Path(__file__).resolve().parents[1] / "migrations" / "versions" / "0012_roles.py"
    spec = importlib.util.spec_from_file_location("roles_migration_0012", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def migration_connection():
    # Never load Alembic env.py/config: this connection is independent of app/.env.
    memory_engine = sa.create_engine("sqlite:///:memory:")
    try:
        with memory_engine.begin() as connection:
            sentinel = sa.Table(
                "unrelated_sentinel", sa.MetaData(),
                sa.Column("id", sa.Integer, primary_key=True),
                sa.Column("payload", sa.String, nullable=False),
            )
            sentinel.create(connection)
            connection.execute(sentinel.insert().values(id=7, payload="keep me"))
            with Operations.context(MigrationContext.configure(connection)):
                yield connection
    finally:
        memory_engine.dispose()


def _migration_rows(connection):
    roles = sa.Table("roles", sa.MetaData(), autoload_with=connection)
    return {
        row["role"]: dict(row)
        for row in connection.execute(sa.select(roles)).mappings()
    }


def _assert_sentinel(connection):
    assert connection.execute(
        sa.text("SELECT id, payload FROM unrelated_sentinel")
    ).all() == [(7, "keep me")]


def test_migration_creates_only_roles_and_repeat_is_noop(roles_migration, migration_connection):
    connection = migration_connection
    before = _utcnow()
    roles_migration.upgrade()
    after = _utcnow()
    assert set(sa.inspect(connection).get_table_names()) == {"roles", "unrelated_sentinel"}
    rows = _migration_rows(connection)
    assert set(rows) == ROLE_NAMES
    assert len({row["id"] for row in rows.values()}) == 3
    for row in rows.values():
        assert isinstance(row["id"], int) and row["id"] > 0
        assert row["status"] == "active"
        assert before <= row["created_at"] <= after
        assert before <= row["updated_at"] <= after
        assert row["created_at"].tzinfo is None
        assert row["updated_at"].tzinfo is None

    inspector = sa.inspect(connection)
    columns = {column["name"]: column for column in inspector.get_columns("roles")}
    assert set(columns) == {"id", "role", "status", "created_at", "updated_at"}
    assert isinstance(columns["id"]["type"], sa.Integer)
    assert isinstance(columns["role"]["type"], sa.String)
    assert inspector.get_pk_constraint("roles")["constrained_columns"] == ["id"]
    assert all(not column["nullable"] for column in columns.values())
    assert inspector.get_foreign_keys("roles") == []
    assert inspector.get_unique_constraints("roles") == [
        {"name": "uq_roles_role", "column_names": ["role"]}
    ]
    for name in ("status", "created_at", "updated_at"):
        assert columns[name]["default"] is not None

    roles_migration.upgrade()
    assert _migration_rows(connection) == rows
    _assert_sentinel(connection)


def test_migration_enforces_uniqueness_and_server_defaults(roles_migration, migration_connection):
    connection = migration_connection
    roles_migration.upgrade()
    before = _utcnow().replace(microsecond=0)
    connection.execute(sa.text("INSERT INTO roles (role) VALUES ('auditor')"))
    row = _migration_rows(connection)["auditor"]
    assert isinstance(row["id"], int)
    assert row["status"] == "active"
    assert before <= row["created_at"] <= _utcnow()
    assert before <= row["updated_at"] <= _utcnow()
    original = _migration_rows(connection)

    for name in ROLE_NAMES | {"auditor"}:
        with pytest.raises(sa.exc.IntegrityError):
            with connection.begin_nested():
                connection.execute(
                    sa.text("INSERT INTO roles (role) VALUES (:role)"), {"role": name}
                )
    assert _migration_rows(connection) == original
    _assert_sentinel(connection)


@pytest.mark.parametrize("existing_name", sorted(ROLE_NAMES))
def test_migration_fills_partial_catalogue_without_changing_rows(
    roles_migration, migration_connection, existing_name
):
    connection = migration_connection
    Role.__table__.create(connection)
    connection.execute(Role.__table__.insert(), [
        {"id": 41, "role": existing_name, "status": "inactive",
         "created_at": CREATED, "updated_at": UPDATED},
        {"id": 73, "role": "auditor", "status": "inactive",
         "created_at": CREATED, "updated_at": UPDATED},
    ])
    original = _migration_rows(connection)
    roles_migration.upgrade()
    first = _migration_rows(connection)
    assert set(first) == ROLE_NAMES | {"auditor"}
    for name, row in original.items():
        assert first[name] == row
    for name in ROLE_NAMES - {existing_name}:
        assert first[name]["status"] == "active"
        assert first[name]["created_at"] > UPDATED
        assert first[name]["updated_at"] > UPDATED

    roles_migration.upgrade()
    assert _migration_rows(connection) == first
    assert set(sa.inspect(connection).get_table_names()) == {"roles", "unrelated_sentinel"}
    _assert_sentinel(connection)


def test_migration_downgrade_preserves_unrelated_table(roles_migration, migration_connection):
    connection = migration_connection
    before = sa.inspect(connection).get_columns("unrelated_sentinel")
    roles_migration.upgrade()
    roles_migration.downgrade()
    assert sa.inspect(connection).get_table_names() == ["unrelated_sentinel"]
    after = sa.inspect(connection).get_columns("unrelated_sentinel")
    assert [(c["name"], str(c["type"]), c["nullable"]) for c in after] == [
        (c["name"], str(c["type"]), c["nullable"]) for c in before
    ]
    _assert_sentinel(connection)
