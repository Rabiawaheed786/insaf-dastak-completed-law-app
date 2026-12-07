import csv
import io

import pyotp
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.config import settings
from app.db import engine
from app.main import app
from app.models import Case, LoginLog, TwoFactorRecoveryCode, User
from tests.conftest import promote, signup

FLAGS = ("can_view", "can_create", "can_edit", "can_delete")

USER_KEYS = {"id", "email", "display_name", "role", "role_id", "permissions", "language", "timezone"}


def _module(client, key):
    rows = client.get("/api/admin/modules").json()["modules"]
    return next(row for row in rows if row["key"] == key)


def _bad_code(secret):
    """Woh 6-hindsi code jo is waqt (aur +-30s) valid na ho."""
    totp = pyotp.TOTP(secret)
    now = __import__("time").time()
    valid = {totp.at(now - 30), totp.at(now), totp.at(now + 30)}
    return next(code for code in ("000000", "000001", "111111") if code not in valid)


def test_permission_list_toggles_module_and_matrix_dynamically(client):
    signup(client)
    promote(client, "super_admin")

    listing = client.get("/api/admin/modules")
    assert listing.status_code == 200
    keys = {row["key"] for row in listing.json()["modules"]}
    assert {"dashboard", "chatbot", "database", "login_logs"} <= keys
    chatbot = _module(client, "chatbot")
    assert chatbot["is_enabled"] is False
    assert "chatbot" not in client.get("/api/modules").json()["modules"]
    assert "chatbot" not in client.get("/api/admin/role-permissions").json()["modules"]

    toggled = client.patch(f"/api/admin/modules/{chatbot['id']}/toggle")
    assert toggled.status_code == 200 and toggled.json()["is_enabled"] is True
    matrix = client.get("/api/admin/role-permissions").json()
    # login_logs catalogue ke aakhir mein seed hota hai; chatbot apni jagah matrix mein aata hai.
    assert matrix["modules"].count("chatbot") == 1 and "login_logs" in matrix["modules"]
    for role in matrix["roles"]:  # har role ke liye nayi row (dynamically matrix mein aayi)
        assert any(row["module"] == "chatbot" for row in role["permissions"])
    super_rows = next(role for role in matrix["roles"] if role["role"] == "super_admin")["permissions"]
    assert all(next(row for row in super_rows if row["module"] == "chatbot")[flag] for flag in FLAGS)
    assert "chatbot" in client.get("/api/modules").json()["modules"]

    user_role = next(role for role in matrix["roles"] if role["role"] == "user")
    allowed = client.put(f"/api/admin/roles/{user_role['id']}/permissions/chatbot",
                         json={"can_view": True, "can_create": False, "can_edit": False, "can_delete": False})
    assert allowed.status_code == 200 and allowed.json()["can_view"] is True

    off = client.patch(f"/api/admin/modules/{chatbot['id']}/toggle")
    assert off.status_code == 200 and off.json()["is_enabled"] is False
    assert "chatbot" not in client.get("/api/admin/role-permissions").json()["modules"]
    assert "chatbot" not in client.get("/api/modules").json()["modules"]
    blocked = client.put(f"/api/admin/roles/{user_role['id']}/permissions/chatbot",
                         json={"can_view": True, "can_create": False, "can_edit": False, "can_delete": False})
    assert blocked.status_code == 403 and blocked.json()["detail"]["code"] == "module_disabled"


def test_only_super_admin_can_toggle_and_add_modules(client):
    signup(client)
    promote(client, "admin")
    chatbot = _module(client, "chatbot")
    assert client.patch(f"/api/admin/modules/{chatbot['id']}/toggle").status_code == 403
    assert client.post("/api/admin/modules", json={"key": "tickets", "label": "Tickets"}).status_code == 403
    assert client.get("/api/admin/modules").status_code == 200

    promote(client, "super_admin")
    protected = _module(client, "roles_permissions")
    locked = client.patch(f"/api/admin/modules/{protected['id']}/toggle")
    assert locked.status_code == 409 and locked.json()["detail"]["code"] == "module_protected"
    created = client.post("/api/admin/modules",
                          json={"key": "tickets", "label": "Tickets", "is_enabled": True})
    assert created.status_code == 201 and created.json()["key"] == "tickets"
    assert "tickets" in client.get("/api/admin/role-permissions").json()["modules"]
    duplicate = client.post("/api/admin/modules", json={"key": "tickets"})
    assert duplicate.status_code == 409 and duplicate.json()["detail"]["code"] == "module_exists"
    bad_key = client.post("/api/admin/modules", json={"key": "Bad Key"})
    assert bad_key.status_code == 422 and bad_key.json()["detail"]["code"] == "module_key_invalid"


def test_totp_setup_is_mandatory_before_any_access(client, monkeypatch):
    monkeypatch.setattr(settings, "mfa_required", True)
    created = signup(client)
    assert created.status_code == 201
    payload = created.json()
    assert payload["status"] == "2fa_setup" and payload["otp_required"] is True
    assert payload["qr_svg"].startswith("data:image/svg+xml;base64,")
    assert payload["otpauth_url"].startswith("otpauth://totp/")
    secret = payload["secret"]
    assert secret and "password" not in created.text

    # Pending session se koi API access nahi; sirf 2FA verify.
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/kb").status_code in (401, 403)
    assert client.post("/api/auth/2fa/verify", json={"code": _bad_code(secret)}).status_code == 401
    ok = client.post("/api/auth/2fa/verify", json={"code": pyotp.TOTP(secret).now()})
    assert ok.status_code == 200 and set(ok.json()) == USER_KEYS
    assert client.get("/api/auth/me").json()["email"] == "farah@example.com"

    with Session(engine) as db:
        user = db.exec(select(User).where(User.email == "farah@example.com")).first()
        assert user.is_2fa_enabled is True and user.totp_secret == secret


def test_2fa_required_on_every_login_with_login_logs(client, monkeypatch):
    monkeypatch.setattr(settings, "mfa_required", True)
    created = signup(client).json()
    secret = created["secret"]
    assert client.post("/api/auth/2fa/verify", json={"code": pyotp.TOTP(secret).now()}).status_code == 200
    assert client.post("/api/auth/logout").status_code == 200

    # Ghalat password aur phir sahi password: dono login_logs mein.
    assert client.post("/api/auth/login", json={"email": "farah@example.com", "password": "wrong-pass"}).status_code == 401
    again = client.post("/api/auth/login", json={"email": "farah@example.com", "password": "strongpass1"})
    assert again.status_code == 200 and again.json() == {"status": "2fa_required", "otp_required": True}
    assert "secret" not in again.text
    assert client.get("/api/auth/me").status_code == 401
    bad = client.post("/api/auth/2fa/verify", json={"code": _bad_code(secret)})
    assert bad.status_code == 401 and bad.json()["detail"]["code"] == "otp_invalid"
    verified = client.post("/api/auth/2fa/verify", json={"code": pyotp.TOTP(secret).now()})
    assert verified.status_code == 200 and verified.json()["email"] == "farah@example.com"

    with Session(engine) as db:
        statuses = [row.status for row in db.exec(select(LoginLog).order_by(LoginLog.id)).all()]
    assert statuses.count("2fa_pending") == 1 and "success" in statuses and "failed" in statuses

    promote(client, "super_admin")
    logs = client.get("/api/admin/login-logs")
    assert logs.status_code == 200
    rows = logs.json()["logs"]
    assert rows and {"id", "user_id", "user_name", "user_email", "login_time", "status", "ip_address"} == set(rows[0])
    assert rows[0]["user_email"] == "farah@example.com" and rows[0]["status"] == "success"


def test_2fa_setup_issues_single_use_recovery_codes(client, monkeypatch):
    monkeypatch.setattr(settings, "mfa_required", True)
    payload = signup(client).json()
    codes = payload["recovery_codes"]
    assert 8 <= len(codes) <= 12 and len(set(codes)) == len(codes)
    assert all(len(code.replace("-", "")) == 8 for code in codes)
    secret = payload["secret"]
    assert client.post("/api/auth/2fa/verify", json={"code": pyotp.TOTP(secret).now()}).status_code == 200

    with Session(engine) as db:
        user = db.exec(select(User).where(User.email == "farah@example.com")).one()
        rows = db.exec(select(TwoFactorRecoveryCode)
                       .where(TwoFactorRecoveryCode.user_id == user.id)).all()
    assert len(rows) == len(codes) and all(row.used_at is None for row in rows)
    assert not any(row.code_hash in codes for row in rows)  # DB mein sirf hash

    status = client.get("/api/auth/2fa/status").json()
    assert status == {"enabled": True, "remaining_codes": len(codes)}

    client.post("/api/auth/logout")
    again = client.post("/api/auth/login", json={"email": "farah@example.com", "password": "strongpass1"})
    assert again.json()["status"] == "2fa_required"
    assert client.get("/api/auth/me").status_code == 401  # pending session

    first = codes[0]
    used = client.post("/api/auth/2fa/recovery", json={"code": first.lower()})
    assert used.status_code == 200 and used.json()["email"] == "farah@example.com"
    assert client.get("/api/auth/2fa/status").json()["remaining_codes"] == len(codes) - 1

    client.post("/api/auth/logout")
    client.post("/api/auth/login", json={"email": "farah@example.com", "password": "strongpass1"})
    reused = client.post("/api/auth/2fa/recovery", json={"code": first})
    assert reused.status_code == 401 and reused.json()["detail"]["code"] == "recovery_invalid"
    assert client.post("/api/auth/2fa/recovery", json={"code": codes[1]}).status_code == 200


def test_2fa_reset_issues_fresh_secret_and_codes(client, monkeypatch):
    monkeypatch.setattr(settings, "mfa_required", True)
    payload = signup(client).json()
    old_secret, old_codes = payload["secret"], payload["recovery_codes"]
    assert client.post("/api/auth/2fa/verify", json={"code": pyotp.TOTP(old_secret).now()}).status_code == 200

    assert client.post("/api/auth/2fa/reset", json={"password": "nope"}).status_code == 401
    reset = client.post("/api/auth/2fa/reset", json={"password": "strongpass1"})
    assert reset.status_code == 200
    fresh = reset.json()
    assert fresh["status"] == "2fa_setup" and fresh["secret"] != old_secret
    assert len(fresh["recovery_codes"]) == len(old_codes)
    assert set(fresh["recovery_codes"]).isdisjoint(old_codes)
    assert client.post("/api/auth/2fa/verify",
                       json={"code": pyotp.TOTP(fresh["secret"]).now()}).status_code == 200

    client.post("/api/auth/logout")
    client.post("/api/auth/login", json={"email": "farah@example.com", "password": "strongpass1"})
    assert client.post("/api/auth/2fa/recovery",
                       json={"code": old_codes[0]}).status_code == 401
    assert client.post("/api/auth/2fa/recovery",
                       json={"code": fresh["recovery_codes"][0]}).status_code == 200


def test_user_directory_assigns_zero_permission_role(client):
    signup(client)
    promote(client, "super_admin")
    role = client.post("/api/admin/roles", json={"role": "test_user"}).json()
    matrix = client.get("/api/admin/role-permissions").json()
    for module in matrix["modules"]:
        saved = client.put(f"/api/admin/roles/{role['id']}/permissions/{module}",
                           json={flag: False for flag in FLAGS})
        assert saved.status_code == 200, module

    with TestClient(app) as newbie:
        user_id = signup(newbie, email="newuser@example.com", password="12345678").json()["id"]
    assigned = client.patch(f"/api/admin/users/{user_id}/role", json={"role": "test_user"})
    assert assigned.status_code == 200 and assigned.json()["role"] == "test_user"

    with TestClient(app) as tester:
        login = tester.post("/api/auth/login",
                            json={"email": "newuser@example.com", "password": "12345678"})
        assert login.status_code == 200
        me = tester.get("/api/auth/me").json()
        assert me["id"] == user_id and me["role"] == "test_user"
        assert all(not any(row.values()) for row in me["permissions"].values())
        for path in ("/api/admin/users", "/api/admin/roles", "/api/admin/role-permissions",
                     "/api/admin/login-logs", "/api/kb"):
            assert tester.get(path).status_code == 403, path
        # Sirf apna User Detail/profile khula rehta hai.
        updated = tester.put("/api/auth/me", json={"display_name": "New User"})
        assert updated.status_code == 200 and updated.json()["display_name"] == "New User"
        assert tester.get("/api/auth/2fa/status").status_code == 200


def test_login_logs_are_admin_only_and_follow_module_toggle(client):
    signup(client)
    assert client.get("/api/admin/login-logs").status_code == 403
    promote(client, "admin")
    first = client.get("/api/admin/login-logs")
    assert first.status_code == 200 and first.json()["logs"] == []

    client.post("/api/auth/logout")
    client.post("/api/auth/login", json={"email": "farah@example.com", "password": "wrong-pass"})
    client.post("/api/auth/login", json={"email": "farah@example.com", "password": "strongpass1"})
    rows = client.get("/api/admin/login-logs").json()["logs"]
    assert [row["status"] for row in rows] == ["success", "failed"]
    assert all(row["user_email"] == "farah@example.com" for row in rows)

    promote(client, "super_admin")
    module = _module(client, "login_logs")
    assert client.patch(f"/api/admin/modules/{module['id']}/toggle").json()["is_enabled"] is False
    off = client.get("/api/admin/login-logs")
    assert off.status_code == 403 and off.json()["detail"]["code"] == "module_disabled"
    client.patch(f"/api/admin/modules/{module['id']}/toggle")
    assert client.get("/api/admin/login-logs").status_code == 200


def _two_login_attempts(client):
    client.post("/api/auth/logout")
    client.post("/api/auth/login", json={"email": "farah@example.com", "password": "wrong-pass"})
    client.post("/api/auth/login", json={"email": "farah@example.com", "password": "strongpass1"})


def test_login_logs_stats_search_and_csv_export(client):
    signup(client)
    promote(client, "admin")
    _two_login_attempts(client)

    listing = client.get("/api/admin/login-logs").json()
    assert listing["stats"] == {"total": 2, "success": 1}
    assert [row["status"] for row in listing["logs"]] == ["success", "failed"]

    by_email = client.get("/api/admin/login-logs", params={"search": "farah@example"}).json()
    assert len(by_email["logs"]) == 2 and by_email["stats"] == listing["stats"]
    user_id = client.get("/api/auth/me").json()["id"]
    by_id = client.get("/api/admin/login-logs", params={"search": str(user_id)}).json()
    assert len(by_id["logs"]) == 2
    assert client.get("/api/admin/login-logs", params={"search": "nobody"}).json()["logs"] == []

    export = client.get("/api/admin/login-logs/export")
    assert export.status_code == 200 and "text/csv" in export.headers["content-type"]
    assert "login_logs.csv" in export.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(export.text)))
    assert rows[0] == ["Log ID", "User ID", "Email", "Login Time", "Status", "IP Address"]
    assert len(rows) == 3
    assert {row[4] for row in rows[1:]} == {"success", "failed"}
    assert all(row[2] == "farah@example.com" for row in rows[1:])
    assert all(row[5] == "testclient" for row in rows[1:])
    filtered = client.get("/api/admin/login-logs/export", params={"search": "nobody"})
    assert len(list(csv.reader(io.StringIO(filtered.text)))) == 1


def test_login_log_export_requires_admin_and_enabled_module(client):
    signup(client)
    assert client.get("/api/admin/login-logs/export").status_code == 403
    with TestClient(app) as anonymous:
        assert anonymous.get("/api/admin/login-logs/export").status_code == 401
    promote(client, "super_admin")
    assert client.get("/api/admin/login-logs/export").status_code == 200
    module = _module(client, "login_logs")
    assert client.patch(f"/api/admin/modules/{module['id']}/toggle").json()["is_enabled"] is False
    blocked = client.get("/api/admin/login-logs/export")
    assert blocked.status_code == 403 and blocked.json()["detail"]["code"] == "module_disabled"


def test_role_management_lists_creates_and_extends_matrix(client):
    signup(client)
    promote(client, "super_admin")
    listing = client.get("/api/admin/roles")
    assert listing.status_code == 200
    assert listing.json()["stats"] == {"users": 1, "roles": 3}
    assert {row["role"] for row in listing.json()["roles"]} == {"user", "admin", "super_admin"}

    created = client.post("/api/admin/roles", json={"role": "manager"})
    assert created.status_code == 201
    assert created.json()["role"] == "manager" and created.json()["users"] == 0
    duplicate = client.post("/api/admin/roles", json={"role": "manager"})
    assert duplicate.status_code == 409 and duplicate.json()["detail"]["code"] == "role_exists"
    invalid = client.post("/api/admin/roles", json={"role": "Manager!"})
    assert invalid.status_code == 422 and invalid.json()["detail"]["code"] == "role_key_invalid"

    after = client.get("/api/admin/roles").json()
    assert after["stats"]["roles"] == 4
    assert next(row for row in after["roles"] if row["role"] == "manager")["users"] == 0

    matrix = client.get("/api/admin/role-permissions").json()
    assert len(matrix["modules"]) == 8 and len(matrix["roles"]) == 4
    manager = next(row for row in matrix["roles"] if row["role"] == "manager")
    assert len(manager["permissions"]) == len(matrix["modules"])
    assert all(not any(row[flag] for flag in FLAGS) for row in manager["permissions"])


def test_only_super_admin_can_create_roles(client):
    signup(client)
    promote(client, "admin")
    assert client.post("/api/admin/roles", json={"role": "manager"}).status_code == 403
    assert client.get("/api/admin/roles").status_code == 200


def test_role_reassignment_and_user_deletion_rules(client):
    signup(client)
    super_id = client.get("/api/auth/me").json()["id"]
    promote(client, "super_admin")

    with TestClient(app) as worker:
        created = signup(worker, email="worker@example.com")
        worker_id = created.json()["id"]
        assert client.patch(f"/api/admin/users/{worker_id}/role", json={"role": "admin"}).status_code == 200
        me = worker.get("/api/auth/me").json()
        admin_role_id = next(row["id"] for row in client.get("/api/admin/roles").json()["roles"]
                             if row["role"] == "admin")
        assert me["role"] == "admin" and me["role_id"] == admin_role_id
        assert client.patch(f"/api/admin/users/{worker_id}/role", json={"role": "nope"}).status_code == 422

        assert client.delete(f"/api/admin/users/{worker_id}").status_code == 200
        assert worker.get("/api/auth/me").status_code == 401

    assert client.delete(f"/api/admin/users/{super_id}").json()["detail"]["code"] == "delete_self_forbidden"

    with TestClient(app) as admin_client:
        signup(admin_client, email="admin2@example.com")
        admin_id = admin_client.get("/api/auth/me").json()["id"]
        promote(admin_client, "admin")
        protected = admin_client.patch(f"/api/admin/users/{super_id}/role", json={"role": "user"})
        assert protected.status_code == 403 and protected.json()["detail"]["code"] == "role_protected"
        assert admin_client.delete(f"/api/admin/users/{super_id}").json()["detail"]["code"] == "role_protected"
        assert admin_client.patch(f"/api/admin/users/{admin_id}/role", json={"role": "super_admin"}).status_code == 403

    with TestClient(app) as owner:
        signup(owner, email="caseowner@example.com")
        owner_id = owner.get("/api/auth/me").json()["id"]
    with Session(engine) as db:
        db.add(Case(tracking_no="ID-ADMIN-1", user_id=owner_id, category="tenancy", city="Lahore",
                    statement="A detailed statement for the deletion guard test.",
                    summary="Summary", idempotency_key="admin-delete-guard"))
        db.commit()
    blocked = client.delete(f"/api/admin/users/{owner_id}")
    assert blocked.status_code == 409 and blocked.json()["detail"]["code"] == "user_has_requests"
    with Session(engine) as db:
        assert db.get(User, owner_id) is not None
