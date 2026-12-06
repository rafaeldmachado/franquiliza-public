"""Share approved catalog media by storefront brand and product identity."""

from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE storefront_brand_media (
            brand_id VARCHAR NOT NULL REFERENCES storefront_brands(id),
            reference VARCHAR(100) NOT NULL,
            selector_key VARCHAR(64) NOT NULL,
            data JSON NOT NULL,
            subject VARCHAR NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL,
            PRIMARY KEY (brand_id, reference, selector_key)
        )
    """)
    op.execute("""
        CREATE TABLE storefront_brand_images (
            brand_id VARCHAR NOT NULL REFERENCES storefront_brands(id),
            digest VARCHAR(64) NOT NULL,
            content BYTEA NOT NULL,
            subject VARCHAR NOT NULL,
            created_at TIMESTAMPTZ NOT NULL,
            PRIMARY KEY (brand_id, digest)
        )
    """)
    op.execute("""
        CREATE TABLE storefront_brand_import_keys (
            brand_id VARCHAR NOT NULL PRIMARY KEY REFERENCES storefront_brands(id),
            digest VARCHAR(64) NOT NULL,
            expires_at TIMESTAMPTZ NOT NULL
        )
    """)


def downgrade():
    raise RuntimeError("Restore a verified backup to downgrade storefront brand media")
