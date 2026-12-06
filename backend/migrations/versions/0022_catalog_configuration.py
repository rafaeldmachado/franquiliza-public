"""Persist brand defaults and migrate previously implicit catalog behavior."""

import json
from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade():
    db = op.get_bind()
    op.execute("ALTER TABLE storefront_brands ADD COLUMN catalog_behavior json")
    profiles = json.loads(
        (
            Path(__file__).parents[1] / "profiles" / "0022_catalog_profiles.json"
        ).read_text()
    )
    for brand_id, profile in profiles.items():
        normalization = profile["normalization"]
        behavior = profile["behavior"]
        db.execute(
            text("""
                UPDATE storefront_brands
                SET catalog_normalization = CAST(
                    CASE WHEN NULLIF(catalog_normalization::jsonb, 'null') IS NULL
                        THEN CAST(:normalization AS jsonb)
                        ELSE (CAST(:normalization AS jsonb) - 'category_source' - 'category_rules' - 'category_fallback')
                             || catalog_normalization::jsonb
                    END
                    AS json),
                    catalog_behavior = CAST(:behavior AS json)
                WHERE id = :brand
            """),
            {
                "brand": brand_id,
                "behavior": json.dumps(behavior),
                "normalization": json.dumps(normalization),
            },
        )
        presentation = behavior["presentation"]
        db.execute(
            text("""
                UPDATE stores
                SET settings = jsonb_set(
                    settings::jsonb, '{catalog_presentation}',
                    CAST(:preferences AS jsonb) || (settings::jsonb -> 'catalog_presentation')
                )::json
                WHERE storefront_brand_id = :brand
                  AND (settings::jsonb -> 'catalog_presentation' -> 'secondary_filters') ? :field
            """),
            {
                "brand": brand_id,
                "field": presentation["remembered_filter"],
                "preferences": json.dumps(
                    {
                        key: presentation[key]
                        for key in (
                            "multi_select",
                            "multi_select_labels",
                            "remembered_filter",
                            "retention_months",
                            "legacy_storage_namespace",
                        )
                    }
                ),
            },
        )
        seasonal = behavior["seasonal"]
        db.execute(
            text("""
                UPDATE stores s
                SET settings = jsonb_set(
                    s.settings::jsonb, '{catalog_behavior}',
                    COALESCE(s.settings::jsonb -> 'catalog_behavior', '{}'::jsonb)
                    || jsonb_build_object('seasonal', CAST(:seasonal AS jsonb))
                )::json
                WHERE s.storefront_brand_id IS DISTINCT FROM :brand
                  AND NOT COALESCE(s.settings::jsonb -> 'catalog_behavior', '{}'::jsonb) ? 'seasonal'
                  AND EXISTS (
                      SELECT 1 FROM records r
                      WHERE r.tenant_id = s.tenant_id AND r.store_id = s.id
                        AND r.kind = 'seasonal_purchase_draft'
                        AND r.data -> 'plan' ->> 'classification_source' = :source
                  )
            """),
            {
                "brand": brand_id,
                "seasonal": json.dumps(seasonal),
                "source": seasonal["classification_source"],
            },
        )
    op.execute("""
        UPDATE storefront_catalog_state
        SET published_revision = NULL, requested_at = now()
    """)


def downgrade():
    raise RuntimeError(
        "Restore a verified backup before downgrading catalog configuration"
    )
