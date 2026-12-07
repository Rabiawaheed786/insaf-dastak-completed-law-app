"""Revision history: Role/Permission changes ka purana vs naya snapshot, reverse se restore."""
import json

from fastapi import APIRouter, Depends, Header
from sqlmodel import Session, select

from .db import get_session
from .messages import fail
from .models import AuditLog, Revision, Role, RolePermission, User
from .rbac import (BUILTIN_ROLES, SUPER_ADMIN, require_admin_permission,
                   require_super_admin)

router = APIRouter(prefix="/api", tags=["revisions"])
FLAGS = ("can_view", "can_create", "can_edit", "can_delete")
PAKISTAN_DATE = "%d-%m-%Y"  # 23-11-2026


def permission_snapshot(db: Session, role_id: int) -> list[dict]:
    rows = db.exec(select(RolePermission).where(RolePermission.role_id == role_id)
                   .order_by(RolePermission.module)).all()
    return [{"module": row.module, **{flag: bool(getattr(row, flag)) for flag in FLAGS}}
            for row in rows]


def record_revision(db: Session, actor_id: int | None, entity_id: int, action: str,
                    before: dict, after: dict) -> None:
    db.add(Revision(entity_type="role", entity_id=entity_id, action=action,
                    before=json.dumps(before, sort_keys=True),
                    after=json.dumps(after, sort_keys=True), created_by=actor_id))


def _out(rev: Revision, actors: dict[int, str]) -> dict:
    return {"id": rev.id, "label": f"RV-{rev.id:02d}", "entity_type": rev.entity_type,
            "entity_id": rev.entity_id, "action": rev.action,
            "before": json.loads(rev.before or "{}"), "after": json.loads(rev.after or "{}"),
            "date": rev.created_at.strftime(PAKISTAN_DATE), "at": rev.created_at.isoformat(),
            "actor": actors.get(rev.created_by, "system")}


@router.get("/admin/revisions")
def list_revisions(_: User = Depends(require_admin_permission("roles_permissions")),
                   db: Session = Depends(get_session)):
    """Revision tab: labels RV-01... aur Pakistani tareekh DD-MM-YYYY ke saath."""
    actors = {u.id: u.email for u in db.exec(select(User)).all()}
    rows = db.exec(select(Revision).order_by(Revision.id.desc())).all()
    return {"revisions": [_out(row, actors) for row in rows]}


def _apply_role_state(db: Session, role: Role, state: dict, lang: str) -> None:
    new_name = state.get("role")
    if new_name and new_name != role.role:
        if role.role in BUILTIN_ROLES:
            raise fail(409, "role_protected", lang)
        if db.exec(select(Role).where(Role.role == new_name)).first():
            raise fail(409, "role_exists", lang)
        old_name = role.role
        role.role = new_name
        for user in db.exec(select(User).where(User.role == old_name)).all():
            user.role = new_name
            db.add(user)
    status = state.get("status")
    if status is not None:
        if status not in ("active", "inactive"):
            raise fail(422, "role_status_invalid", lang)
        if role.role == SUPER_ADMIN and status != "active":
            raise fail(409, "role_protected", lang)
        role.status = status


def _reverse_created(db: Session, rev: Revision, lang: str) -> tuple[dict, dict]:
    role = db.get(Role, rev.entity_id)
    if not role:
        raise fail(404, "revision_not_reversible", lang)
    if role.role in BUILTIN_ROLES:
        raise fail(409, "role_protected", lang)
    if db.exec(select(User).where(User.role == role.role)).first():
        raise fail(409, "role_in_use", lang)
    before = {"role": role.role, "status": role.status}
    for row in db.exec(select(RolePermission).where(RolePermission.role_id == role.id)).all():
        db.delete(row)
    db.delete(role)
    return before, {}


def _reverse_deleted(db: Session, rev: Revision, state: dict, lang: str) -> tuple[dict, dict]:
    name = state.get("role")
    if not name:
        raise fail(422, "revision_not_reversible", lang)
    if db.exec(select(Role).where(Role.role == name)).first():
        raise fail(409, "role_exists", lang)
    role = Role(role=name, status=state.get("status", "active"))
    db.add(role)
    db.flush()
    for perm in state.get("permissions") or []:
        db.add(RolePermission(role_id=role.id, module=perm["module"],
                              **{flag: bool(perm.get(flag)) for flag in FLAGS}))
    db.refresh(role)
    return {}, {"role": role.role, "status": role.status,
                "permissions": permission_snapshot(db, role.id)}


def _reverse_permissions(db: Session, rev: Revision, state: dict, lang: str) -> tuple[dict, dict]:
    module = state.get("module")
    row = db.exec(select(RolePermission).where(RolePermission.role_id == rev.entity_id,
                                               RolePermission.module == module)).first()
    role = db.get(Role, rev.entity_id)
    if not row or not role:
        raise fail(404, "revision_not_reversible", lang)
    current = {"role": role.role, "module": module,
               **{flag: bool(getattr(row, flag)) for flag in FLAGS}}
    for flag in FLAGS:
        setattr(row, flag, bool(state.get(flag, False)))
    db.add(row)
    return current, {"role": role.role, "module": module,
                     **{flag: bool(getattr(row, flag)) for flag in FLAGS}}


@router.post("/admin/revisions/{revision_id}/reverse")
def reverse_revision(revision_id: int, admin: User = Depends(require_super_admin),
                     db: Session = Depends(get_session),
                     x_lang: str | None = Header(default=None)):
    """Purani state wapas lao aur ek nayi revision (aaj ki DD-MM-YYYY tareekh) likho."""
    lang = x_lang or admin.language
    rev = db.get(Revision, revision_id)
    if not rev:
        raise fail(404, "revision_not_found", lang)
    before = json.loads(rev.before or "{}")
    after = json.loads(rev.after or "{}")
    if rev.action == "reversed":
        raise fail(409, "revision_not_reversible", lang)
    if rev.action == "created":
        current, restored = _reverse_created(db, rev, lang)
    elif rev.action == "deleted":
        current, restored = _reverse_deleted(db, rev, before, lang)
    elif rev.action == "permissions_updated":
        current, restored = _reverse_permissions(db, rev, before, lang)
    else:  # updated ya reversed: role ka name/status snapshot wapas
        role = db.get(Role, rev.entity_id)
        if not role:
            raise fail(404, "revision_not_reversible", lang)
        current = {"role": role.role, "status": role.status}
        _apply_role_state(db, role, before, lang)
        db.add(role)
        restored = {"role": role.role, "status": role.status}
    record_revision(db, admin.id, rev.entity_id, "reversed", current, restored)
    db.add(AuditLog(actor_id=admin.id, action="revision_reversed",
                    detail=json.dumps({"revision_id": rev.id, "entity_id": rev.entity_id},
                                      sort_keys=True)))
    db.commit()
    revs = db.exec(select(Revision).order_by(Revision.id.desc())).all()
    actors = {u.id: u.email for u in db.exec(select(User)).all()}
    return {"reversed": rev.id, "revision": _out(revs[0], actors)}
