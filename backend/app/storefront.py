"""Shared brand administration and the public/store-scoped storefront catalog."""

import re
from decimal import Decimal
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Response
from pydantic import (
    BaseModel,
    Field,
    HttpUrl,
    StringConstraints,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_validator,
)
from sqlalchemy import and_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import load_only

from .catalog_configuration import CatalogRules, catalog_rules
from .auth import Access, authorize, identity
from .db import (
    Record,
    Session,
    Store,
    StorefrontBrand,
    StorefrontBrandChange,
    StorefrontProductAsset,
    Tenant,
    now,
    tenant_session,
)
from .operations import audit, lock_store, wire
from .storefront_analytics_config import attach_catalog_proofs, enabled as analytics_enabled
from .storefront_index import queue_brand_catalog_refresh, queue_catalog_refresh
from .storefront_normalization import CatalogNormalization, category_label, normalization_for, public_facets, public_text, store_normalization
from .storefront_inventory import (
    erp_facet_rows,
    local_catalog_rows,
    public_record_ids,
    store_connections,
)
from .storefront_media import (
    brand_galleries,
    catalog_media_identity,
    excluded_photo,
    matching_media,
    order_photos,
    public_photo,
)
from .storefront_order import policy_date, storefront_order
from .storefront_merchandising import MerchandisingScore
from .storefront_ranking_signals import catalog_ranks
from .storefront_paging import (
    PRICE_SORTS, FacetGroups, StorefrontSort, discount, facet_choices, facet_options,
    page_groups, public_product_facets,
)
from .storefront_presentation import (
    CatalogPresentation,
    catalog_facets,
    configured_keys,
    field_choices,
    fold,
    label_for,
    presentation_for,
)

router = APIRouter(prefix="/api/v1")
BRAND_PATTERN = r"^[a-z0-9]+(?:-[a-z0-9]+)*$"
ASSET_PREFIX_PATTERN = r"^[a-z0-9]+(?:[-/][a-z0-9]+)*$"
DEFAULT_ASSET_PREFIX = "catalogo"
StorefrontSku = Annotated[str, Field(min_length=1, max_length=200)]
storefront_filters = TypeAdapter(dict[str, str | list[str]])
Color = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]
BrandId = Annotated[str, Field(max_length=60, pattern=BRAND_PATTERN)]
Font = Literal["inter", "geist", "serif", "arial"]
StorefrontLine = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=120)
]
BundledImage = re.compile(r"/brand-assets/[a-zA-Z0-9_-]+\.(?:svg|png|webp|jpe?g)")


def https_url(url: HttpUrl | None):
    if url and (url.scheme != "https" or url.username or url.password):
        raise ValueError("Informe uma URL HTTPS pública")
    return url


def luminance(color):
    channels = [int(color[start : start + 2], 16) / 255 for start in (1, 3, 5)]
    linear = [
        value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
        for value in channels
    ]
    return sum(
        value * weight for value, weight in zip(linear, (0.2126, 0.7152, 0.0722))
    )


class StorefrontTheme(BaseModel):
    model_config = {"extra": "forbid"}
    logo_url: str | None = Field(default=None, max_length=2048)
    banner_url: str | None = Field(default=None, max_length=2048)
    background: Color = "#FAFAFA"
    surface: Color = "#FFFFFF"
    foreground: Color = "#222222"
    accent: Color = "#205541"
    body_font: Font = "inter"
    heading_font: Font = "geist"
    body_font_size: int = Field(default=14, ge=12, le=20, strict=True)
    heading_font_size: int = Field(default=36, ge=26, le=56, strict=True)
    announcement: StorefrontLine = ""
    catalog_heading: StorefrontLine = ""
    catalog_emphasis: StorefrontLine = ""
    header_alignment: Literal["left", "center"] = "left"
    catalog_style: Literal["standard", "editorial"] = "standard"
    product_columns: Literal[2, 3, 4] = 3

    @field_validator("logo_url", "banner_url")
    @classmethod
    def validate_image_url(cls, value):
        if value is None or BundledImage.fullmatch(value):
            return value
        return str(https_url(TypeAdapter(HttpUrl).validate_python(value)))

    @model_validator(mode="after")
    def check_contrast(self):
        for surface in (self.background, self.surface):
            for ink in (self.foreground, self.accent):
                a, b = sorted((luminance(surface), luminance(ink)))
                if (b + 0.05) / (a + 0.05) < 4.5:
                    raise ValueError(
                        "Texto e destaque precisam de contraste de 4,5:1 com os fundos"
                    )
        return self


class BrandInput(BaseModel):
    model_config = {"str_strip_whitespace": True, "extra": "forbid"}
    name: str = Field(min_length=1, max_length=100)
    asset_prefix: str = Field(max_length=120, pattern=ASSET_PREFIX_PATTERN)
    theme: StorefrontTheme
    catalog_normalization: CatalogNormalization | None = None
    catalog_behavior: CatalogRules | None = None
    version: int = Field(ge=0)


class BrandAssignment(BaseModel):
    model_config = {"extra": "forbid"}
    brand_id: BrandId | None


class StorefrontCopy(BaseModel):
    model_config = {"extra": "forbid"}
    announcement: StorefrontLine = ""
    catalog_intro: StorefrontLine = ""


class ProductInput(BaseModel):
    description: str | None = Field(default=None, max_length=3000)


def platform_admin(c=Depends(identity)):
    if not c.get("platform_admin"):
        raise HTTPException(403)
    return c


def brand_wire(brand):
    return {
        "id": brand.id,
        "name": brand.name,
        "theme": brand.theme,
        "catalog_normalization": normalization_for(brand).model_dump(),
        "catalog_behavior": brand.catalog_behavior or {},
        "asset_prefix": brand.asset_prefix,
        "version": brand.version,
    }


def brand_choices(db):
    return [
        {"id": b.id, "name": b.name}
        for b in db.scalars(
            select(StorefrontBrand).order_by(StorefrontBrand.name, StorefrontBrand.id)
        )
    ]


@router.get("/admin/storefront")
def storefront_admin(c=Depends(platform_admin)):
    with Session() as db:
        return {
            "brands": [
                brand_wire(b)
                for b in db.scalars(
                    select(StorefrontBrand).order_by(
                        StorefrontBrand.name, StorefrontBrand.id
                    )
                )
            ],
            "stores": [
                {
                    "id": s.id,
                    "name": s.name,
                    "slug": s.slug,
                    "tenant_name": tenant.name,
                    "brand_id": s.storefront_brand_id,
                }
                for s, tenant in db.execute(
                    select(Store, Tenant)
                    .join(Tenant)
                    .order_by(Tenant.name, Store.name, Store.id)
                )
                if "catalog" in tenant.modules
            ],
        }


@router.put("/admin/storefront/brands/{brand_id}")
def save_brand(
    brand_id: Annotated[str, Path(max_length=60, pattern=BRAND_PATTERN)],
    p: BrandInput,
    c=Depends(platform_admin),
):
    values = p.model_dump(mode="json", exclude={"version"}, exclude_unset=True)
    values["theme"] = p.theme.model_dump(mode="json")
    with Session.begin() as db:
        if p.version == 0:
            result = db.execute(
                insert(StorefrontBrand)
                .values(id=brand_id, version=1, **values)
                .on_conflict_do_nothing(index_elements=[StorefrontBrand.id])
                .returning(StorefrontBrand.id)
            ).scalar()
            if result:
                db.add(
                    StorefrontBrandChange(
                        brand_id=brand_id, version=1, subject=c["sub"]
                    )
                )
                return {"version": 1}
        brand = db.get(StorefrontBrand, brand_id, with_for_update=True)
        if not brand:
            raise HTTPException(404, "Marca não encontrada")
        if all(getattr(brand, key) == value for key, value in values.items()):
            return {"version": brand.version}
        if p.version != brand.version:
            raise HTTPException(
                409, "A marca já existe ou foi alterada. Recarregue antes de salvar."
            )
        catalog_changed = any(
            key in values and getattr(brand, key) != values[key]
            for key in ("catalog_normalization", "catalog_behavior")
        )
        for key, value in values.items():
            setattr(brand, key, value)
        if catalog_changed:
            queue_brand_catalog_refresh(db, brand_id)
        brand.version += 1
        db.add(
            StorefrontBrandChange(
                brand_id=brand_id, version=brand.version, subject=c["sub"]
            )
        )
        return {"version": brand.version}


def asset_prefix(db, store):
    brand = (
        db.get(StorefrontBrand, store.storefront_brand_id)
        if store.storefront_brand_id
        else None
    )
    return brand.asset_prefix if brand else DEFAULT_ASSET_PREFIX


def set_brand(a, brand_id):
    with tenant_session(a, write=True) as db:
        store = lock_store(db, a)
        if brand_id and not db.get(StorefrontBrand, brand_id):
            raise HTTPException(404, "Marca não encontrada")
        if store.storefront_brand_id != brand_id:
            store.storefront_brand_id = brand_id
            if store_connections(db, store):
                queue_catalog_refresh(db, store.tenant_id, store.id)
            audit(db, a, "storefront.brand_assigned", {"brand_id": brand_id})
    return {"ok": True}


@router.put("/admin/stores/{store_id}/storefront")
def admin_set_brand(store_id: str, p: BrandAssignment, c=Depends(platform_admin)):
    with Session() as db:
        store = db.get(Store, store_id)
        if not store or "catalog" not in db.get(Tenant, store.tenant_id).modules:
            raise HTTPException(404, "Vitrine não encontrada")
        a = Access(store.tenant_id, store.id, c["sub"], "platform-admin", False)
    return set_brand(a, p.brand_id)


@router.get("/stores/{store_id}/storefront")
def storefront_settings(store_id: str, c=Depends(identity)):
    a = authorize(c, store_id, "catalog:read")
    authorize(c, store_id, "store:read")
    with tenant_session(a) as db:
        store = db.get(Store, store_id)
        copy = StorefrontCopy.model_validate(store.settings.get("storefront_copy", {}))
        return {
            "brand_id": store.storefront_brand_id,
            "brands": brand_choices(db),
            "asset_prefix": asset_prefix(db, store),
            "copy": copy,
        }


@router.put("/stores/{store_id}/storefront")
def store_set_brand(store_id: str, p: BrandAssignment, c=Depends(identity)):
    authorize(c, store_id, "catalog:read")
    return set_brand(authorize(c, store_id, "store:write"), p.brand_id)


@router.put("/stores/{store_id}/storefront/copy")
def save_storefront_copy(store_id: str, p: StorefrontCopy, c=Depends(identity)):
    authorize(c, store_id, "catalog:read")
    a = authorize(c, store_id, "store:write")
    with tenant_session(a, write=True) as db:
        store = lock_store(db, a)
        current = StorefrontCopy.model_validate(
            store.settings.get("storefront_copy", {})
        )
        if current != p:
            values = p.model_dump()
            store.settings = {**store.settings, "storefront_copy": values}
            audit(db, a, "storefront.copy_updated", values)
    return {"ok": True}


@router.get("/stores/{store_id}/storefront/presentation")
def read_presentation(store_id: str, c=Depends(identity)):
    authorize(c, store_id, "catalog:read")
    a = authorize(c, store_id, "store:read")
    with tenant_session(a) as db:
        store = db.get(Store, store_id)
        return {
            "presentation": presentation_for(db, store),
            "fields": field_choices(db, store),
        }


@router.get("/stores/{store_id}/storefront/presentation/options")
def presentation_options(store_id: str, field: Annotated[str, Query(max_length=100)], c=Depends(identity)):
    authorize(c, store_id, "catalog:read")
    a = authorize(c, store_id, "store:read")
    with tenant_session(a) as db:
        store = db.get(Store, store_id)
        if not any(choice["key"] == field for choice in field_choices(db, store)):
            raise HTTPException(422, "Selecione um atributo do catálogo desta loja.")
        behavior = catalog_rules(db, store)
        normalization = store_normalization(db, store)
        presentation = CatalogPresentation(secondary_filters=[field])
        if store_connections(db, store):
            from .integrations.catalog import erp_product_facets

            fields = {field}
            for rule in behavior.derived_facets.get(field, ()):
                fields.update(rule.fields)
            category = "category" in fields or (
                normalization.normalized_source is not None
                and fold(field) == fold(normalization.source_key)
            )
            rows = erp_facet_rows(
                db, store, behavior.stock, fields,
                category=category,
                editorial_category=category and fold(normalization.category_source) == "categoria",
            )
            facets = (
                public_facets(normalization, erp_product_facets(
                    presentation, behavior, normalization, row.name,
                    category_label(normalization, row.classifications or [], row.category) if category else None,
                    row.variant_attributes or {}, row.classifications or [],
                ))
                for row in rows
            )
        else:
            records = db.scalars(select(Record.data).where(
                Record.tenant_id == store.tenant_id,
                Record.store_id == store.id,
                Record.kind == "product",
            ).execution_options(yield_per=500))
            facets = (
                _local_product_facets(
                    data, presentation, normalization, behavior,
                    public_text(normalization, data.get("name")), _local_category(data, normalization),
                )
                for data in records
            )
        options = {}
        for values in facets:
            options.update(facet_choices(values, field))
        return {"options": facet_options({field: options}).get(field, [])}


@router.put("/stores/{store_id}/storefront/presentation")
def update_presentation(store_id: str, p: CatalogPresentation, c=Depends(identity)):
    authorize(c, store_id, "catalog:read")
    a = authorize(c, store_id, "store:write")
    with tenant_session(a, write=True) as db:
        store = lock_store(db, a)
        keys = {field["key"] for field in field_choices(db, store)}
        if not keys.issuperset(configured_keys(p)):
            raise HTTPException(422, "Selecione atributos do catálogo desta loja.")
        next_settings = p.model_dump()
        if store.settings.get("catalog_presentation") != next_settings:
            store.settings = {**store.settings, "catalog_presentation": next_settings}
            if store_connections(db, store):
                queue_catalog_refresh(db, store.tenant_id, store.id)
            audit(db, a, "storefront.presentation_updated", next_settings)
    return {"ok": True}


class CatalogOverrideInput(BaseModel):
    model_config = {"extra": "forbid"}
    rules: CatalogRules
    version: int = Field(ge=0)


@router.get("/stores/{store_id}/catalog-configuration")
def read_catalog_configuration(store_id: str, c=Depends(identity)):
    a = authorize(c, store_id, "store:read")
    with tenant_session(a) as db:
        store = db.get(Store, store_id)
        return {
            "overrides": store.settings.get("catalog_behavior", {}),
            "effective": catalog_rules(db, store),
            "version": store.settings.get("catalog_behavior_version", 0),
        }


@router.put("/stores/{store_id}/catalog-configuration")
def update_catalog_configuration(store_id: str, p: CatalogOverrideInput, c=Depends(identity)):
    a = authorize(c, store_id, "store:write")
    with tenant_session(a, write=True) as db:
        store = lock_store(db, a)
        overrides = p.rules.model_dump(mode="json", exclude_unset=True)
        version = store.settings.get("catalog_behavior_version", 0)
        if store.settings.get("catalog_behavior", {}) == overrides:
            return {"version": version}
        if p.version != version:
            raise HTTPException(409, "A configuração foi alterada. Recarregue antes de salvar.")
        store.settings = {**store.settings, "catalog_behavior": overrides, "catalog_behavior_version": version + 1}
        if store_connections(db, store):
            queue_catalog_refresh(db, store.tenant_id, store.id)
        audit(db, a, "store.catalog_configuration_updated", {"sections": sorted(overrides), "version": version + 1})
        return {"version": version + 1}


def product_query(tenant_id, store_id):
    return (
        select(Record, StorefrontProductAsset)
        .outerjoin(
            StorefrontProductAsset,
            and_(
                StorefrontProductAsset.product_id == Record.id,
                StorefrontProductAsset.tenant_id == Record.tenant_id,
                StorefrontProductAsset.store_id == Record.store_id,
            ),
        )
        .where(
            Record.tenant_id == tenant_id,
            Record.store_id == store_id,
            Record.kind == "product",
        )
    )


def public_asset_base(store, prefix):
    return f"/api/v1/public/stores/{quote(store.slug, safe='')}/assets/{prefix}"


def product_image(store, prefix, product, asset, *, public):
    if asset:
        if not asset.digest:
            return asset.source_url
        if public:
            return f"{public_asset_base(store, prefix)}/{quote(product.id, safe='')}/{asset.digest}.webp"
        return None
    return product.data.get("image")


@router.get("/stores/{store_id}/products")
def products(store_id: str, c=Depends(identity)):
    a = authorize(c, store_id, "catalog:read")
    with tenant_session(a) as db:
        store = db.get(Store, store_id)
        prefix = asset_prefix(db, store)
        available = public_record_ids(db, store, now())
        return [
            {
                **wire(r),
                "available": r.id in available,
                "image": product_image(
                    store, prefix, r, asset, public=r.id in available
                ),
                "image_uploaded": bool(asset and asset.digest),
            }
            for r, asset in db.execute(product_query(a.tenant_id, store_id))
        ]


@router.put("/stores/{store_id}/products/{product_id}")
def edit_product(store_id: str, product_id: str, p: ProductInput, c=Depends(identity)):
    a = authorize(c, store_id, "catalog:write")
    with tenant_session(a, write=True) as db:
        lock_store(db, a)
        r = db.scalar(
            select(Record)
            .where(
                Record.id == product_id,
                Record.tenant_id == a.tenant_id,
                Record.store_id == store_id,
                Record.kind == "product",
            )
            .with_for_update()
        )
        if not r:
            raise HTTPException(404)
        if p.description is not None and r.data.get("description") != p.description:
            r.data = {**r.data, "description": p.description}
            audit(
                db,
                a,
                "catalog.product_updated",
                {"product_id": product_id, "description": p.description},
            )
    return {"ok": True}


def public_store_scope(db, slug):
    store = db.scalar(select(Store).where(Store.slug == slug))
    if not store or "catalog" not in db.get(Tenant, store.tenant_id).modules:
        raise HTTPException(404, headers={"Cache-Control": "no-store"})
    db.execute(
        text("SELECT set_config('app.tenant_id', :tenant, true), set_config('app.store_id', :store, true)"),
        {"tenant": store.tenant_id, "store": store.id},
    )
    return store


def _local_category(data, normalization):
    return category_label(normalization, data.get("classifications", []), data.get("category"))


def _local_product_facets(data, presentation, normalization, behavior, name, category):
    return public_facets(normalization, catalog_facets(
        presentation, name or "", category, data.get("variant_attributes", {}),
        data.get("classifications", []),
        normalized_source=normalization.normalized_source, derived=behavior.derived_facets,
    ))


def _local_storefront_products(
    db,
    store,
    prefix,
    presentation,
    show_prices,
    *,
    q="",
    ids=None,
    discounts=None,
    clock=None,
):
    from .integrations.catalog import parent_discounts

    clock = clock or now()
    if show_prices and discounts is None:
        discounts = parent_discounts(db, store)
    behavior = catalog_rules(db, store)
    query = local_catalog_rows(store, behavior.stock).options(
        load_only(StorefrontProductAsset.digest, StorefrontProductAsset.source_url)
    )
    if ids is not None:
        query = query.where(Record.id.in_(ids))
    rows = [
        (record, asset, stock)
        for record, asset, stock in db.execute(query.order_by(Record.id))
    ]
    brand_id = store.storefront_brand_id
    identities = (
        {
            row.id: catalog_media_identity(
                behavior.media,
                row.data.get("reference"),
                row.data.get("variant_attributes") or {},
                sku=row.data.get("sku"),
                barcode=row.data.get("barcode"),
            )
            for row, _, _ in rows
        }
        if brand_id
        else {}
    )
    galleries = brand_galleries(db, brand_id, {ref for ref, _ in identities.values()})
    normalization = store_normalization(db, store)
    term = fold(public_text(normalization, q))
    products = []
    for record, asset, stock in rows:
        data = record.data
        name = public_text(normalization, data.get("name"))
        if term and term not in fold(name or ""):
            continue
        image = product_image(store, prefix, record, asset, public=True)
        images, videos, roles = [], [], {}
        if galleries:
            reference, attrs = identities[record.id]
            images, videos, roles = matching_media(galleries.get(reference, ()), attrs)
        images = [url for url in images if public_photo(url) and not excluded_photo(url, behavior.media)]
        image = image if public_photo(image) and not excluded_photo(image, behavior.media) else None
        if image and (asset or not images):
            images = [image, *images]
        images, priority = order_photos(images, roles, behavior.media)
        category = _local_category(data, normalization)
        price, earlier = (
            _local_prices(record.data, discounts, clock)
            if show_prices
            else (None, None)
        )
        products.append(
            {
                "id": record.id,
                "name": name,
                "category": public_text(normalization, category),
                "description": public_text(normalization, data.get("description")),
                "variants": [public_text(normalization, value) for value in data["variants"]] if data.get("variants") else data.get("variants"),
                "image": images[0] if images else image,
                **({"images": images, "photo_priority": priority} if images else {}),
                **({"videos": videos} if videos else {}),
                "price": price,
                **({"original_price": earlier} if earlier is not None else {}),
                "stock": float(stock),
                "reference": record.data.get("reference"),
                "facets": _local_product_facets(data, presentation, normalization, behavior, name, category),
            }
        )
    return products


def _local_prices(data, discounts, clock):
    from .integrations.catalog import apply_parent_discount

    raw = data.get("price")
    policy = (discounts or {}).get(data.get("reference"))
    if policy and type(raw) in (Decimal, int, float):
        price, expiry = apply_parent_discount(Decimal(str(raw)), policy, clock)
        if expiry and price is not None and price < raw:
            return float(price), raw
    return raw, None


def _local_storefront_page(
    db,
    store,
    prefix,
    presentation,
    show_prices,
    *,
    q,
    filters,
    sort,
    page,
    limit,
    score=None,
    clock=None,
    liked=None,
):
    from .integrations.catalog import parent_discounts

    clock = clock or now()
    ranking = isinstance(score, MerchandisingScore)
    discounts = parent_discounts(db, store) if show_prices or ranking else {}
    local_rows = local_catalog_rows(store, catalog_rules(db, store).stock)
    query = local_rows.with_only_columns(
        Record.id, Record.data, local_rows.selected_columns.stock,
    )
    projected = {
        item["id"]: item for item in _local_storefront_products(
            db, store, prefix, presentation, show_prices, discounts=discounts, clock=clock
        )
    }

    def variants():
        for row in db.execute(
            query.order_by(query.selected_columns.stock.desc().nulls_last(), Record.id)
        ):
            data = row.data
            price, earlier = (
                _local_prices(data, discounts, clock)
                if show_prices or ranking
                else (None, None)
            )
            product = projected[row.id]
            name, category = product["name"], product["category"]
            variant = {
                "id": row.id,
                "name": name,
                "reference": data.get("reference"),
                "group_id": None,
                "created_at": policy_date(data.get("created_at")),
                "rank_stock": row.stock or Decimal(0),
                "facets": product["facets"],
                "has_photo": bool(product.get("image")),
                "price": float(price) if type(price) in (int, float, Decimal) else None,
                "original_price": float(earlier) if earlier is not None else None,
            }
            if ranking:
                variant.update(
                    ranking_key=("", data.get("reference") or row.id, ""),
                    variant_name=name or "",
                    category=category,
                    stock=float(row.stock or 0),
                    discountPercent=discount(variant),
                    price=variant["price"]
                    if variant["price"] is not None and variant["price"] >= 0
                    else None,
                )
            yield variant

    candidates = list(variants()) if ranking else variants()
    ranks = catalog_ranks(candidates, score, clock, store) if ranking else None
    ids, next_page, options = page_groups(
        candidates,
        presentation=presentation,
        q=q,
        filters=filters,
        sort=sort,
        page=page,
        limit=limit,
        score=score,
        clock=clock,
        ranks=ranks,
        liked=liked,
    )
    return [projected[id_] for id_ in ids], next_page, options


@router.get("/public/stores/{slug}")
def public_store(
    slug: str,
    response: Response,
    q: Annotated[str, Query(max_length=150)] = "",
    page: Annotated[int | None, Query(ge=1)] = None,
    limit: Annotated[int, Query(ge=1, le=48)] = 24,
    facets: Annotated[str, Query(max_length=2500)] = "{}",
    sort: StorefrontSort = "default",
    liked: bool = False,
    x_storefront_customer: Annotated[str, Header()] = "",
    detail: Annotated[StorefrontSku | None, Query()] = None,
    sku: Annotated[
        list[StorefrontSku] | None, Query(min_length=1, max_length=50)
    ] = None,
):
    response.headers["Cache-Control"] = "no-store"
    with Session() as db:
        if page is not None:
            db.execute(
                text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            )
        s = public_store_scope(db, slug)
        activity_enabled = analytics_enabled(s)
        brand = (
            db.get(StorefrontBrand, s.storefront_brand_id)
            if s.storefront_brand_id
            else None
        )
        prefix = brand.asset_prefix if brand else DEFAULT_ASSET_PREFIX
        settings = s.settings.get("storefront", {})
        presentation = presentation_for(db, s)
        connections = store_connections(db, s)
        show_prices = settings.get("show_prices", True)
        paging = {}
        if sku is not None or detail is not None:
            if connections:
                from .integrations.catalog import read_catalog, storefront_detail_ids

                products = read_catalog(
                    db,
                    s,
                    connections,
                    storefront=True,
                    presentation=presentation,
                    record_ids=storefront_detail_ids(db, s, connections, presentation, detail) if detail else sku,
                )["products"]
            else:
                products = _local_storefront_products(
                    db, s, prefix, presentation, show_prices, ids=[detail] if detail else sku
                )
            public_product_facets(products, presentation, FacetGroups(presentation))
            if activity_enabled:
                attach_catalog_proofs(s, products, quick_add=presentation.quick_add)
            return {"products": products}
        if page is not None:
            try:
                filters = storefront_filters.validate_json(facets, strict=True)
            except ValidationError:
                raise HTTPException(422, "Filtros do catálogo inválidos.") from None
            fields = {presentation.primary_filter, *presentation.secondary_filters}
            filters = {key: value if isinstance(value, list) else [value] for key, value in filters.items()}
            if any(not values or len(values) > 24 or any(not value or len(value) > 126 for value in values)
                   for values in filters.values()):
                raise HTTPException(422, "Filtros do catálogo inválidos.")
            if not filters.keys() <= fields:
                raise HTTPException(422, "Filtro do catálogo indisponível.")
            clock = now()
            score = None
            if sort == "default":
                sort, score = storefront_order(db, s, clock)
            if not show_prices and sort in PRICE_SORTS:
                sort = "default"
            from .storefront_customers import customer_likes

            browse = dict(
                liked=customer_likes(db, s, x_storefront_customer) if liked else None,
                q=public_text(normalization_for(brand), q),
                filters=filters,
                sort=sort,
                page=page,
                limit=limit,
                score=score,
                clock=clock,
            )
            if connections:
                from .integrations.catalog import storefront_catalog_page

                products, next_page, options = storefront_catalog_page(
                    db, s, connections, presentation, **browse
                )
            else:
                products, next_page, options = _local_storefront_page(
                    db, s, prefix, presentation, show_prices, **browse
                )
            paging = {"next_page": next_page, "facet_options": options}
        elif connections:
            from .integrations.catalog import read_catalog

            products = read_catalog(
                db, s, connections, storefront=True, q=q, presentation=presentation
            )["products"]
        else:
            products = _local_storefront_products(
                db, s, prefix, presentation, show_prices, q=q
            )
        if page is None:
            products.sort(key=lambda item: not item.get("image"))
        public_product_facets(products, presentation, FacetGroups(presentation))
        if activity_enabled and page is not None:
            attach_catalog_proofs(s, products, paging.get("facet_options"), quick_add=presentation.quick_add)
            paging["analytics"] = True
        labels = catalog_rules(db, s).field_labels
        return {
            "name": settings.get("display_name") or s.name,
            "slug": s.slug,
            "brand": {"name": brand.name, "theme": brand.theme} if brand else None,
            "copy": StorefrontCopy.model_validate(
                s.settings.get("storefront_copy", {})
            ),
            "details": {
                k: s.settings.get(k) or ""
                for k in ("address", "hours", "whatsapp", "instagram")
            },
            "products": products,
            **paging,
            "presentation": presentation,
            "field_labels": {
                key: label_for(key, labels) for key in configured_keys(presentation, grouping_sources=False)
            },
            "show_prices": show_prices,
            "greeting": settings.get("greeting")
            or "Olá! Gostaria de consultar estes itens:",
        }
