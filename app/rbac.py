from typing import Literal

from fastapi import Depends, Header
from sqlmodel import Session, select

from .auth import current_user
from .db import get_session, module_enabled
from .messages import fail
from .models import Role, RolePermission, User

USER = "user"
SUPER_ADMIN = "super_admin"
LEGACY_ADMIN = "admin"
STAFF_ROLES = (SUPER_ADMIN, LEGACY_ADMIN, "lawyer")
ADMIN_ROLES = (SUPER_ADMIN, LEGACY_ADMIN)  # purana admin bhi admin ke kaam kar sakta hai
BUILTIN_ROLES = {USER, LEGACY_ADMIN, SUPER_ADMIN}


def get_current_user(user: User = Depends(current_user)) -> User:
    return user


def require_permission(module: str, action: Literal["view", "create", "edit", "delete"]):
    column = getattr(RolePermission, f"can_{action}")

    def check(user: User = Depends(get_current_user), db: Session = Depends(get_session),
              x_lang: str | None = Header(default=None)) -> User:
        if not module_enabled(db, module):
            raise fail(403, "module_disabled", x_lang or user.language)
        permission = db.exec(select(RolePermission).join(Role).where(
            Role.role == user.role, Role.status == "active",
            RolePermission.module == module, column.is_(True),
        )).first()
        if not permission:
            raise fail(403, "forbidden", x_lang or user.language)
        return user

    return check


def require_admin_permission(module: str, action: Literal["view", "create", "edit", "delete"] = "view"):
    """Admin panel route: permission ke saath admin/super_admin role bhi zaroori."""
    check = require_permission(module, action)

    def dep(user: User = Depends(check), x_lang: str | None = Header(default=None)) -> User:
        if user.role not in ADMIN_ROLES:
            raise fail(403, "forbidden", x_lang or user.language)
        return user

    return dep


def is_super_admin(user: User) -> bool:
    return user.role == SUPER_ADMIN


def require_super_admin(user: User = Depends(get_current_user),
                        x_lang: str | None = Header(default=None)) -> User:
    if not is_super_admin(user):
        raise fail(403, "forbidden", x_lang or user.language)
    return user
