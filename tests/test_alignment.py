"""UI/architecture alignment: hierarchy, dynamic sidebar, multi-KB isolation, role CRUD, log sections."""
import csv
import io
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app import ai, rag
from app.config import settings
from app.db import engine
from app.kb import migrate_legacy_documents
from app.main import app
from app.models import Document, KnowledgeBase, KnowledgeChunk
from tests.conftest import promote, signup
from tests.test_rag import make_pdf

ROOT = Path(__file__).resolve().parents[1]
JS_DIR = ROOT / "static" / "js"
I18N_DIR = ROOT / "static" / "i18n"

DOC_A = "A landlord cannot evict a tenant without a court order and written notice."
DOC_B = "The security deposit must be returned when the tenant vacates the premises."

SIDEBAR_KEYS = ("nav_user_detail", "nav_user_directory", "nav_kb", "nav_ai_chat",
                "nav_role_management", "nav_roles_perms", "nav_perm_list", "nav_logs",
                "nav_revision", "nav_super")


@pytest.fixture(autouse=True)
def reset(monkeypatch):
    rag.set_ocr(None)
    ai.set_transport(None)
    monkeypatch.setattr(settings, "rag_embedder", "local")
    monkeypatch.setattr(settings, "ai_enabled", False)
    monkeypatch.setattr(settings, "ai_api_key", "")
    yield
    rag.set_ocr(None)
    ai.set_transport(None)


def _js(name):
    return (JS_DIR / name).read_text(encoding="utf-8")


def _new_kb(client, title, description=""):
    r = client.post("/api/kb", json={"title": title, "description": description})
    assert r.status_code == 201, r.text
    return r.json()


def _upload(client, kb_id, text, filename="doc.pdf"):
    r = client.post(f"/api/kb/{kb_id}/upload", data={"consent": "true"},
                    files={"file": (filename, make_pdf([(text, None)]), "application/pdf")})
    assert r.status_code == 201, r.text
    return r.json()


# ---------------- hierarchy: super_admin > admin > user, koi coordinator nahi ----------------
def test_hierarchy_has_no_coordinator_role_or_routes(client):
    signup(client)
    promote(client, "super_admin")
    roles = {row["role"] for row in client.get("/api/admin/roles").json()["roles"]}
    assert roles == {"super_admin", "admin", "user"} and "coordinator" not in roles

    me = client.get("/api/auth/me").json()
    assert client.put("/api/admin/users/role", json={"email": me["email"],
                                                     "role": "coordinator"}).status_code == 422
    assert client.patch(f"/api/admin/users/{me['id']}/role",
                        json={"role": "coordinator"}).status_code == 422
    # Purane coordinator raaste hata diye gaye: ab 404.
    assert client.get("/api/coord/queue").status_code == 404
    assert client.get(f"/api/coord/requests/{me['id']}").status_code == 404
    # Admin hierarchy ka queue admin-only hai.
    plain = TestClient(app)
    signup(plain, "plain@example.com")
    assert plain.get("/api/admin/queue").status_code == 403
    assert client.get("/api/admin/queue").status_code == 200

    admin = TestClient(app)
    signup(admin, "admin2@example.com")
    promote(admin, "admin")
    assert admin.get("/api/admin/users").status_code == 200
    assert admin.post("/api/admin/roles", json={"role": "helper"}).status_code == 403


def test_frontend_sources_drop_coordinator_panel():
    app_js = _js("app.js")
    state_js = _js("state.js")
    staff_js = _js("staff.js")
    assert "coordinator" not in app_js.lower() and "coordinator" not in state_js.lower()
    assert "coordinator" not in staff_js.lower()
    for path in JS_DIR.glob("*.js"):
        text = path.read_text(encoding="utf-8")
        assert "#/coord" not in text and "nav_coord" not in text and "coordHome" not in text
    for name in ("en", "ur"):
        strings = json.loads((I18N_DIR / f"{name}.json").read_text(encoding="utf-8"))
        assert "nav_coord" not in strings and "role_coordinator" not in strings


# ---------------- dynamic sidebar: har link permission se gated ----------------
def test_sidebar_links_are_permission_gated_and_complete():
    app_js = _js("app.js")
    for marker in ('can("knowledge_base", "view")', 'can("login_logs", "view")',
                   'can("roles_permissions", "view")', 'can("users", "view")'):
        assert marker in app_js
    for href, key in (("#/kb", "nav_kb"), ("#/kb-chat", "nav_ai_chat"),
                      ("#/admin/users", "nav_user_detail"),
                      ("#/admin/user-directory", "nav_user_directory"),
                      ("#/admin/roles", "nav_role_management"),
                      ("#/admin/permissions", "nav_roles_perms"),
                      ("#/admin/permission-list", "nav_perm_list"),
                      ("#/admin/logs", "nav_logs"),
                      ("#/admin/revisions", "nav_revision"),
                      ("#/super-admin", "nav_super")):
        assert f'["{href}", "{key}"]' in app_js, (href, key)
    # User Detail har login user ka apna page hai; Directory admin permission ke saath.
    assert "[/^\\/admin\\/users$/, userDetail, true]" in app_js
    assert ('[/^\\/admin\\/user-directory$/, userDirectory, true, ["admin", "super_admin"], '
            '["users", "view"]]') in app_js
    # Super Admin tab sirf super_admin ko dikhta hai; admin ka nav waisa hi rehta hai.
    super_line = next(line for line in app_js.splitlines()
                      if '#/super-admin' in line and 'items.push' in line)
    assert 'state.user.role === "super_admin"' in super_line
    assert "isAdmin()" not in super_line
    # Har admin screen ka route bhi usi permission guard ke saath register hai.
    for guard in ('["knowledge_base", "view"]', '["users", "view"]',
                  '["roles_permissions", "view"]', '["login_logs", "view"]'):
        assert guard in app_js
    for name in ("en", "ur"):
        strings = json.loads((I18N_DIR / f"{name}.json").read_text(encoding="utf-8"))
        assert all(key in strings for key in SIDEBAR_KEYS), name


def test_dashboard_badge_and_shortcuts_keep_hierarchy_visible():
    user_js = _js("user.js")
    layout_js = _js("layout.js")
    order = (user_js.index('role === "super_admin"'), user_js.index('role === "admin"'),
             user_js.index('role === "user"'))
    assert order == tuple(sorted(order))  # super_admin > admin > user
    assert 't("role_super_admin")' in user_js and 't("role_admin")' in user_js
    assert 't("role_citizen_user")' in user_js
    # Dashboard aur admin dono ek hi shell use karte hain; shortcuts layout.js mein hain.
    for href, key in (("#/admin/users", "nav_user_detail"),
                      ("#/admin/user-directory", "nav_user_directory"),
                      ("#/admin/roles", "nav_role_management"),
                      ("#/admin/permissions", "nav_roles_perms"),
                      ("#/admin/permission-list", "nav_perm_list"),
                      ("#/admin/logs", "nav_logs"),
                      ("#/admin/revisions", "nav_revision"),
                      ("#/super-admin", "nav_super")):
        assert f'"{href}"' in layout_js and f'"{key}"' in layout_js, href
    # Apna User Detail bina kisi permission gate ke: zero-permission role bhi isay dekhta hai.
    assert ('items.push(navLink("#/admin/users", "nav_user_detail", "profile", path));'
            in layout_js)
    super_idx = layout_js.index('#/super-admin')
    assert 'state.user.role === "super_admin"' in layout_js[:super_idx]  # sirf super_admin ko
    assert 'portalSidebar("/dashboard"' in user_js
    css = (ROOT / "static" / "css" / "app.css").read_text(encoding="utf-8")
    assert ".role-badge.is-super" in css and ".role-badge.is-admin" in css


def test_dashboard_and_admin_share_one_portal_shell():
    app_js = _js("app.js")
    layout_js = _js("layout.js")
    assert 'from "./layout.js"' in app_js and "portalFrame" in app_js and "usesPortal" in app_js
    assert "export function portalSidebar" in layout_js
    assert "export function portalFrame" in layout_js
    for route in ('/^\\/dashboard$/', '/^\\/admin(\\/.*)?$/', '/^\\/kb$/'):
        assert route in layout_js, route
    # Dashboard entry se KB hub aur RAG chat turant khulte hain.
    user_js = _js("user.js")
    for href, key in (("#/kb", "dash_qa_kb_title"), ("#/kb-chat", "dash_qa_chat_title")):
        assert f'"{href}"' in user_js and f'"{key}"' in user_js, href
    for name in ("en", "ur"):
        strings = json.loads((I18N_DIR / f"{name}.json").read_text(encoding="utf-8"))
        for key in ("dash_qa_kb_title", "dash_qa_kb_cta", "dash_qa_chat_title",
                    "dash_qa_chat_cta", "kb_empty_cta"):
            assert key in strings, (name, key)
    assert 't("kb_empty_cta")' in _js("kb.js")


def test_sidebar_modules_enforced_on_the_server(client):
    signup(client)
    me = client.get("/api/auth/me").json()
    assert me["permissions"]["login_logs"]["can_view"] is False
    assert me["permissions"]["roles_permissions"]["can_view"] is False
    for path in ("/api/admin/login-logs", "/api/admin/activity-logs", "/api/admin/roles",
                 "/api/admin/users", "/api/admin/role-permissions"):
        assert client.get(path).status_code == 403, path
    assert client.get("/api/kb").status_code == 200  # user apni KB dekh sakta hai

    promote(client, "admin")
    me = client.get("/api/auth/me").json()
    assert me["permissions"]["login_logs"]["can_view"] is True
    assert me["permissions"]["roles_permissions"]["can_view"] is True
    assert client.get("/api/admin/login-logs").status_code == 200
    assert client.get("/api/admin/roles").status_code == 200
    assert client.get("/api/admin/users").status_code == 200


# ---------------- multi knowledge base isolation ----------------
def test_documents_and_chunks_are_isolated_per_knowledge_base(client):
    signup(client)
    promote(client)
    legal = _new_kb(client, "Legal Doc", "Tenancy rules")
    medical = _new_kb(client, "Medical Doc", "Health notes")
    doc_a = _upload(client, legal["id"], DOC_A, "legal.pdf")
    doc_b = _upload(client, medical["id"], DOC_B, "medical.pdf")

    docs_a = client.get(f"/api/kb/{legal['id']}/documents").json()
    docs_b = client.get(f"/api/kb/{medical['id']}/documents").json()
    assert docs_a["kb_id"] == legal["id"] and docs_b["kb_id"] == medical["id"]
    assert [d["document_id"] for d in docs_a["documents"]] == [doc_a["document_id"]]
    assert [d["document_id"] for d in docs_b["documents"]] == [doc_b["document_id"]]
    assert docs_a["documents"][0]["filename"] == "legal.pdf"

    chunks_a = client.get(f"/api/kb/{legal['id']}/chunks").json()["chunks"]
    chunks_b = client.get(f"/api/kb/{medical['id']}/chunks").json()["chunks"]
    assert chunks_a and all(c["document_id"] == doc_a["document_id"] for c in chunks_a)
    assert chunks_b and all(c["document_id"] == doc_b["document_id"] for c in chunks_b)

    answer_a = client.post(f"/api/kb/{legal['id']}/chat",
                           json={"question": "Can a landlord evict without a court order?"}).json()
    assert answer_a["found"] is True
    assert all("landlord" in s["snippet"] or "court order" in s["snippet"] for s in answer_a["sources"])
    answer_b = client.post(f"/api/kb/{medical['id']}/chat",
                           json={"question": "When is the security deposit returned?"}).json()
    assert answer_b["found"] is True
    assert all("deposit" in s["snippet"] for s in answer_b["sources"])

    intruder = TestClient(app)
    signup(intruder, "intruder@example.com")
    promote(intruder)
    assert intruder.get(f"/api/kb/{legal['id']}/documents").status_code == 404
    assert intruder.delete(f"/api/kb/{legal['id']}/documents/{doc_a['document_id']}").status_code == 404

    assert client.delete(f"/api/kb/{medical['id']}/documents/{doc_b['document_id']}").json()["deleted"] is True
    assert client.get(f"/api/kb/{medical['id']}/documents").json()["documents"] == []
    assert client.get(f"/api/kb/{legal['id']}/documents").json()["documents"][0]["document_id"] == doc_a["document_id"]
    assert client.get(f"/api/kb/{legal['id']}/chunks").json()["chunks"]

    assert client.delete(f"/api/kb/{legal['id']}").json()["deleted"] is True
    with Session(engine) as db:
        assert db.exec(select(Document).where(Document.knowledge_base_id == legal["id"])).first() is None
        assert db.exec(select(KnowledgeChunk).where(KnowledgeChunk.kb_id == legal["id"])).first() is None


def test_legacy_chunks_are_imported_into_one_document(client):
    signup(client)
    promote(client)
    kb = _new_kb(client, "Legal Doc")
    user_id = client.get("/api/auth/me").json()["id"]
    with Session(engine) as db:
        db.add(KnowledgeChunk(user_id=user_id, kb_id=kb["id"], page=2, kind="text",
                              text="A tenant needs written notice.", embedding=b"", dim=0,
                              embedder="local"))
        db.commit()
        migrate_legacy_documents(db)
    docs = client.get(f"/api/kb/{kb['id']}/documents").json()["documents"]
    assert len(docs) == 1 and docs[0]["filename"] == "Legal Doc (imported).pdf"
    assert docs[0]["pages"] == 2
    chunks = client.get(f"/api/kb/{kb['id']}/chunks").json()["chunks"]
    assert chunks and all(c["document_id"] == docs[0]["document_id"] for c in chunks)
    with Session(engine) as db:
        migrate_legacy_documents(db)  # dobara chalane se duplicate document nahi banta
    assert len(client.get(f"/api/kb/{kb['id']}/documents").json()["documents"]) == 1


# ---------------- role management CRUD with active/inactive ----------------
def test_role_crud_status_protections_and_user_sync(client):
    signup(client)
    promote(client, "super_admin")
    created = client.post("/api/admin/roles", json={"role": "paralegal"}).json()
    assert created["status"] == "active" and created["users"] == 0
    assert created["created_at"] and created["updated_at"]
    role_id = created["id"]

    worker = TestClient(app)
    worker_id = signup(worker, "worker@example.com").json()["id"]
    assert client.patch(f"/api/admin/users/{worker_id}/role", json={"role": "paralegal"}).status_code == 200
    assert worker.get("/api/auth/me").json()["role"] == "paralegal"

    renamed = client.patch(f"/api/admin/roles/{role_id}", json={"role": "advocate"})
    assert renamed.status_code == 200 and renamed.json()["role"] == "advocate"
    assert worker.get("/api/auth/me").json()["role"] == "advocate"  # user role string bhi sync

    inactive = client.patch(f"/api/admin/roles/{role_id}", json={"status": "inactive"})
    assert inactive.status_code == 200 and inactive.json()["status"] == "inactive"
    assert client.patch(f"/api/admin/users/{worker_id}/role",
                        json={"role": "advocate"}).status_code == 422  # inactive role assign nahi hota
    assert client.delete(f"/api/admin/roles/{role_id}").json()["detail"]["code"] == "role_in_use"
    assert client.patch(f"/api/admin/roles/{role_id}", json={"status": "bogus"}).json()["detail"]["code"] == "role_status_invalid"

    assert client.patch(f"/api/admin/roles/{role_id}", json={"status": "active"}).status_code == 200
    assert client.patch(f"/api/admin/users/{worker_id}/role", json={"role": "user"}).status_code == 200
    assert client.delete(f"/api/admin/roles/{role_id}").json() == {"deleted": role_id}

    roles = {row["role"]: row["id"] for row in client.get("/api/admin/roles").json()["roles"]}
    assert client.delete(f"/api/admin/roles/{roles['user']}").json()["detail"]["code"] == "role_protected"
    assert client.patch(f"/api/admin/roles/{roles['user']}",
                        json={"role": "citizen"}).json()["detail"]["code"] == "role_protected"
    assert client.patch(f"/api/admin/roles/{roles['super_admin']}",
                        json={"status": "inactive"}).json()["detail"]["code"] == "role_protected"
    assert client.post("/api/admin/roles", json={"role": "user"}).json()["detail"]["code"] == "role_exists"


# ---------------- four log sections + CSV ----------------
def test_four_log_sections_and_csv_export(client):
    signup(client)
    promote(client, "super_admin")
    client.put("/api/auth/me", json={"display_name": "Audit User"})
    assert client.post("/api/kb", json={"title": "Audit KB"}).status_code == 201
    assert client.post("/api/admin/roles", json={"role": "auditor"}).status_code == 201
    client.post("/api/auth/logout")
    client.post("/api/auth/login", json={"email": "farah@example.com", "password": "wrong-pass"})
    client.post("/api/auth/login", json={"email": "farah@example.com", "password": "strongpass1"})

    login_logs = client.get("/api/admin/login-logs").json()
    assert login_logs["stats"] == {"total": 2, "success": 1}
    assert [row["status"] for row in login_logs["logs"]] == ["success", "failed"]

    expectations = {"user_detail": "profile_updated", "knowledge_base": "kb_created",
                    "role_management": "role_created"}
    for section, action in expectations.items():
        rows = client.get("/api/admin/activity-logs", params={"section": section}).json()["logs"]
        assert rows and any(row["action"] == action for row in rows), section
        assert all({"id", "actor", "action", "detail", "at"} <= set(row) for row in rows)
        assert all(row["actor"] for row in rows)
    assert client.get("/api/admin/activity-logs", params={"section": "nope"}).status_code == 422

    export = client.get("/api/admin/login-logs/export")
    assert export.status_code == 200 and "text/csv" in export.headers["content-type"]
    assert 'filename="login_logs.csv"' in export.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(export.text)))
    assert rows[0] == ["Log ID", "User ID", "Email", "Login Time", "Status", "IP Address"]
    assert len(rows) == 3 and {row[4] for row in rows[1:]} == {"success", "failed"}
    assert all(row[2] == "farah@example.com" for row in rows[1:])

    plain = TestClient(app)
    signup(plain, "plain@example.com")
    assert plain.get("/api/admin/login-logs/export").status_code == 403
    assert plain.get("/api/admin/activity-logs").status_code == 403
