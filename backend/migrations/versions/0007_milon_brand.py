"""Install the Milon preset from the pi-server storefront."""

import json

from alembic import op
from sqlalchemy import text

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade():
    theme = {
        "logo_url": "/brand-assets/milon-logo.svg",
        "banner_url": None,
        "background": "#FFFDFA",
        "surface": "#FAF7F2",
        "foreground": "#433C3C",
        "accent": "#653F00",
        "body_font": "arial",
        "heading_font": "serif",
        "header_alignment": "left",
        "product_columns": 4,
    }
    db = op.get_bind()
    created = db.execute(
        text("""
            INSERT INTO storefront_brands (id, name, theme, asset_prefix, version)
            VALUES ('milon', 'Milon', CAST(:theme AS JSON), 'milon/catalogo', 1)
            ON CONFLICT (id) DO NOTHING RETURNING id
        """),
        {"theme": json.dumps(theme)},
    ).scalar()
    if created:
        op.execute("""
            INSERT INTO storefront_brand_changes (brand_id, version, subject, created_at)
            VALUES ('milon', 1, 'migration:0007', now())
        """)
    assigned = db.execute(
        text("""
        UPDATE stores SET storefront_brand_id = 'milon'
        WHERE slug = 'loja-demo' AND storefront_brand_id IS NULL
        RETURNING id, tenant_id
    """)
    ).first()
    if assigned:
        store_id, tenant_id = assigned
        db.execute(
            text("""
                INSERT INTO events (id, tenant_id, store_id, subject, kind, data, idempotency_key, created_at)
                VALUES ('migration:0007:' || :store_id, :tenant_id, :store_id,
                    'migration:0007', 'storefront.brand_assigned',
                    '{"actor":"migration:0007","brand_id":"milon"}',
                    'migration:0007:' || :store_id, now())
            """),
            {"store_id": store_id, "tenant_id": tenant_id},
        )


def downgrade():
    raise RuntimeError(
        "Restore a verified backup; destructive downgrade is not automatic"
    )
