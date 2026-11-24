"""users.role_id link and knowledge_base/requests permission rows

Revision ID: 0014
Revises: 0013
"""
from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op


revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

NEW_MODULES = ("knowledge_base", "requests")
NEW_MATRIX = {
    "super_admin": {module: (True, True, True, True) for module in NEW_MODULES},
    "admin": {module: (True, True, True, True) for module in NEW_MODULES},
    "user": {
        "knowledge_base": (True, False, False, False),
        "requests": (True, True, False, False),
    },
}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if inspector.has_table("users"):
        columns = {column["name"] for column in inspector.get_columns("users")}
        if "role_id" not in columns:
            if bind.dialect.name == "postgresql":
                op.add_column("users", sa.Column("role_id", sa.Integer(),
                                                 sa.ForeignKey("roles.id"), nullable=True))
            else:
                op.add_column("users", sa.Column("role_id", sa.Integer(), nullable=True))
        indexes = {index["name"] for index in sa.inspect(bind).get_indexes("users")}
        if "ix_users_role_id" not in indexes:
            op.create_index("ix_users_role_id", "users", ["role_id"])
        # Backfill only rows that are still unlinked; custom/manual links stay untouched.
        if bind.dialect.name == "postgresql":
            bind.execute(sa.text(
                "UPDATE users SET role_id = roles.id FROM roles "
                "WHERE roles.role = users.role AND users.role_id IS NULL"
            ))
        else:
            bind.execute(sa.text(
                "UPDATE users SET role_id = (SELECT id FROM roles WHERE roles.role = users.role) "
                "WHERE users.role_id IS NULL"
            ))

    if not inspector.has_table("role_permissions"):
        return
    roles = sa.table("roles", sa.column("id", sa.Integer()), sa.column("role", sa.String()))
    role_ids = dict(bind.execute(sa.select(roles.c.role, roles.c.id)).all())
    permissions = sa.table(
        "role_permissions", sa.column("role_id", sa.Integer()), sa.column("module", sa.String()),
        *(sa.column(f"can_{action}", sa.Boolean()) for action in ("view", "create", "edit", "delete")),
        sa.column("created_at", sa.DateTime()), sa.column("updated_at", sa.DateTime()),
    )
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    for role, entries in NEW_MATRIX.items():
        if role not in role_ids:
            continue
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
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("role_permissions"):
        bind.execute(sa.text(
            "DELETE FROM role_permissions WHERE module IN ('knowledge_base', 'requests')"
        ))
    if inspector.has_table("users"):
        columns = {column["name"] for column in inspector.get_columns("users")}
        if "role_id" in columns:
            if bind.dialect.name == "postgresql":
                for fk in inspector.get_foreign_keys("users"):
                    if fk["constrained_columns"] == ["role_id"] and fk["name"]:
                        op.drop_constraint(fk["name"], "users", type_="foreignkey")
            op.drop_index("ix_users_role_id", table_name="users")
            op.drop_column("users", "role_id")
