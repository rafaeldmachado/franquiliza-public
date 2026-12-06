"""Add provider and certificate metadata to bank links."""

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE bank_balance_feeds
        ADD COLUMN provider VARCHAR(20) NOT NULL DEFAULT 'openi',
        ADD COLUMN account_suffix VARCHAR(4),
        ADD COLUMN certificate_expires_at TIMESTAMPTZ
    """)


def downgrade():
    raise RuntimeError(
        "Preserve provider data and roll back with a compatible application release"
    )
