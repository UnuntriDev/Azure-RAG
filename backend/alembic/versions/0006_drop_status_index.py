"""drop the unused index on documents (status, created_at)

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-31

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0006"
down_revision: str = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_index("ix_documents_status_created_at", table_name="documents")


def downgrade() -> None:
    op.create_index("ix_documents_status_created_at", "documents", ["status", "created_at"])
