"""Revision tab: Role/Permission changes ka diff, RV labels, Pakistani tareekh aur reverse."""
import json
import re

from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from tests.conftest import promote, signup

FLAGS = ("can_view", "can_create", "can_edit", "can_delete")
DATE_RE = re.compile(r"^\d{2}-\d{2}-\d{4}$")
I18N_DIR = Path(__file__).resolve().parents[1] / "static" / "i18n"


def _revisions(client):
    r = client.get("/api/admin/revisions")
    assert r.status_code == 200, r.text
    return r.json()["revisions"]


def _role_id(client, name):
    roles = client.get("/api/admin/roles").json()["roles"]
    return next(row["id"] for row in roles if row["role"] == name)


def _role(client, name):
    roles = client.get("/api/admin/roles").json()["roles"]
    return next((row for row in roles if row["role"] == name), None)


def _permission(client, role_name, module):
    matrix = client.get("/api/admin/role-permissions").json()
    role = next(row for row in matrix["roles"] if row["role"] == role_name)
    return next(row for row in role["permissions"] if row["module"] == module)


def test_role_created_is_rv01_with_diff_and_reverse_deletes_role(client):
    signup(client)
    promote(client, "super_admin")
    assert _revisions(client) == []

    created = client.post("/api/admin/roles", json={"role": "manager"})
    assert created.status_code == 201
    role_id = created.json()["id"]

    [rev] = _revisions(client)
    assert rev["label"] == "RV-01" and rev["action"] == "created"
    assert rev["entity_type"] == "role" and rev["entity_id"] == role_id
    assert rev["before"] == {}
    assert rev["after"] == {"role": "manager", "status": "active"}
    assert DATE_RE.match(rev["date"])
    assert rev["date"] == datetime.fromisoformat(rev["at"]).strftime("%d-%m-%Y")

    reversed_ = client.post(f"/api/admin/revisions/{rev['id']}/reverse")
    assert reversed_.status_code == 200
    assert reversed_.json()["reversed"] == rev["id"]
    assert _role(client, "manager") is None

    revs = _revisions(client)
    assert [row["label"] for row in revs] == ["RV-02", "RV-01"]
    newest = revs[0]
    assert newest["action"] == "reversed" and newest["entity_id"] == role_id
    assert newest["before"] == {"role": "manager", "status": "active"}
    assert newest["after"] == {}
    assert DATE_RE.match(newest["date"])

    # reversed revision khud reverse nahi hoti
    again = client.post(f"/api/admin/revisions/{newest['id']}/reverse")
    assert again.status_code == 409 and again.json()["detail"]["code"] == "revision_not_reversible"


def test_role_update_shows_previous_vs_new_and_reverse_restores(client):
    signup(client)
    promote(client, "super_admin")
    role_id = client.post("/api/admin/roles", json={"role": "manager"}).json()["id"]

    updated = client.patch(f"/api/admin/roles/{role_id}", json={"status": "inactive"})
    assert updated.status_code == 200 and updated.json()["status"] == "inactive"

    newest = _revisions(client)[0]
    assert newest["label"] == "RV-02" and newest["action"] == "updated"
    assert newest["before"] == {"role": "manager", "status": "active"}
    assert newest["after"] == {"role": "manager", "status": "inactive"}
    assert DATE_RE.match(newest["date"])

    assert client.post(f"/api/admin/revisions/{newest['id']}/reverse").status_code == 200
    assert _role(client, "manager")["status"] == "active"

    restored = _revisions(client)[0]
    assert restored["action"] == "reversed"
    assert restored["before"] == {"role": "manager", "status": "inactive"}
    assert restored["after"] == {"role": "manager", "status": "active"}


def test_permission_change_diff_reverse_restores_flags(client):
    signup(client)
    promote(client, "super_admin")
    role_id = _role_id(client, "user")
    before_row = _permission(client, "user", "requests")
    assert before_row["can_view"] is True

    changed = client.put(f"/api/admin/roles/{role_id}/permissions/requests",
                         json={"can_view": False, "can_create": False, "can_edit": False, "can_delete": False})
    assert changed.status_code == 200

    newest = _revisions(client)[0]
    assert newest["label"] == "RV-01" and newest["action"] == "permissions_updated"
    assert newest["entity_id"] == role_id
    assert newest["before"] == {"role": "user", "module": "requests", "can_view": True,
                                "can_create": True, "can_edit": False, "can_delete": False}
    assert newest["after"] == {"role": "user", "module": "requests", "can_view": False,
                               "can_create": False, "can_edit": False, "can_delete": False}
    assert _permission(client, "user", "requests")["can_view"] is False

    assert client.post(f"/api/admin/revisions/{newest['id']}/reverse").status_code == 200
    restored_row = _permission(client, "user", "requests")
    assert restored_row["can_view"] is True and restored_row["can_create"] is True
    assert all(restored_row[flag] == before_row[flag] for flag in FLAGS)

    restored = _revisions(client)[0]
    assert restored["action"] == "reversed" and restored["after"]["can_view"] is True


def test_deleted_role_reverse_recreates_it_with_permissions(client):
    signup(client)
    promote(client, "super_admin")
    role_id = client.post("/api/admin/roles", json={"role": "temp"}).json()["id"]
    assert client.delete(f"/api/admin/roles/{role_id}").status_code == 200
    assert _role(client, "temp") is None

    deleted = _revisions(client)[0]
    assert deleted["action"] == "deleted" and deleted["after"] == {}
    assert deleted["before"]["role"] == "temp" and deleted["before"]["status"] == "active"
    assert isinstance(deleted["before"]["permissions"], list) and deleted["before"]["permissions"]

    assert client.post(f"/api/admin/revisions/{deleted['id']}/reverse").status_code == 200
    restored_role = _role(client, "temp")
    assert restored_role is not None and restored_role["status"] == "active"
    matrix = client.get("/api/admin/role-permissions").json()
    assert any(row["role"] == "temp" for row in matrix["roles"])


def test_revision_access_control_and_not_found(client):
    signup(client)
    assert client.get("/api/admin/revisions").status_code == 403
    assert client.post("/api/admin/revisions/1/reverse").status_code == 403

    with TestClient(app) as admin_client:
        signup(admin_client, email="revadmin@example.com")
        promote(admin_client, "admin")
        assert admin_client.get("/api/admin/revisions").status_code == 200
        assert admin_client.post("/api/admin/revisions/1/reverse").status_code == 403

    with TestClient(app) as anonymous:
        assert anonymous.get("/api/admin/revisions").status_code == 401

    promote(client, "super_admin")
    missing = client.post("/api/admin/revisions/999999/reverse")
    assert missing.status_code == 404 and missing.json()["detail"]["code"] == "revision_not_found"


def test_revision_page_is_wired_in_nav_and_route(client):
    signup(client)
    promote(client, "super_admin")
    page = client.get("/")
    assert page.status_code == 200
    js = client.get("/static/js/app.js").text
    assert "revisionPage" in js and "/admin/revisions" in js and "nav_revision" in js
    staff = client.get("/static/js/staff.js").text
    assert "export function revisionPage" in staff
    assert "/api/admin/revisions/" in staff and "rv_reverse_confirm" in staff


def test_revision_calendar_is_a_separate_page(client):
    signup(client)
    promote(client, "super_admin")
    app_js = client.get("/static/js/app.js").text
    assert "revisionCalendarPage" in app_js
    assert r"^\/admin\/revisions\/calendar$" in app_js  # calendar ka apna route
    staff = client.get("/static/js/staff.js").text
    assert "export function revisionCalendarPage" in staff

    page_fn = staff[staff.index("export function revisionPage"):staff.index("export function revisionCalendarPage")]
    calendar_fn = staff[staff.index("export function revisionCalendarPage"):]
    # Revision page par inline calendar grid ab nahi: sirf filter bar + calendar icon trigger.
    assert "rv-cal-grid" not in page_fn and "rv-cal-day" not in page_fn and "rv_wd_mon" not in page_fn
    assert 'rvCalendarTrigger("rv_open_calendar")' in page_fn
    assert 'id: "rv_clear_filter"' in page_fn and 't("rv_filter_clear")' in page_fn

    # Chhota calendar icon har revision ke DD-MM-YYYY date ke bilkul sath, na ke tab ke sath.
    card_fn = staff[staff.index("function rvCalendarTrigger"):staff.index("export function revisionPage")]
    assert "rv-cal-trigger" in card_fn and "rvCalendarTrigger()" in card_fn
    assert card_fn.index("rev.date") < card_fn.index("rvCalendarTrigger()")
    assert 'href: "#/admin/revisions/calendar"' in staff
    assert "ICONS.calendar" in staff and '"aria-label": t("rv_cal_open")' in staff

    # Calendar alag view: mahina navigation, hafte ke din, revision dots, wapas Revision.
    for needle in ('id: "rv_cal_prev"', 'id: "rv_cal_next"', 'id: "rv_cal_grid"',
                   'id: "rv_cal_title"', 'id: "rv_cal_show_all"', "rv-cal-day", "rv-cal-dot",
                   "is-selected", 'location.hash = "#/admin/revisions"',
                   "prevBtn.addEventListener", "nextBtn.addEventListener"):
        assert needle in calendar_fn, needle

    assert 'String(rev.at || "").slice(0, 10)' in staff  # ISO din se muqabla
    assert "rev.date" in staff  # nazar aane wali tareekh DD-MM-YYYY hi rahe

    for name in ("en", "ur"):
        strings = json.loads((I18N_DIR / f"{name}.json").read_text(encoding="utf-8"))
        for key in ("rv_filter_label", "rv_filter_clear", "rv_filter_all",
                    "rv_filter_showing", "rv_filter_empty", "rv_cal_hint",
                    "rv_cal_open", "rv_cal_page_title", "rv_cal_page_lead",
                    "rv_cal_back", "rv_cal_show_all", "rv_cal_prev", "rv_cal_next",
                    "rv_wd_mon", "rv_wd_tue", "rv_wd_wed", "rv_wd_thu",
                    "rv_wd_fri", "rv_wd_sat", "rv_wd_sun"):
            assert key in strings, (name, key)
