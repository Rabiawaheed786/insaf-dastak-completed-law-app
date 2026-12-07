import json
import os
from datetime import datetime, timedelta
from pathlib import Path

# This must precede every app import: the project's .env points at a live DB.
from tests import conftest

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.auth import COOKIE
from app.config import settings
from app.db import engine
from app.main import app
from app.models import AuditLog, AuthSession, Role, RolePermission, User, utcnow
from app.permissions import seed_role_permissions
from app.security import token_hash


MODULES = ("dashboard", "documents", "rag_chat", "users", "roles_permissions",
           "knowledge_base", "requests", "login_logs")
FLAGS = ("can_view", "can_create", "can_edit", "can_delete")
ALL_TRUE = dict.fromkeys(FLAGS, True)
ALL_FALSE = dict.fromkeys(FLAGS, False)
# Independent expectations, deliberately not imported from the implementation.
EXPECTED = {
    "super_admin": {module: (True, True, True, True) for module in MODULES},
    "admin": {
        "dashboard": (True, False, False, False),
        "documents": (True, True, True, True),
        "rag_chat": (True, True, True, True),
        "users": (True, True, True, True),
        "roles_permissions": (True, False, False, False),
        "knowledge_base": (True, True, True, True),
        "requests": (True, True, True, True),
        "login_logs": (True, False, False, False),
    },
    "user": {
        "dashboard": (False, False, False, False),
        "documents": (True, False, False, False),
        "rag_chat": (True, True, False, False),
        "users": (False, False, False, False),
        "roles_permissions": (False, False, False, False),
        "knowledge_base": (True, False, False, False),
        "requests": (True, True, False, False),
        "login_logs": (False, False, False, False),
    },
}
CATALOGUE = "/api/admin/role-permissions"
CREATED = datetime(2020, 1, 2, 3, 4, 5)
UPDATED = datetime(2021, 2, 3, 4, 5, 6)


def _assert_isolated_database():
    expected = (Path(conftest._tmp) / "test.db").resolve()
    assert engine is conftest.engine
    for url in (engine.url, sa.engine.make_url(settings.database_url),
                sa.engine.make_url(os.environ["DATABASE_URL"])):
        assert url.get_backend_name() == "sqlite", "Refusing non-test database access"
        assert Path(url.database).resolve() == expected, "Refusing non-conftest database access"
    assert Path(os.environ["UPLOAD_DIR"]).resolve() == (Path(conftest._tmp) / "uploads").resolve()
    assert settings.scheduler_enabled is False


# Fail during collection, before conftest.client can call metadata.drop_all().
_assert_isolated_database()


@pytest.fixture(autouse=True)
def _only_conftest_sqlite():
    # Autouse also rechecks before each function-scoped client/reset fixture.
    _assert_isolated_database()
    assert not app.dependency_overrides, "These tests require real session authentication"


def _role_id(name):
    with Session(engine) as db:
        return db.exec(select(Role).where(Role.role == name)).one().id


def _permission(db, role_id, module="roles_permissions"):
    return db.exec(select(RolePermission).where(
        RolePermission.role_id == role_id, RolePermission.module == module,
    )).one()


def _set_user_role(user_id, role):
    _assert_isolated_database()
    with Session(engine) as db:
        user = db.get(User, user_id)
        assert user is not None
        user.role = role
        db.commit()


def _sign_in(client, role, email="permissions@example.com"):
    response = conftest.signup(client, email=email)
    assert response.status_code == 201
    user_id = response.json()["id"]
    _set_user_role(user_id, role)
    token = client.cookies.get(COOKIE)
    assert token
    with Session(engine) as db:
        session = db.exec(select(AuthSession).where(
            AuthSession.token_hash == token_hash(token),
        )).one()
        assert session.user_id == user_id and session.expires_at > utcnow()
    me = client.get("/api/auth/me")
    assert me.status_code == 200 and me.json()["role"] == role
    return user_id


@pytest.fixture
def super_admin(client):
    return _sign_in(client, "super_admin")


def _url(role_id, module="documents"):
    return f"/api/admin/roles/{role_id}/permissions/{module}"


def _snapshot():
    with Session(engine) as db:
        return {
            "roles": {row.id: row.model_dump() for row in db.exec(select(Role)).all()},
            "permissions": {
                (row.role_id, row.module): row.model_dump()
                for row in db.exec(select(RolePermission)).all()
            },
            "audits": [row.model_dump() for row in db.exec(select(AuditLog).order_by(AuditLog.id)).all()],
        }


def _assert_failure(client, method, url, status, code=None, **kwargs):
    before = _snapshot()
    response = client.request(method, url, **kwargs)
    assert response.status_code == status, response.text
    if code is not None:
        assert response.json()["detail"]["code"] == code
    # Includes every permission, role, timestamp and audit, not just the target.
    assert _snapshot() == before
    return response


def _assert_both_denied(client, status=403, code="forbidden", **kwargs):
    _assert_failure(client, "GET", CATALOGUE, status, code, **kwargs)
    _assert_failure(client, "PUT", _url(_role_id("user")), status, code,
                    json=ALL_TRUE, **kwargs)


def test_startup_seeds_exact_permission_matrix(client):
    with Session(engine) as db:
        roles = {row.id: row.role for row in db.exec(select(Role)).all()}
        rows = db.exec(select(RolePermission)).all()
    assert set(roles.values()) == set(EXPECTED)
    assert len(rows) == 24 and len({row.id for row in rows}) == 24
    assert {(roles[row.role_id], row.module) for row in rows} == {
        (role, module) for role in EXPECTED for module in MODULES
    }
    now = utcnow()
    for row in rows:
        assert isinstance(row.id, int) and row.id > 0
        assert tuple(getattr(row, flag) for flag in FLAGS) == EXPECTED[roles[row.role_id]][row.module]
        assert all(type(getattr(row, flag)) is bool for flag in FLAGS)
        for stamp in (row.created_at, row.updated_at):
            assert isinstance(stamp, datetime) and stamp.tzinfo is None
            assert now - timedelta(minutes=1) <= stamp <= now
    assert _snapshot()["audits"] == []


def test_permission_schema_and_composite_uniqueness(client):
    assert RolePermission.__tablename__ == "role_permissions"
    inspector = sa.inspect(engine)
    columns = {column["name"]: column for column in inspector.get_columns("role_permissions")}
    assert set(columns) == {"id", "role_id", "module", *FLAGS, "created_at", "updated_at"}
    assert all(not column["nullable"] for column in columns.values())
    assert isinstance(columns["id"]["type"], sa.Integer)
    assert isinstance(columns["role_id"]["type"], sa.Integer)
    assert isinstance(columns["module"]["type"], sa.String)
    assert inspector.get_pk_constraint("role_permissions")["constrained_columns"] == ["id"]
    foreign_keys = inspector.get_foreign_keys("role_permissions")
    assert len(foreign_keys) == 1
    assert foreign_keys[0]["constrained_columns"] == ["role_id"]
    assert foreign_keys[0]["referred_table"] == "roles"
    assert foreign_keys[0]["referred_columns"] == ["id"]
    assert any(set(item["column_names"]) == {"role_id", "module"}
               for item in inspector.get_unique_constraints("role_permissions"))
    for flag in FLAGS:
        assert isinstance(columns[flag]["type"], sa.Boolean)
        assert columns[flag]["default"] is not None
    for field in ("created_at", "updated_at"):
        assert isinstance(columns[field]["type"], sa.DateTime)
        assert columns[field]["default"] is not None

    before = _snapshot()
    with Session(engine) as db:
        db.add(RolePermission(role_id=_role_id("admin"), module="documents"))
        with pytest.raises(sa.exc.IntegrityError):
            db.commit()
        db.rollback()
    assert _snapshot() == before


def test_permission_python_and_server_defaults_are_false(client):
    with Session(engine) as db:
        role = Role(role="auditor")
        db.add(role)
        db.commit()
        db.refresh(role)
        role_id = role.id
        row = RolePermission(role_id=role_id, module="dashboard")
        assert all(getattr(row, flag) is False for flag in FLAGS)
        db.add(row)
        db.commit()

    before = utcnow().replace(microsecond=0)
    # Raw SQL bypasses Python defaults, exercising actual database defaults.
    with engine.begin() as connection:
        connection.execute(sa.text(
            "INSERT INTO role_permissions (role_id, module) VALUES (:role_id, :module)"
        ), {"role_id": role_id, "module": "documents"})
    with Session(engine) as db:
        for module in ("dashboard", "documents"):
            row = _permission(db, role_id, module)
            assert all(getattr(row, flag) is False for flag in FLAGS)
            assert isinstance(row.id, int)
            assert row.created_at is not None and row.updated_at is not None
        raw_row = _permission(db, role_id, "documents")
        assert before <= raw_row.created_at <= utcnow()
        assert before <= raw_row.updated_at <= utcnow()


@pytest.mark.parametrize("dialect", ["postgresql", "sqlite"])
def test_permission_create_hook_enables_rls_only_on_postgresql(dialect):
    statements = []

    def capture(statement, *args, **kwargs):
        statements.append(str(statement.compile(dialect=mock_engine.dialect)))

    # SQL compilation only: no PostgreSQL driver, socket or live DB connection.
    mock_engine = sa.create_mock_engine(f"{dialect}://", capture)
    RolePermission.__table__.create(mock_engine, checkfirst=False)
    rls = [statement for statement in statements if "ROW LEVEL SECURITY" in statement]
    assert rls == (["ALTER TABLE role_permissions ENABLE ROW LEVEL SECURITY"]
                   if dialect == "postgresql" else [])


@pytest.mark.parametrize("role", ["super_admin", "admin"])
def test_get_returns_modules_and_nested_permissions_without_writes(client, role):
    _sign_in(client, role)
    before = _snapshot()
    response = client.get(CATALOGUE)
    assert response.status_code == 200
    payload = response.json()
    assert set(payload) == {"modules", "roles"}
    assert payload["modules"] == list(MODULES)
    assert len(payload["roles"]) == 3
    assert {item["role"] for item in payload["roles"]} == set(EXPECTED)
    with Session(engine) as db:
        for item in payload["roles"]:
            assert set(item) == {"id", "role", "status", "permissions"}
            assert item["id"] == _role_id(item["role"])
            assert item["status"] == "active"
            assert len(item["permissions"]) == 8
            assert {row["module"] for row in item["permissions"]} == set(MODULES)
            for row in item["permissions"]:
                assert row["role_id"] == item["id"]
                assert row == _permission(db, item["id"], row["module"]).model_dump(mode="json")
                assert tuple(row[flag] for flag in FLAGS) == EXPECTED[item["role"]][row["module"]]
    assert _snapshot() == before


@pytest.mark.parametrize("role", ["admin", "user", "lawyer", "unknown"])
def test_default_roles_cannot_write_and_only_admin_can_view(client, role):
    _sign_in(client, role)
    if role == "admin":
        assert client.get(CATALOGUE).status_code == 200
        _assert_failure(client, "PUT", _url(_role_id("user")), 403, "forbidden", json=ALL_TRUE)
    else:
        _assert_both_denied(client)


@pytest.mark.parametrize("session_state", ["missing", "forged", "expired", "revoked"])
def test_both_endpoints_require_a_valid_server_session(client, session_state):
    if session_state != "missing":
        _sign_in(client, "super_admin")
        if session_state == "forged":
            client.cookies.clear()
            client.cookies.set(COOKIE, "forged-super-admin-session")
        else:
            with Session(engine) as db:
                row = db.exec(select(AuthSession)).one()
                if session_state == "expired":
                    row.expires_at = CREATED
                else:
                    db.delete(row)
                db.commit()
    _assert_both_denied(client, 401, "not_logged_in")


@pytest.mark.parametrize("authenticated", [False, True], ids=["anonymous", "ordinary-user"])
def test_forged_identity_claims_and_bearer_token_cannot_elevate(client, authenticated):
    super_id = _sign_in(client, "super_admin")
    super_token = client.cookies.get(COOKIE)
    client.cookies.clear()
    if authenticated:
        _sign_in(client, "user", email="ordinary@example.com")
    client.cookies.set("role", "super_admin")
    client.cookies.set("user_id", str(super_id))
    headers = {"X-Role": "super_admin", "X-User-Role": "super_admin",
               "X-User-Id": str(super_id), "Authorization": f"Bearer {super_token}"}
    params = {"role": "super_admin", "user_id": super_id, "actor_id": super_id}
    _assert_both_denied(client, 403 if authenticated else 401,
                        "forbidden" if authenticated else "not_logged_in",
                        headers=headers, params=params)


def test_signup_cannot_forge_a_privileged_role(client):
    response = client.post("/api/auth/signup", json={
        "email": "forged@example.com", "password": "strongpass1",
        "role": "super_admin", "permissions": ALL_TRUE,
    })
    assert response.status_code == 201 and response.json()["role"] == "user"
    with Session(engine) as db:
        assert db.get(User, response.json()["id"]).role == "user"
    _assert_both_denied(client)


@pytest.mark.parametrize("headers", [
    {"Origin": "https://attacker.invalid"},
    {"Sec-Fetch-Site": "cross-site"},
    {"Origin": "http://testserver", "Sec-Fetch-Site": "cross-site"},
], ids=["foreign-origin", "cross-site", "cross-site-with-matching-origin"])
def test_csrf_rejects_even_authenticated_super_admin(client, super_admin, headers):
    _assert_failure(client, "PUT", _url(_role_id("user")), 403, "csrf_blocked",
                    json=ALL_TRUE, headers=headers)


@pytest.mark.parametrize("role", ["super_admin", "admin"])
@pytest.mark.parametrize("state", ["inactive", "disabled", "absent"])
def test_missing_or_disabled_role_denies_existing_session_immediately(client, role, state):
    _sign_in(client, role)
    assert client.get(CATALOGUE).status_code == 200
    token = client.cookies.get(COOKIE)
    role_id = _role_id(role)
    with Session(engine) as db:
        row = db.get(Role, role_id)
        if state == "absent":
            # Delete children first so this setup never relies on SQLite's FK setting.
            db.execute(sa.delete(RolePermission).where(RolePermission.role_id == role_id))
            db.delete(row)
        else:
            row.status = state
        db.commit()
    assert client.get("/api/auth/me").status_code == 200
    assert client.cookies.get(COOKIE) == token
    _assert_both_denied(client)


def test_user_role_change_is_effective_without_reauthentication(client, super_admin):
    token = client.cookies.get(COOKIE)
    assert client.get(CATALOGUE).status_code == 200
    _set_user_role(super_admin, "unknown")
    _assert_both_denied(client)
    assert client.cookies.get(COOKIE) == token


@pytest.mark.parametrize("role", ["admin", "user"])
def test_database_edit_grant_alone_does_not_replace_super_admin_check(client, role):
    _sign_in(client, role)
    with Session(engine) as db:
        row = _permission(db, _role_id(role))
        for flag in FLAGS:
            setattr(row, flag, True)
        db.commit()
    # The DB permission dependency succeeds, but require_super_admin must still fail.
    assert client.get(CATALOGUE).status_code == 200
    _assert_failure(client, "PUT", _url(_role_id("user")), 403, "forbidden", json=ALL_TRUE)


@pytest.mark.parametrize("removed", ["view", "edit", "row"])
def test_super_admin_has_no_bypass_for_missing_database_grants(client, super_admin, removed):
    assert client.get(CATALOGUE).status_code == 200
    with Session(engine) as db:
        row = _permission(db, _role_id("super_admin"))
        if removed == "row":
            db.delete(row)
        else:
            setattr(row, f"can_{removed}", False)
        db.commit()
    if removed in ("view", "row"):
        _assert_failure(client, "GET", CATALOGUE, 403, "forbidden")
    else:
        assert client.get(CATALOGUE).status_code == 200
    if removed in ("edit", "row"):
        _assert_failure(client, "PUT", _url(_role_id("user")), 403, "forbidden", json=ALL_TRUE)
    else:
        # PUT needs edit, not view; other modules' grants cannot authorize GET.
        assert client.put(_url(_role_id("user")), json=ALL_TRUE).status_code == 200


def test_api_revocation_and_restoration_apply_to_existing_admin_session(client, super_admin):
    with TestClient(app) as admin_client:
        _sign_in(admin_client, "admin", email="admin-observer@example.com")
        token = admin_client.cookies.get(COOKIE)
        assert admin_client.get(CATALOGUE).status_code == 200
        url = _url(_role_id("admin"), "roles_permissions")
        assert client.put(url, json=ALL_FALSE).status_code == 200
        _assert_both_denied(admin_client)
        restored = {**ALL_FALSE, "can_view": True}
        assert client.put(url, json=restored).status_code == 200
        assert admin_client.get(CATALOGUE).status_code == 200
        assert admin_client.cookies.get(COOKIE) == token


@pytest.mark.parametrize("module", MODULES)
def test_super_admin_lockout_guard_rejects_reducing_any_flag(client, super_admin, module):
    url = _url(_role_id("super_admin"), module)
    for flag in FLAGS:
        _assert_failure(client, "PUT", url, 409, "super_admin_permissions_locked",
                        json={**ALL_TRUE, flag: False})
    _assert_failure(client, "PUT", url, 409, "super_admin_permissions_locked", json=ALL_FALSE)


def test_super_admin_all_true_updates_are_noops(client, super_admin):
    before = _snapshot()
    for module in MODULES:
        role_id = _role_id("super_admin")
        response = client.put(_url(role_id, module), json=ALL_TRUE)
        assert response.status_code == 200
        with Session(engine) as db:
            assert response.json() == _permission(db, role_id, module).model_dump(mode="json")
    assert _snapshot() == before


@pytest.mark.parametrize("missing", ["role", "permission"])
def test_absent_target_returns_404_without_mutation(client, super_admin, missing):
    role_id = _role_id("user")
    if missing == "role":
        role_id = max(_snapshot()["roles"]) + 100
    else:
        with Session(engine) as db:
            db.delete(_permission(db, role_id, "documents"))
            db.commit()
    _assert_failure(client, "PUT", _url(role_id), 404, "permission_not_found", json=ALL_TRUE)


@pytest.mark.parametrize("flag", FLAGS)
def test_each_boolean_is_required_and_strict(client, super_admin, flag):
    url = _url(_role_id("user"))
    payload = dict(ALL_TRUE)
    del payload[flag]
    response = _assert_failure(client, "PUT", url, 422, json=payload)
    assert any(error["loc"] == ["body", flag] and error["type"] == "missing"
               for error in response.json()["detail"])
    for invalid in (0, 1, 0.0, "true", "false", None, [], {}):
        response = _assert_failure(client, "PUT", url, 422, json={**ALL_TRUE, flag: invalid})
        assert any(error["loc"] == ["body", flag] and error["type"] == "bool_type"
                   for error in response.json()["detail"])


@pytest.mark.parametrize("extra", ["role", "role_id", "module", "actor_id", "updated_at", "unexpected"])
def test_update_forbids_extra_json_fields(client, super_admin, extra):
    response = _assert_failure(client, "PUT", _url(_role_id("user")), 422,
                               json={**ALL_TRUE, extra: "forged"})
    assert any(error["loc"] == ["body", extra] and error["type"] == "extra_forbidden"
               for error in response.json()["detail"])


@pytest.mark.parametrize("body", [None, [], [ALL_TRUE], "not-an-object", False])
def test_update_requires_a_json_object(client, super_admin, body):
    _assert_failure(client, "PUT", _url(_role_id("user")), 422, json=body)


def test_malformed_json_is_rejected(client, super_admin):
    _assert_failure(client, "PUT", _url(_role_id("user")), 422,
                    content='{"can_view":', headers={"Content-Type": "application/json"})


@pytest.mark.parametrize("module", ["unknown", "RAG_CHAT", "rag-chat", "roles-permissions", "dashboard "])
def test_module_path_is_a_literal_allowlist(client, super_admin, module):
    response = _assert_failure(client, "PUT", _url(_role_id("user"), module), 422, json=ALL_TRUE)
    assert any(error["loc"] == ["path", "module"] and error["type"] == "literal_error"
               for error in response.json()["detail"])


def test_role_id_path_requires_an_integer(client, super_admin):
    _assert_failure(client, "PUT", _url("not-an-id"), 422, json=ALL_TRUE)


@pytest.mark.parametrize("role", ["admin", "user"])
@pytest.mark.parametrize("module", MODULES)
def test_update_audits_before_after_is_isolated_and_repeat_is_noop(client, super_admin, role, module):
    role_id = _role_id(role)
    key = (role_id, module)
    with Session(engine) as db:
        row = _permission(db, role_id, module)
        row.created_at, row.updated_at = CREATED, UPDATED
        db.commit()
    before = _snapshot()
    old = before["permissions"][key]
    values = {flag: not old[flag] for flag in FLAGS}
    started = utcnow()
    response = client.put(_url(role_id, module), json=values,
                          headers={"Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"})
    finished = utcnow()
    assert response.status_code == 200, response.text
    with Session(engine) as db:
        assert response.json() == _permission(db, role_id, module).model_dump(mode="json")
    after = _snapshot()
    updated = after["permissions"][key]
    assert updated["id"] == old["id"]
    assert updated["role_id"] == role_id and updated["module"] == module
    assert {flag: updated[flag] for flag in FLAGS} == values
    assert updated["created_at"] == CREATED
    assert UPDATED < updated["updated_at"]
    assert started <= updated["updated_at"] <= finished
    assert updated["updated_at"].tzinfo is None
    assert after["roles"] == before["roles"]
    assert set(after["permissions"]) == set(before["permissions"])
    for other_key, fields in before["permissions"].items():
        if other_key != key:
            assert after["permissions"][other_key] == fields
    assert len(after["audits"]) == len(before["audits"]) + 1
    assert after["audits"][:-1] == before["audits"]
    audit = after["audits"][-1]
    assert audit["actor_id"] == super_admin
    assert audit["action"] == "role_permissions_updated"
    assert started <= audit["at"] <= finished
    assert json.loads(audit["detail"]) == {
        "role_id": role_id, "module": module,
        "before": {flag: old[flag] for flag in FLAGS}, "after": values,
    }

    repeated = client.put(_url(role_id, module), json=values)
    assert repeated.status_code == 200 and repeated.json() == response.json()
    catalogue = client.get(CATALOGUE)
    assert catalogue.status_code == 200
    nested_role = next(item for item in catalogue.json()["roles"] if item["id"] == role_id)
    assert next(row for row in nested_role["permissions"] if row["module"] == module) == response.json()
    assert _snapshot() == after


def test_partial_repeated_and_startup_seeding_preserve_existing_edits(client):
    with Session(engine) as db:
        roles = db.exec(select(Role)).all()
        missing = set()
        for role in roles:
            role.status = "inactive"
            edited = _permission(db, role.id, "dashboard")
            for flag in FLAGS:
                setattr(edited, flag, not getattr(edited, flag))
            edited.created_at, edited.updated_at = CREATED, UPDATED
            for module in ("documents", "rag_chat"):
                missing.add((role.id, module))
                db.delete(_permission(db, role.id, module))
        custom = Role(role="auditor", status="inactive")
        db.add(custom)
        db.flush()
        db.add(RolePermission(role_id=custom.id, module="documents", can_delete=True,
                              created_at=CREATED, updated_at=UPDATED))
        db.commit()
    partial = _snapshot()
    with Session(engine) as db:
        seed_role_permissions(db)
    # Fresh sessions establish that seeding really committed the backfilled rows.
    first = _snapshot()
    assert len(first["permissions"]) == 25
    assert set(first["permissions"]) == set(partial["permissions"]) | missing
    assert first["roles"] == partial["roles"]
    assert first["audits"] == partial["audits"]
    for key, fields in partial["permissions"].items():
        assert first["permissions"][key] == fields
    for role_id, module in missing:
        row = first["permissions"][(role_id, module)]
        role = first["roles"][role_id]["role"]
        assert tuple(row[flag] for flag in FLAGS) == EXPECTED[role][module]
        assert row["created_at"] > UPDATED and row["updated_at"] > UPDATED
    for _ in range(2):
        with Session(engine) as db:
            seed_role_permissions(db)
        assert _snapshot() == first
    with TestClient(app):  # Actual startup must also preserve edits and custom rows.
        assert _snapshot() == first


def test_seeding_recovers_from_stale_lookup_without_overwriting(client, monkeypatch):
    before = _snapshot()
    with Session(engine) as db:
        real_exec = db.exec
        stale = True

        def stale_once(statement, *args, **kwargs):
            nonlocal stale
            if stale and statement.column_descriptions[0]["entity"] is RolePermission:
                stale = False
                # Force a genuine duplicate insert inside the seeder's savepoint.
                return real_exec(select(RolePermission).where(RolePermission.id == -1))
            return real_exec(statement, *args, **kwargs)

        monkeypatch.setattr(db, "exec", stale_once)
        seed_role_permissions(db)
        assert not stale
    assert _snapshot() == before


def test_cli_promotion_links_super_admin_role_and_grants_access(client):
    from app.cli import make_admin

    conftest.signup(client)
    assert make_admin("farah@example.com") is True
    me = client.get("/api/auth/me").json()
    assert me["role"] == "super_admin" and me["role_id"] == _role_id("super_admin")
    assert me["permissions"]["knowledge_base"] == ALL_TRUE
    assert me["permissions"]["requests"] == ALL_TRUE
    assert client.get("/api/admin/users").status_code == 200
