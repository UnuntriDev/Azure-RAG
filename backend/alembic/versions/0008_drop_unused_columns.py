"""drop columns nothing uses: documents.blob_url and query_logs.conversation_id

The blob name comes from the document id. Chat answers are no longer copied to query_logs.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-31

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from alembic import op

revision: str = "0008"
down_revision: str = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_column("documents", "blob_url")
    # Without the link, deleting a conversation would leave these copies of its text behind.
    op.execute("DELETE FROM query_logs WHERE conversation_id IS NOT NULL")
    op.drop_index("ix_query_logs_conversation_id", table_name="query_logs")
    op.drop_column("query_logs", "conversation_id")


def downgrade() -> None:
    op.add_column(
        "query_logs",
        sa.Column(
            "conversation_id",
            UUID(as_uuid=True),
            sa.ForeignKey("conversations.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    op.create_index("ix_query_logs_conversation_id", "query_logs", ["conversation_id"])
    op.add_column("documents", sa.Column("blob_url", sa.Text(), nullable=False, server_default=""))
