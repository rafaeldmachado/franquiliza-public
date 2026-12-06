"""Retain storefront registrations and product likes after withdrawal."""

from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE storefront_customers
            ADD COLUMN name_encrypted varchar,
            ADD COLUMN unsubscribed_at timestamptz;
        ALTER TABLE storefront_likes ADD COLUMN unliked_at timestamptz;
    """)


def downgrade():
    raise RuntimeError(
        "Restore a verified backup to downgrade storefront customer history"
    )
