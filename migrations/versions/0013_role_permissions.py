from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op


revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("role_permissions"):
        op.create_table(
            "role_permissions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("role_id", sa.Integer(), sa.ForeignKey("roles.id"), nullable=False),
            sa.Column("module", sa.String(), nullable=False),
            sa.Column("can_view", sa.Boolean(), server_default=sa.false(), nullable=False),
            sa.Column("can_create", sa.Boolean(), server_default=sa.false(), nullable=False),
            sa.Column("can_edit", sa.Boolean(), server_default=sa.false(), nullable=False),
            sa.Column("can_delete", sa.Boolean(), server_default=sa.false(), nullable=False),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.current_timestamp(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), server_default=sa.func.current_timestamp(), nullable=False),
            sa.UniqueConstraint("role_id", "module", name="uq_role_permissions_role_module"),
        )
        if bind.dialect.name == "postgresql":
            op.execute("ALTER TABLE role_permissions ENABLE ROW LEVEL SECURITY")
    modules = ("dashboard", "documents", "rag_chat", "users", "roles_permissions")
    matrix = {
        "super_admin": {module: (True, True, True, True) for module in modules},
        "admin": {
            "dashboard": (True, False, False, False),
            "documents": (True, True, True, True),
            "rag_chat": (True, True, True, True),
            "users": (True, True, True, True),
            "roles_permissions": (True, False, False, False),
        },
        "user": {
            "dashboard": (False, False, False, False),
            "documents": (True, False, False, False),
            "rag_chat": (True, True, False, False),
            "users": (False, False, False, False),
            "roles_permissions": (False, False, False, False),
        },
    }
    roles = sa.table("roles", sa.column("id", sa.Integer()), sa.column("role", sa.String()))
    role_ids = dict(bind.execute(sa.select(roles.c.role, roles.c.id)).all())
    permissions = sa.table(
        "role_permissions", sa.column("role_id", sa.Integer()), sa.column("module", sa.String()),
        *(sa.column(f"can_{action}", sa.Boolean()) for action in ("view", "create", "edit", "delete")),
        sa.column("created_at", sa.DateTime()), sa.column("updated_at", sa.DateTime()),
    )
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    for role, entries in matrix.items():
        for module, flags in entries.items():
            query = sa.select(permissions.c.role_id).where(
                permissions.c.role_id == role_ids[role], permissions.c.module == module)
            if bind.execute(query).first() is None:
                bind.execute(permissions.insert().values(
                    role_id=role_ids[role], module=module,
                    **dict(zip(("can_view", "can_create", "can_edit", "can_delete"), flags)),
                    created_at=now, updated_at=now,
                ))


def downgrade() -> None:
    op.drop_table("role_permissions")
