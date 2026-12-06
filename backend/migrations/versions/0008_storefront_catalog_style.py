"""Enable the editorial catalog style for the existing Milon preset."""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        WITH changed AS (
            UPDATE storefront_brands
            SET theme = (theme::jsonb || '{"catalog_style":"editorial"}'::jsonb)::json,
                version = version + 1
            WHERE id = 'milon' AND theme->>'catalog_style' IS NULL
            RETURNING id, version
        )
        INSERT INTO storefront_brand_changes (brand_id, version, subject, created_at)
        SELECT id, version, 'migration:0008', now() FROM changed
    """)


def downgrade():
    # Earlier code can ignore the extra theme field. Keep the brand change audit.
    pass
