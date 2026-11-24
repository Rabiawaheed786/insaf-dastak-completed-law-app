import pyotp
from sqlmodel import Session, select

from app.config import settings
from app.db import engine
from app.models import LoginLog, Role, RolePermission, User
from tests.conftest import promote, signup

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
    assert matrix["modules"][-1] == "chatbot" and matrix["modules"].count("chatbot") == 1
    for role in matrix["roles"]:  # har role ke liye nayi row (dynamically matrix mein aayi)
        assert any(row["module"] == "chatbot" for row in role["permissions"])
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
