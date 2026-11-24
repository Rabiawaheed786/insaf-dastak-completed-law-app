"""Dynamic module catalogue, TOTP 2FA columns and login logs

Revision ID: 0015
Revises: 0014
"""
from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op


revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

MODULES = (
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


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if not inspector.has_table("modules"):
        op.create_table(
            "modules",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("key", sa.String(), nullable=False),
            sa.Column("label", sa.String(), server_default="", nullable=False),
            sa.Column("is_enabled", sa.Boolean(), server_default=sa.true(), nullable=False),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.current_timestamp(), nullable=False),
            sa.UniqueConstraint("key", name="uq_modules_key"),
        )
        op.create_index("ix_modules_key", "modules", ["key"], unique=True)

    if not inspector.has_table("login_logs"):
        op.create_table(
            "login_logs",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("user_name", sa.String(), server_default="", nullable=False),
            sa.Column("user_email", sa.String(), server_default="", nullable=False),
            sa.Column("login_time", sa.DateTime(), server_default=sa.func.current_timestamp(), nullable=False),
            sa.Column("status", sa.String(), server_default="success", nullable=False),
            sa.Column("ip_address", sa.String(), server_default="", nullable=False),
        )
        op.create_index("ix_login_logs_user_id", "login_logs", ["user_id"])
        op.create_index("ix_login_logs_login_time", "login_logs", ["login_time"])

    inspector = sa.inspect(bind)
    if inspector.has_table("users"):
        columns = {column["name"] for column in inspector.get_columns("users")}
        if "totp_secret" not in columns:
            op.add_column("users", sa.Column("totp_secret", sa.String(),
                                             server_default="", nullable=False))
        if "is_2fa_enabled" not in columns:
            op.add_column("users", sa.Column("is_2fa_enabled", sa.Boolean(),
                                             server_default=sa.false(), nullable=False))

    inspector = sa.inspect(bind)
    if inspector.has_table("sessions"):
        columns = {column["name"] for column in inspector.get_columns("sessions")}
        if "pending_2fa" not in columns:
            op.add_column("sessions", sa.Column("pending_2fa", sa.Boolean(),
                                                server_default=sa.false(), nullable=False))

    modules = sa.table(
        "modules",
        sa.column("key", sa.String()), sa.column("label", sa.String()),
        sa.column("is_enabled", sa.Boolean()), sa.column("created_at", sa.DateTime()),
    )
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    for key, label, enabled in MODULES:
        if bind.execute(sa.select(modules.c.key).where(modules.c.key == key)).first() is None:
            bind.execute(modules.insert().values(key=key, label=label, is_enabled=enabled,
                                                 created_at=now))


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("login_logs"):
        op.drop_table("login_logs")
    if inspector.has_table("modules"):
        op.drop_table("modules")
    if inspector.has_table("sessions"):
        columns = {column["name"] for column in inspector.get_columns("sessions")}
        if "pending_2fa" in columns:
            op.drop_column("sessions", "pending_2fa")
    if inspector.has_table("users"):
        columns = {column["name"] for column in inspector.get_columns("users")}
        if "totp_secret" in columns:
            op.drop_column("users", "totp_secret")
        if "is_2fa_enabled" in columns:
            op.drop_column("users", "is_2fa_enabled")
