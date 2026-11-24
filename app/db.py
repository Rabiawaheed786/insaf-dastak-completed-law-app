from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, create_engine, select

from .config import settings
from .models import Module, Role, RolePermission, User

_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}
if settings.database_url.startswith("postgresql"):
    _args = {"sslmode": "require", "connect_timeout": 10}
engine = create_engine(settings.database_url, connect_args=_args, pool_pre_ping=True)


def get_session():
    with Session(engine) as session:
        yield session


PERMISSION_FLAGS = ("can_view", "can_create", "can_edit", "can_delete")


def role_id_for(db: Session, role_name: str | None) -> int | None:
    if not role_name:
        return None
    role = db.exec(select(Role).where(Role.role == role_name)).first()
    return role.id if role else None


def sync_role_id(db: Session, user: User) -> User:
    """User.role hamesha role_id se seedha juda rahe (roles table mein maujood roles ke liye)."""
    user.role_id = role_id_for(db, user.role)
    return user


def permissions_for(db: Session, role_name: str | None) -> dict[str, dict[str, bool]]:
    """Sirf active role ki permissions; role inactive ya catalogue mein na ho to khali."""
    if not role_name:
        return {}
    role = db.exec(select(Role).where(Role.role == role_name, Role.status == "active")).first()
    if not role:
        return {}
    rows = db.exec(select(RolePermission).where(RolePermission.role_id == role.id)).all()
    return {row.module: {flag: bool(getattr(row, flag)) for flag in PERMISSION_FLAGS} for row in rows}


def module_enabled(db: Session, key: str) -> bool:
    """Catalogue mein na ho to purana module maan kar chalta rehta hai."""
    row = db.exec(select(Module).where(Module.key == key)).first()
    return row is None or bool(row.is_enabled)


def enabled_module_keys(db: Session) -> list[str]:
    return [row.key for row in db.exec(select(Module).order_by(Module.id)).all() if row.is_enabled]


def seed_roles(db: Session):
    for name in ("super_admin", "admin", "user"):
        if db.exec(select(Role).where(Role.role == name)).first():
            continue
        try:
            with db.begin_nested():
                db.add(Role(role=name))
                db.flush()
        except IntegrityError:
            if not db.exec(select(Role).where(Role.role == name)).first():
                raise
    db.commit()
