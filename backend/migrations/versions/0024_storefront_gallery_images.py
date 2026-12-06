"""Store downloaded gallery images within the authoring store."""

from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE storefront_gallery_images (
            store_id varchar NOT NULL,
            tenant_id varchar NOT NULL,
            digest varchar(64) NOT NULL,
            content bytea NOT NULL,
            PRIMARY KEY (store_id, digest),
            FOREIGN KEY (store_id, tenant_id) REFERENCES stores (id, tenant_id) ON DELETE CASCADE
        )
    """)
    op.execute("ALTER TABLE storefront_gallery_images ENABLE ROW LEVEL SECURITY")
    scope = "tenant_id = current_setting('app.tenant_id', true) AND store_id = current_setting('app.store_id', true)"
    op.execute(f"""
        CREATE POLICY storefront_gallery_scope ON storefront_gallery_images
        USING ({scope}) WITH CHECK ({scope})
    """)


def downgrade():
    raise RuntimeError("Restore a verified backup to downgrade managed gallery images")
