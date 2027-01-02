"""add documents.content_hash and messages.rating

Both are nullable, so the previous version keeps working while this one rolls out.

Revision ID: 0009
Revises: 0008
Create Date: 2027-01-02

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0009"
down_revision: str = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("documents", sa.Column("content_hash", sa.String(64), nullable=True))
    op.add_column("messages", sa.Column("rating", sa.String(4), nullable=True))


def downgrade() -> None:
    op.drop_column("messages", "rating")
    op.drop_column("documents", "content_hash")
