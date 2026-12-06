"""Store sale lookup keys and refresh photo eligibility for catalog snapshots."""

from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def invalidate():
    op.execute("""
        UPDATE storefront_catalog_state
        SET published_revision = NULL, requested_at = now()
    """)


def upgrade():
    op.execute("""
        ALTER TABLE storefront_catalog_variants
        ADD COLUMN connection_id varchar,
        ADD COLUMN external_id varchar
    """)
    invalidate()


def downgrade():
    op.execute("""
        ALTER TABLE storefront_catalog_variants
        DROP COLUMN connection_id,
        DROP COLUMN external_id
    """)
    invalidate()
