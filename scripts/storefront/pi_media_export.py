"""Run via stdin in PiServer's varejonline-bi container. Export media only."""

import json
import os
from datetime import datetime, timezone

from catalog_media import photo_index
from db import engine
from product_media import media_key, safe_image_url
from sqlalchemy import text
from storefront import store_id

with engine.connect() as db:
    db.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
    entity = store_id()
    user = db.execute(
        text("SELECT user_id FROM entidade WHERE id=:entity"), {"entity": entity}
    ).scalar_one()
    cached = db.execute(
        text("""
            SELECT reference, color_code, images, checked_at
            FROM storefront_product_media
            WHERE user_id=:user AND jsonb_array_length(images)>0
        """),
        {"user": user},
    ).all()
    live = db.execute(
        text("""
            SELECT p."codigoInterno", p."codigoReferenciaBase", p."codigoBarras"
            FROM produto p
            JOIN storefront_stock s ON s.produto_id=p.id AND s.user_id=p.user_id
            WHERE s.entidade_id=:entity AND s.user_id=:user AND s.quantity>=1
                AND p.ativo IS TRUE AND p."permiteVenda" IS TRUE
                AND p."mercadoriaBase" IS NOT TRUE
                AND (:filter = '' OR strpos(lower(p.categoria_marca), :filter) > 0)
        """),
        {"entity": entity, "user": user, "filter": os.getenv("PI_MEDIA_BRAND_FILTER", "").strip().lower()},
    ).all()

captured_at = datetime.now(timezone.utc).isoformat()
galleries = {
    identity: {"images": images, "checked_at": captured_at}
    for identity, images in photo_index().items()
}
for reference, color, images, checked_at in cached:
    valid = [url for url in images if safe_image_url(url)]
    if valid:
        galleries[(reference.upper(), color.upper())] = {
            "images": valid,
            "checked_at": checked_at.isoformat(),
        }

print(
    json.dumps(
        {
            "galleries": [
                {"reference": reference, "color": color, **data}
                for (reference, color), data in sorted(galleries.items())
            ],
            "live_keys": [
                media_key(sku, reference, barcode) for sku, reference, barcode in live
            ],
        }
    )
)
