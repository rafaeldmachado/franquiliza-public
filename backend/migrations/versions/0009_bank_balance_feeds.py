"""Add scoped Open Finance balance feeds."""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE bank_balance_feeds (
            id VARCHAR PRIMARY KEY,
            tenant_id VARCHAR NOT NULL,
            store_id VARCHAR NOT NULL,
            item_id VARCHAR(36) NOT NULL UNIQUE,
            label VARCHAR(80) NOT NULL,
            credentials VARCHAR,
            next_poll_at TIMESTAMPTZ,
            last_sync_at TIMESTAMPTZ,
            error VARCHAR,
            FOREIGN KEY (store_id, tenant_id) REFERENCES stores (id, tenant_id)
        )
    """)
    op.execute(
        "CREATE INDEX ix_bank_balance_feeds_due ON bank_balance_feeds (next_poll_at)"
    )


def downgrade():
    raise RuntimeError(
        "Restore a verified backup; destructive downgrade is not automatic"
    )
