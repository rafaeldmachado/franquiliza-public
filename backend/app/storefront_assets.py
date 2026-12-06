"""Store-scoped asset credentials, local-agent imports and public image delivery."""

from datetime import timedelta
from hashlib import sha256
from hmac import compare_digest
from io import BytesIO
from secrets import token_urlsafe
from threading import BoundedSemaphore
from typing import Annotated

from anyio import Semaphore
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import BaseModel, HttpUrl, TypeAdapter, ValidationError, field_validator
from sqlalchemy import and_, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import load_only, undefer
from starlette.concurrency import run_in_threadpool

from .auth import Access, authorize, identity
from .brand_media_key import brand_media_actor
from .db import (
    Record,
    Session,
    Store,
    StorefrontAssetKey,
    StorefrontBrand,
    StorefrontBrandImage,
    StorefrontGalleryImage,
    StorefrontProductAsset,
    now,
    tenant_session,
)
from .operations import audit, lock_store
from .integrations.datasets import VisibleProduct as Product, VisibleProductSource as SourceRecord
from .integrations.catalog import safe_image
from .storefront import (
    asset_prefix,
    https_url,
    product_image,
    product_query,
    public_asset_base,
    public_store_scope,
)

from .storefront_inventory import erp_record_key, erp_record_match, public_record_ids
from .catalog_configuration import catalog_rules
from .storefront_download import MAX_UPLOAD_BYTES, download_image
from .storefront_media import BRAND_IMAGE_BASE, configured_image, store_gallery_base
from .storefront_index import queue_catalog_refresh

router = APIRouter(prefix="/api/v1")
KEY_PREFIX = "fq_asset_"
MAX_IMAGE_PIXELS = 12_000_000
upload_slots = Semaphore(2)


class ImageLink(BaseModel):
    model_config = {"extra": "forbid"}
    url: HttpUrl

    @field_validator("url")
    @classmethod
    def validate_url(cls, value):
        return https_url(value)


def digest(data):
    return sha256(data).hexdigest()


def asset_actor(store_id: str, authorization: str = Header(default="")):
    token = authorization.removeprefix("Bearer ")
    if token == authorization or not token.startswith(KEY_PREFIX):
        return authorize(identity(authorization), store_id, "catalog:write")
    with Session() as db:
        store = db.get(Store, store_id)
        if store is None:
            raise HTTPException(401, "Credencial de imagens inválida ou expirada")
        a = Access(store.tenant_id, store.id, "", "", False)
    with tenant_session(a) as db:
        key = db.get(StorefrontAssetKey, store_id)
        if (
            not key
            or key.expires_at <= now()
            or not compare_digest(key.digest, digest(token.encode()))
        ):
            raise HTTPException(401, "Credencial de imagens inválida ou expirada")
    return authorize({"sub": key.subject}, store_id, "catalog:write")


@router.get("/stores/{store_id}/storefront/key")
def asset_key_status(store_id: str, response: Response, c=Depends(identity)):
    a = authorize(c, store_id, "catalog:write")
    response.headers["Cache-Control"] = "no-store"
    with tenant_session(a) as db:
        key = db.get(StorefrontAssetKey, store_id)
        return {
            "expires_at": key.expires_at if key and key.expires_at > now() else None
        }


@router.post("/stores/{store_id}/storefront/key")
def issue_asset_key(store_id: str, response: Response, c=Depends(identity)):
    a = authorize(c, store_id, "catalog:write")
    token = KEY_PREFIX + token_urlsafe(32)
    expires_at = now() + timedelta(hours=24)
    with tenant_session(a, write=True) as db:
        lock_store(db, a)
        db.merge(
            StorefrontAssetKey(
                store_id=store_id,
                tenant_id=a.tenant_id,
                subject=a.subject,
                digest=digest(token.encode()),
                expires_at=expires_at,
            )
        )
        audit(
            db, a, "storefront.asset_key_issued", {"expires_at": expires_at.isoformat()}
        )
    response.headers["Cache-Control"] = "no-store"
    return {"token": token, "expires_at": expires_at}


@router.delete("/stores/{store_id}/storefront/key")
def revoke_asset_key(store_id: str, c=Depends(identity)):
    a = authorize(c, store_id, "catalog:write")
    with tenant_session(a, write=True) as db:
        lock_store(db, a)
        key = db.get(StorefrontAssetKey, store_id)
        if key:
            db.delete(key)
            audit(db, a, "storefront.asset_key_revoked", {})
    return {"ok": True}


def _asset_target_page(tenant_id, store_id, q, after, limit):
    candidates = select(Record.id).where(
        Record.tenant_id == tenant_id,
        Record.store_id == store_id,
        Record.kind == "product",
    )
    if after:
        candidates = candidates.where(Record.id > after)
    if q:
        product_ids = select(Product.id).where(
            Product.tenant_id == tenant_id,
            Product.store_id == store_id,
            or_(
                Product.sku == q,
                Product.attributes["sku_code"].as_string() == q,
                Product.reference == q,
            ),
        )
        source_keys = select(erp_record_key()).where(
            SourceRecord.tenant_id == tenant_id,
            SourceRecord.store_id == store_id,
            SourceRecord.resource.in_(("products", "services")),
            or_(SourceRecord.external_id == q, SourceRecord.id.in_(product_ids)),
        )
        candidates = candidates.where(
            or_(
                func.lower(Record.data["name"].as_string()).contains(
                    q.lower(), autoescape=True
                ),
                Record.source_id == q,
                Record.source_id.in_(source_keys),
            )
        )
    # Find the page before loading ERP details for each editable product.
    return (
        candidates.order_by(Record.id)
        .limit(limit + 1)
        .cte("asset_target_page")
        .prefix_with("MATERIALIZED")
    )


@router.get("/stores/{store_id}/storefront/assets")
def asset_targets(
    store_id: str,
    response: Response,
    q: Annotated[str, Query(max_length=150)] = "",
    after: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    a: Access = Depends(asset_actor),
):
    response.headers["Cache-Control"] = "no-store"
    with tenant_session(a) as db:
        store = db.get(Store, store_id)
        prefix = asset_prefix(db, store)
        sku_code = Product.attributes["sku_code"].as_string()
        page = _asset_target_page(a.tenant_id, store_id, q, after, limit)
        query = (
            product_query(a.tenant_id, store_id)
            .join(page, page.c.id == Record.id)
            .outerjoin(SourceRecord, erp_record_match())
            .outerjoin(
                Product,
                and_(
                    Product.id == SourceRecord.id,
                    Product.tenant_id == Record.tenant_id,
                    Product.store_id == Record.store_id,
                ),
            )
            .add_columns(
                func.coalesce(sku_code, Product.sku).label("sku"),
                Product.reference,
                SourceRecord.external_id,
                Product.variant_attributes,
            )
            .order_by(Record.id)
        )
        products = db.execute(query).all()
        available = public_record_ids(
            db, store, now(), [row[0].id for row in products[:limit]]
        )
        return {
            "asset_prefix": prefix,
            "public_asset_base": public_asset_base(store, prefix),
            "products": [
                {
                    "id": product.id,
                    "source_id": product.source_id,
                    "external_id": external_id,
                    "sku": sku,
                    "reference": reference,
                    "name": product.data.get("name"),
                    "category": product.data.get("category"),
                    "variants": product.data.get("variants") or [],
                    "variant_attributes": attributes or {},
                    "active": product.data.get("active", True) is not False,
                    "available": product.id in available,
                    "image": product_image(
                        store, prefix, product, asset, public=product.id in available
                    ),
                    "image_uploaded": bool(asset and asset.digest),
                    "source_url": asset.source_url if asset else None,
                }
                for product, asset, sku, reference, external_id, attributes in products[
                    :limit
                ]
            ],
            "next_after": products[limit - 1][0].id if len(products) > limit else None,
        }


def normalize_image(data):
    try:
        with Image.open(BytesIO(data), formats=("JPEG", "PNG", "WEBP")) as image:
            if image.width * image.height > MAX_IMAGE_PIXELS or getattr(
                image, "is_animated", False
            ):
                raise HTTPException(422, "Use uma imagem estática de até 12 megapixels")
            image = ImageOps.exif_transpose(image)
            image.thumbnail((1600, 1600))
            pixels = image.convert("RGBA" if image.has_transparency_data else "RGB")
            pixels.info.clear()
            with BytesIO() as output:
                pixels.save(output, format="WEBP", quality=84)
                return output.getvalue()
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError):
        raise HTTPException(422, "Use uma imagem JPEG, PNG ou WebP válida")


# Synchronous policy writers share the same bound regardless of batch size.
remote_download_slots = BoundedSemaphore(2)


def materialize_image(url):
    with remote_download_slots:
        return normalize_image(download_image(url))


def save_gallery_image(db, store, content):
    fingerprint = digest(content)
    db.execute(insert(StorefrontGalleryImage).values(
        tenant_id=store.tenant_id, store_id=store.id, digest=fingerprint, content=content,
    ).on_conflict_do_nothing())
    return f"{store_gallery_base(store.slug)}/{fingerprint}.webp"


def change_image(a, product_id, *, source_url=None, content=None, remove=False):
    fingerprint = digest(content) if content else None
    with tenant_session(a, write=True) as db:
        store = lock_store(db, a)
        result = db.execute(
            product_query(a.tenant_id, a.store_id).where(Record.id == product_id)
        ).one_or_none()
        if result is None:
            raise HTTPException(404, "Produto não encontrado")
        product, asset = result
        if remove:
            if asset:
                db.delete(asset)
                queue_catalog_refresh(db, a.tenant_id, a.store_id)
                audit(db, a, "storefront.image_removed", {"product_id": product_id})
            return {"image": product.data.get("image"), "image_uploaded": False}

        if not asset:
            asset = StorefrontProductAsset(
                product_id=product_id, store_id=a.store_id, tenant_id=a.tenant_id
            )
            db.add(asset)
        if (asset.digest, asset.source_url) != (fingerprint, source_url):
            asset.digest = fingerprint
            asset.source_url = source_url
            asset.content = content
            queue_catalog_refresh(db, a.tenant_id, a.store_id)
            audit(
                db,
                a,
                "storefront.image_updated",
                {
                    "product_id": product_id,
                    "uploaded": bool(fingerprint),
                },
            )
        return {
            "image": product_image(
                store,
                asset_prefix(db, store),
                product,
                asset,
                public=bool(public_record_ids(db, store, now(), [product.id])),
            ),
            "image_uploaded": bool(fingerprint),
        }


@router.put("/stores/{store_id}/products/{product_id}/image")
async def upload_image(
    product_id: str,
    request: Request,
    source_url: Annotated[
        str | None, Header(alias="X-Source-URL", max_length=2048)
    ] = None,
    a: Access = Depends(asset_actor),
):
    try:
        source = (
            str(https_url(TypeAdapter(HttpUrl).validate_python(source_url)))
            if source_url
            else None
        )
    except (ValidationError, ValueError):
        raise HTTPException(422, "Informe uma URL HTTPS pública para a origem")
    async with upload_slots:
        content = await read_image(request)
        return await run_in_threadpool(
            change_image, a, product_id, source_url=source, content=content
        )


async def read_image(request):
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "A imagem deve ter até 5 MB")
        data.extend(chunk)
    return await run_in_threadpool(normalize_image, data)


def save_brand_image(brand_id, content, subject):
    fingerprint = digest(content)
    with Session.begin() as db:
        if not db.get(StorefrontBrand, brand_id):
            raise HTTPException(404, "Marca não encontrada")
        db.execute(
            insert(StorefrontBrandImage)
            .values(
                brand_id=brand_id, digest=fingerprint, content=content, subject=subject
            )
            .on_conflict_do_nothing()
        )
    return {"image": f"{BRAND_IMAGE_BASE}/{brand_id}/images/{fingerprint}.webp"}


@router.put("/admin/storefront/brands/{brand_id}/assets/image")
async def upload_brand_image(
    brand_id: str, request: Request, c=Depends(brand_media_actor)
):
    async with upload_slots:
        content = await read_image(request)
        return await run_in_threadpool(save_brand_image, brand_id, content, c["sub"])


@router.get("/public/brands/{brand_id}/images/{fingerprint}.webp")
def public_brand_image(brand_id: str, fingerprint: str):
    with Session() as db:
        image = db.get(
            StorefrontBrandImage,
            (brand_id, fingerprint),
            options=(undefer(StorefrontBrandImage.content),),
        )
        if image:
            return Response(
                image.content,
                media_type="image/webp",
                headers={
                    "Cache-Control": "public, max-age=31536000, immutable",
                    "X-Content-Type-Options": "nosniff",
                },
            )
    raise HTTPException(404, headers={"Cache-Control": "no-store"})


def linked_image(a, product_id, url):
    with tenant_session(a) as db:
        store = db.get(Store, a.store_id)
        row = db.execute(product_query(a.tenant_id, a.store_id).where(
            Record.id == product_id
        ).options(load_only(StorefrontProductAsset.digest, StorefrontProductAsset.source_url))).one_or_none()
        if row is None:
            raise HTTPException(404, "Produto não encontrado")
        product, asset = row
        if asset and asset.digest and asset.source_url == url:
            return {
                "image": product_image(
                    store, asset_prefix(db, store), product, asset,
                    public=bool(public_record_ids(db, store, now(), [product.id])),
                ),
                "image_uploaded": True,
            }
        if not (safe_image(url) or configured_image(url, catalog_rules(db, store).media)):
            raise HTTPException(422, "Domínio de imagem não autorizado. Envie o arquivo de imagem.")
    return change_image(a, product_id, source_url=url, content=materialize_image(url))


@router.put("/stores/{store_id}/products/{product_id}/image/link")
async def link_image(product_id: str, p: ImageLink, a: Access = Depends(asset_actor)):
    async with upload_slots:
        return await run_in_threadpool(linked_image, a, product_id, str(p.url))


@router.delete("/stores/{store_id}/products/{product_id}/image")
def remove_image(product_id: str, a: Access = Depends(asset_actor)):
    return change_image(a, product_id, remove=True)


def webp_response(content):
    return Response(
        content,
        media_type="image/webp",
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/stores/{store_id}/products/{product_id}/image")
def private_image(store_id: str, product_id: str, c=Depends(identity)):
    a = authorize(c, store_id, "catalog:read")
    with tenant_session(a) as db:
        result = db.execute(
            product_query(a.tenant_id, store_id)
            .options(undefer(StorefrontProductAsset.content))
            .where(Record.id == product_id)
        ).one_or_none()
        if result:
            _, asset = result
            if asset and asset.digest and (content := asset.content):
                return webp_response(content)
    raise HTTPException(404)


@router.get("/public/stores/{slug}/gallery/{fingerprint}.webp")
def public_gallery_image(slug: str, fingerprint: str):
    with Session() as db:
        store = public_store_scope(db, slug)
        photo = db.get(StorefrontGalleryImage, (store.id, fingerprint),
                       options=(undefer(StorefrontGalleryImage.content),))
        if photo:
            return Response(
                photo.content, media_type="image/webp",
                headers={"Cache-Control": "public, max-age=31536000, immutable", "X-Content-Type-Options": "nosniff"},
            )
    raise HTTPException(404, headers={"Cache-Control": "no-store"})


@router.get("/public/stores/{slug}/assets/{path:path}")
def public_image(slug: str, path: str):
    with Session() as db:
        store = public_store_scope(db, slug)
        prefix = asset_prefix(db, store)
        folder, _, filename = path.rpartition("/")
        actual_prefix, _, product_id = folder.rpartition("/")
        if actual_prefix != prefix or not filename.endswith(".webp"):
            raise HTTPException(404, headers={"Cache-Control": "no-store"})
        if not public_record_ids(db, store, now(), [product_id]):
            raise HTTPException(404, headers={"Cache-Control": "no-store"})
        result = db.execute(
            product_query(store.tenant_id, store.id)
            .options(undefer(StorefrontProductAsset.content))
            .where(
                Record.id == product_id, StorefrontProductAsset.digest == filename[:-5]
            )
        ).one_or_none()
        if result:
            _, asset = result
            if content := asset.content:
                return webp_response(content)
    raise HTTPException(404, headers={"Cache-Control": "no-store"})
