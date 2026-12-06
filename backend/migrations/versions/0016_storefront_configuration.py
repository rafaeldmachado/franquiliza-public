"""Store facet definitions separately and retain catalog dates for ranking."""

from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE storefront_catalog_fields (
            store_id VARCHAR NOT NULL, key VARCHAR NOT NULL, tenant_id VARCHAR NOT NULL,
            PRIMARY KEY (store_id, key),
            FOREIGN KEY (store_id, tenant_id) REFERENCES stores (id, tenant_id) ON DELETE CASCADE
        )
    """)
    op.execute("""
        INSERT INTO storefront_catalog_fields (tenant_id, store_id, key)
        SELECT DISTINCT p.tenant_id, p.store_id, field.kind || ':' || upper(btrim(field.name))
        FROM erp_products p
        CROSS JOIN LATERAL (
            SELECT 'variant' AS kind, jsonb_object_keys(CASE WHEN jsonb_typeof(p.variant_attributes) = 'object' THEN p.variant_attributes ELSE '{}'::jsonb END) AS name
            UNION ALL
            SELECT 'classification', item->>'scheme'
            FROM jsonb_array_elements(CASE WHEN jsonb_typeof(p.classifications) = 'array' THEN p.classifications ELSE '[]'::jsonb END) AS item
        ) AS field
        WHERE p.active IS TRUE AND char_length(upper(btrim(field.name))) BETWEEN 1 AND 85
          AND field.name NOT LIKE '%:%'
          AND (field.kind <> 'classification' OR upper(btrim(field.name)) <> 'CATEGORIA')
        ON CONFLICT DO NOTHING
    """)
    # Keep the lock on the live catalog table out of the ERP backfill.
    op.execute(
        "ALTER TABLE storefront_catalog_variants ADD COLUMN created_at TIMESTAMPTZ"
    )


def downgrade():
    raise RuntimeError(
        "Restore a verified backup to downgrade storefront configuration"
    )
