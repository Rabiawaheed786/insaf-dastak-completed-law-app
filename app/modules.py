"""Dynamic module catalogue: enable/disable features aur unhe permission matrix se jodna."""
import json
import re

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from .db import enabled_module_keys, get_session
from .messages import fail
from .models import AuditLog, Module, Role, RolePermission, User
from .rbac import require_permission, require_super_admin

router = APIRouter(prefix="/api", tags=["modules"])
KEY_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")

# Order matters: permission matrix legacy modules pehle, phir naye feature modules.
# Naye feature modules band shuru hote hain; admin Permission List se on karta hai.
SEED_MODULES = (
    ("dashboard", "Dashboard", True),
    ("documents", "Documents", True),
    ("rag_chat", "RAG Chat", True),
    ("users", "User Detail", True),
    ("roles_permissions", "Role Management", True),
    ("knowledge_base", "Knowledge Base", True),
    ("requests", "Legal Requests", True),
    ("user_detail", "User Detail (feature)", False),
    ("role_management", "Role Management (feature)", False),
    ("permission_matrix", "Permission Matrix", False),
    ("chatbot", "Chatbot", False),
    ("database", "Database", False),
    ("audit_logs", "Audit Logs", True),
    ("login_logs", "Login Logs", True),
)


def seed_modules(db: Session):
    for key, label, enabled in SEED_MODULES:
        if db.exec(select(Module).where(Module.key == key)).first():
            continue
        try:
            with db.begin_nested():
                db.add(Module(key=key, label=label, is_enabled=enabled))
                db.flush()
        except IntegrityError:
            if not db.exec(select(Module).where(Module.key == key)).first():
                raise
    db.commit()


def _grant_rows(db: Session, module: Module):
    """Enabled module ko har active role ke matrix mein laane ke liye permission rows."""
    for role in db.exec(select(Role).where(Role.status == "active")).all():
        exists = db.exec(select(RolePermission).where(
            RolePermission.role_id == role.id, RolePermission.module == module.key)).first()
        if not exists:
            # Super admin ka full access matrix ke saath server par bhi sach ho.
            full = role.role == "super_admin"
            db.add(RolePermission(role_id=role.id, module=module.key, can_view=full,
                                  can_create=full, can_edit=full, can_delete=full))


def _dump(module: Module) -> dict:
    return {"id": module.id, "key": module.key, "label": module.label,
            "is_enabled": bool(module.is_enabled), "created_at": module.created_at.isoformat()}


@router.get("/modules")
def public_modules(db: Session = Depends(get_session)):
    """Login ke baad nav/feature gating ke liye; sirf keys, koi permission nahi."""
    return {"modules": enabled_module_keys(db)}


class ModuleIn(BaseModel):
    key: str
    label: str = ""
    is_enabled: bool = False


@router.get("/admin/modules")
def list_modules(_: User = Depends(require_permission("roles_permissions", "view")),
                 db: Session = Depends(get_session)):
    return {"modules": [_dump(row) for row in db.exec(select(Module).order_by(Module.id)).all()]}


@router.post("/admin/modules", status_code=201)
def create_module(data: ModuleIn, admin: User = Depends(require_super_admin),
                  db: Session = Depends(get_session), x_lang: str | None = Header(default=None)):
    lang = x_lang or admin.language
    key = data.key.strip()
    label = data.label.strip()[:80]
    if not KEY_RE.match(key):
        raise fail(422, "module_key_invalid", lang)
    if db.exec(select(Module).where(Module.key == key)).first():
        raise fail(409, "module_exists", lang)
    module = Module(key=key, label=label or key.replace("_", " ").title(), is_enabled=data.is_enabled)
    db.add(module)
    db.flush()
    if data.is_enabled:
        _grant_rows(db, module)
    db.add(AuditLog(actor_id=admin.id, action="module_created", detail=json.dumps(
        {"key": key, "enabled": data.is_enabled}, sort_keys=True)))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise fail(409, "module_exists", lang)
    db.refresh(module)
    return _dump(module)


@router.patch("/admin/modules/{module_id}/toggle")
def toggle_module(module_id: int, admin: User = Depends(require_super_admin),
                  db: Session = Depends(get_session), x_lang: str | None = Header(default=None)):
    lang = x_lang or admin.language
    module = db.get(Module, module_id)
    if not module:
        raise fail(404, "module_not_found", lang)
    if module.key == "roles_permissions":
        raise fail(409, "module_protected", lang)
    module.is_enabled = not module.is_enabled
    if module.is_enabled:
        _grant_rows(db, module)  # matrix mein har role ke liye dikhe
    db.add(module)
    db.add(AuditLog(actor_id=admin.id, action="module_toggled", detail=json.dumps(
        {"key": module.key, "enabled": module.is_enabled}, sort_keys=True)))
    db.commit()
    db.refresh(module)
    return _dump(module)
