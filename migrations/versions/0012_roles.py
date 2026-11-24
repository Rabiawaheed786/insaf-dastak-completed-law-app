from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op


revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("roles"):
        op.create_table(
            "roles",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("role", sa.String(), nullable=False),
            sa.Column("status", sa.String(), server_default="active", nullable=False),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.current_timestamp(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), server_default=sa.func.current_timestamp(), nullable=False),
            sa.UniqueConstraint("role", name="uq_roles_role"),
        )
        if bind.dialect.name == "postgresql":
            op.execute("ALTER TABLE roles ENABLE ROW LEVEL SECURITY")
    roles = sa.table(
        "roles", sa.column("role", sa.String()), sa.column("status", sa.String()),
        sa.column("created_at", sa.DateTime()), sa.column("updated_at", sa.DateTime()),
    )
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    for name in ("super_admin", "admin", "user"):
        if bind.execute(sa.select(roles.c.role).where(roles.c.role == name)).first() is None:
            bind.execute(roles.insert().values(role=name, status="active", created_at=now, updated_at=now))


def downgrade() -> None:
    op.drop_table("roles")
