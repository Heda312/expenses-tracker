"""chat_messages (riwayat chatbot)

Revision ID: b6_chat_messages
Revises: b5_sync
Create Date: 2026-11-24 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa

revision = "b6_chat_messages"
down_revision = "b5_sync"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "chat_messages" not in set(insp.get_table_names()):
        op.create_table(
            "chat_messages",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("client_id", sa.String(36), nullable=True, unique=True),
            sa.Column("session_id", sa.String(36), nullable=False),
            sa.Column("role", sa.String(16), nullable=False, server_default="user"),
            sa.Column("content", sa.Text(), nullable=False, server_default=""),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.Column("updated_at", sa.DateTime(), nullable=True),
            sa.Column("deleted_at", sa.DateTime(), nullable=True),
        )
    existing_idx = {ix["name"] for ix in insp.get_indexes("chat_messages")}
    if "ix_chat_messages_session_id" not in existing_idx:
        op.create_index("ix_chat_messages_session_id", "chat_messages", ["session_id"])
    if "ix_chat_messages_updated_at" not in existing_idx:
        op.create_index("ix_chat_messages_updated_at", "chat_messages", ["updated_at"])


def downgrade() -> None:
    op.drop_table("chat_messages")
