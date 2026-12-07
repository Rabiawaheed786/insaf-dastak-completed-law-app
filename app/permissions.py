import json
from typing import Literal

from fastapi import APIRouter, Depends, Header
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, StrictBool
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from .db import get_session, module_enabled
from .messages import fail
from .models import AuditLog, Module, Role, RolePermission, User
from .rbac import require_permission, require_super_admin
from .revisions import record_revision

PermissionModule = Literal["dashboard", "documents", "rag_chat", "users", "roles_permissions",
                          "knowledge_base", "requests"]
MODULES = ("dashboard", "documents", "rag_chat", "users", "roles_permissions",
           "knowledge_base", "requests")
FLAGS = ("can_view", "can_create", "can_edit", "can_delete")
DEFAULT_PERMISSIONS = {
    # Log Management nav/endpoint ka darwaza: admins login logs dekh sakte hain (view-only).
    "super_admin": {**{module: (True, True, True, True) for module in MODULES},
                    "login_logs": (True, True, True, True)},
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
        # Apni maujooda KB dekh sakta hai aur chat kar sakta hai; banana/edit/delete admin ka kaam.
        "knowledge_base": (True, False, False, False),
        # Apni request bana/see sakta hai; sab requests dekhna/manage karna admin ka kaam.
        "requests": (True, True, False, False),
        "login_logs": (False, False, False, False),
    },
}

router = APIRouter(prefix="/api/admin", tags=["role-permissions"])


def seed_role_permissions(db: Session):
    roles = db.exec(select(Role).where(Role.role.in_(DEFAULT_PERMISSIONS))).all()
    for role in roles:
        for module, flags in DEFAULT_PERMISSIONS[role.role].items():
            query = select(RolePermission).where(RolePermission.role_id == role.id,
                                                 RolePermission.module == module)
            if db.exec(query).first():
                continue
            try:
                with db.begin_nested():
                    db.add(RolePermission(role_id=role.id, module=module, **dict(zip(FLAGS, flags))))
                    db.flush()
            except IntegrityError:
                if not db.exec(query).first():
                    raise
    db.commit()


def _matrix_modules(db: Session) -> list[str]:
    """Enabled modules jo matrix mein permission rows rakhte hain (seed defaults + naye enabled)."""
    catalogue = db.exec(select(Module).order_by(Module.id)).all()
    stored = {row.module for row in db.exec(select(RolePermission)).all()}
    keys = {row.key for row in catalogue}
    modules = [row.key for row in catalogue if row.is_enabled and row.key in stored]
    modules += [module for module in MODULES if module not in keys]
    return modules


@router.get("/role-permissions")
def get_role_permissions(_: User = Depends(require_permission("roles_permissions", "view")),
                         db: Session = Depends(get_session)):
    roles = db.exec(select(Role).order_by(Role.id)).all()
    modules = _matrix_modules(db)
    permissions = [row for row in db.exec(select(RolePermission).order_by(RolePermission.module)).all()
                   if row.module in modules]
    return {"modules": modules, "roles": [
        {"id": role.id, "role": role.role, "status": role.status,
         "permissions": [row.model_dump() for row in permissions if row.role_id == role.id]}
        for role in roles
    ]}


class PermissionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    can_view: StrictBool
    can_create: StrictBool
    can_edit: StrictBool
    can_delete: StrictBool


def _invalid_module(module: str):
    # Purane tests literal allowlist ki tarah hi 422 dekhte hain, lekin naye modules bhi edit ho sakein.
    raise RequestValidationError([{
        "type": "literal_error", "loc": ("path", "module"),
        "msg": "Input should be a valid module key", "input": module,
    }])


@router.put("/roles/{role_id}/permissions/{module}",
            dependencies=[Depends(require_permission("roles_permissions", "edit"))])
def update_role_permission(role_id: int, module: str, data: PermissionIn,
                           admin: User = Depends(require_super_admin), db: Session = Depends(get_session),
                           x_lang: str | None = Header(default=None)):
    lang = x_lang or admin.language
    known = {row.key for row in db.exec(select(Module)).all()}
    if module not in known | set(MODULES):
        _invalid_module(module)
    if not module_enabled(db, module):
        raise fail(403, "module_disabled", lang)
    role = db.get(Role, role_id)
    row = db.exec(select(RolePermission).where(RolePermission.role_id == role_id,
                                              RolePermission.module == module)).first()
    if not role or not row:
        raise fail(404, "permission_not_found", lang)
    values = data.model_dump()
    if role.role == "super_admin" and not all(values.values()):
        raise fail(409, "super_admin_permissions_locked", lang)
    before = {flag: getattr(row, flag) for flag in FLAGS}
    if before != values:
        for flag, value in values.items():
            setattr(row, flag, value)
        db.add(row)
        record_revision(db, admin.id, role.id, "permissions_updated",
                        {"role": role.role, "module": module, **before},
                        {"role": role.role, "module": module, **values})
        db.add(AuditLog(actor_id=admin.id, action="role_permissions_updated", detail=json.dumps(
            {"role_id": role.id, "module": module, "before": before, "after": values}, sort_keys=True)))
        db.commit()
        db.refresh(row)
    return row.model_dump()
