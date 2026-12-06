"""Provider-neutral catalog projection and explicit public pricing eligibility."""

from math import floor
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
from functools import lru_cache
import hashlib
import json
from urllib.parse import urlsplit
import ipaddress
import os
from datetime import datetime

from fastapi import APIRouter, HTTPException, Response
from sqlalchemy import or_, select, tuple_
from sqlalchemy.orm import load_only
from .industry_profiles import export_projection
from .datasets import VisibleProduct as Product, VisibleProductSource as ProductSource
from ..db import Record, Session, StorefrontProductAsset, now
from ..catalog_configuration import catalog_rules, project
from ..storefront import (
    asset_prefix,
    product_image,
    public_store_scope,
)
from ..storefront_media import (
    brand_galleries,
    catalog_media_identity,
    configured_image,
    excluded_photo,
    matching_media,
    order_photos,
    photo_priority,
    public_photo,
    store_gallery_image,
)
from ..storefront_index import indexed_page
from ..storefront_merchandising import MerchandisingScore
from ..storefront_ranking_signals import catalog_ranks, sold_by_product
from ..storefront_paging import PRICE_SORTS, discount, page_groups
from ..storefront_normalization import category_label, normalized_label, public_facets, public_text, store_normalization
from ..storefront_presentation import catalog_facets, fold, quick_group, variant_summary
from ..storefront_inventory import (
    catalog_stock,
    erp_catalog_rows,
    stock_column,
    storefront_variant_rows,
    fresh_inventory,
    store_connections,
)
from ..erp_models import (
    SourceRecord,
    InventoryBalance,
    Price,
    PriceList,
    PricingRule,
    SyncStream,
)

router = APIRouter()


def safe_image(value):
    if not isinstance(value, str):
        return False
    if value.startswith("/media/") and ".." not in value and "?" not in value:
        return True
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.port not in (None, 443)
        ):
            return False
        host = parsed.hostname
        allowed = {
            "uploader-vpsa-store.s3.amazonaws.com",
            "uploader-vpsa-store.s3-sa-east-1.amazonaws.com",
            "ik.imagekit.io",
        }
        allowed.update(
            v.strip().lower()
            for v in os.getenv("ERP_MEDIA_ALLOWED_HOSTS", "").split(",")
            if v.strip()
        )
        if host not in allowed:
            return False
        if host == "localhost" or host.endswith((".local", ".internal")):
            return False
        try:
            if not ipaddress.ip_address(host).is_global:
                return False
        except ValueError:
            pass
        return True
    except ValueError:
        return False


def media_key(reference, selector):
    """A stable selector identity independent of an industry's variant dimensions."""
    suffix = (
        hashlib.sha256(
            json.dumps(selector, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()
        if selector
        else ""
    )
    return reference + ":" + suffix


def money(value):
    if value is None:
        return None
    value = Decimal(str(value))
    return (
        value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if value.is_finite() and value >= 0
        else None
    )


def eligible(table, branch_id, clock):
    return (
        table.active
        and table.available
        and not table.deleted
        and not table.attributes.get("purchase_only")
        and not table.customer_classes
        and (not table.location_ids or branch_id in table.location_ids)
        and (
            table.permanent
            or (
                (table.valid_from is None or table.valid_from <= clock)
                and (table.valid_until is None or clock < table.valid_until)
            )
        )
    )


def effective_price(
    tables,
    prices,
    branch_id,
    clock,
    *,
    configured=None,
    local_discount=None,
    unresolved=False,
):
    if unresolved:
        return None, None, None, None
    return _price_from_tables(
        _applicable_tables(tables, branch_id, clock, configured),
        prices,
        clock,
        local_discount=local_discount,
    )


def _applicable_tables(tables, branch_id, clock, configured):
    return {
        key: table
        for key, table in tables.items()
        if (configured is None or key == str(configured))
        and eligible(table, branch_id, clock)
    }


def apply_parent_discount(price, policy, clock):
    if price is not None and policy and not policy.get("canceled"):
        try:
            starts = datetime.fromisoformat(policy["starts_at"])
            ends = datetime.fromisoformat(policy["expires_at"])
            percent = Decimal(str(policy["percent"]))
            if (
                starts.tzinfo
                and ends.tzinfo
                and starts <= clock < ends
                and 0 < percent <= 100
            ):
                return money(price * (100 - percent) / 100), ends
        except (KeyError, ValueError, TypeError, ArithmeticError):
            pass
    return price, None


def _price_from_tables(tables, prices, clock, *, local_discount=None):
    candidates = []
    for key, table in tables.items():
        value = prices.get(key)
        if (
            value is not None
            and value.active
            and value.amount is not None
            and value.amount > 0
        ):
            end = (
                table.valid_until.timestamp()
                if not table.permanent and table.valid_until
                else float("inf")
            )
            candidates.append((table.priority, -end, key, table, value.amount))
    if not candidates:
        return None, None, None, None
    candidates.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
    best = candidates[0]
    if any(row[:2] == best[:2] and row[4] != best[4] for row in candidates[1:]):
        return None, None, None, None
    _, _, table_id, table, amount = best
    price = money(amount)
    reference = (table.references.get("discount_reference") or {}).get(
        "external_id"
    ) or "1"
    reference_price = prices.get(reference)
    original = (
        money(reference_price.amount)
        if reference_price and reference_price.active
        else None
    )
    if not table.attributes.get("show_discount", table.promotional):
        original = None
    expiry = None if table.permanent else table.valid_until
    discounted, discount_expiry = apply_parent_discount(price, local_discount, clock)
    if discount_expiry:
        original, price = price, discounted
        expiry = min(expiry, discount_expiry) if expiry else discount_expiry
    if original is not None and price is not None and original <= price:
        original = None
    return price, original, table_id, expiry


def parent_discounts(db, store):
    from ..storefront_order import policy_rows

    return {
        row.source_id: row.data
        for row in db.scalars(policy_rows(store, "parent_discount"))
    }


def _price_lookup(db, store, connections, clock, targets):
    product_external = {key[1] for key in targets}
    scopes = {key[0] for key in targets}
    connection_by_id = {connection.id: connection for connection in connections}
    streams = {
        (s.connection_id, s.resource): s
        for s in db.scalars(
            select(SyncStream).where(
                SyncStream.connection_id.in_(scopes),
                ~SyncStream.resource.like("invoice_%"),
            )
        )
    }
    table_rows = db.execute(
        select(PriceList, SourceRecord.external_id)
        .join(SourceRecord, SourceRecord.id == PriceList.id)
        .where(
            PriceList.connection_id.in_(scopes),
            SourceRecord.mapping_error.is_(None),
        )
    ).all()
    fresh_cutoff = clock - timedelta(hours=24)
    tables_by_connection = {key: {} for key in scopes}
    for table, external in table_rows:
        headers = streams.get((table.connection_id, "price_lists"))
        prices_stream = streams.get((table.connection_id, "prices:" + external))
        if all(
            state and state.last_success_at and state.last_success_at >= fresh_cutoff
            for state in (headers, prices_stream)
        ):
            tables_by_connection[table.connection_id][external] = table
    configured = store.settings.get("storefront", {}).get("price_list_external_id")
    applicable_tables = {
        key: _applicable_tables(
            tables, connection_by_id[key].branch_id, clock, configured
        )
        for key, tables in tables_by_connection.items()
    }
    applicable_pairs = [
        (connection_id, table_id)
        for connection_id, tables in applicable_tables.items()
        for table_id in tables
    ]
    prices = {}
    if applicable_pairs:
        for value in db.execute(
            select(
                Price.connection_id,
                Price.product_external_id,
                Price.price_list_external_id,
                Price.active,
                Price.amount,
            )
            .join(SourceRecord, SourceRecord.id == Price.id)
            .where(
                tuple_(Price.connection_id, Price.price_list_external_id).in_(applicable_pairs),
                Price.product_external_id.in_(product_external),
                SourceRecord.mapping_error.is_(None),
            )
        ):
            prices.setdefault((value.connection_id, value.product_external_id), {})[
                value.price_list_external_id
            ] = value
    discounts = parent_discounts(db, store)
    unresolved = {
        r.connection_id
        for r in db.scalars(
            select(PricingRule).where(
                PricingRule.connection_id.in_(scopes),
                PricingRule.active.is_(True),
                PricingRule.rule_type == "price_configurations",
            )
        )
        if not r.definition.get("conditions", {}).get("excluido")
        and r.definition.get("conditions", {}).get("disponivel") is not False
        and (
            r.definition.get("conditions", {}).get("permanente") is True
            or (
                (r.valid_from is None or r.valid_from <= clock)
                and (r.valid_until is None or clock < r.valid_until)
            )
        )
        and (
            not r.definition.get("locations")
            or connection_by_id[r.connection_id].branch_id
            in [str(v) for v in r.definition["locations"]]
        )
        and not r.definition.get("customer_classes")
    }
    unresolved.update(
        db.scalars(
            select(SourceRecord.connection_id).where(
                SourceRecord.connection_id.in_(scopes),
                SourceRecord.resource.in_(("price_lists", "price_configurations")),
                SourceRecord.mapping_error.is_not(None),
            )
        )
    )

    def resolve(connection_id, resource, external_id, reference, variable_price):
        if (
            resource != "products"
            or connection_id in unresolved
            or variable_price is True
        ):
            return None, None, None, None
        return _price_from_tables(
            applicable_tables[connection_id],
            prices.get((connection_id, external_id), {}),
            clock,
            local_discount=discounts.get(reference),
        )

    return resolve


def erp_product_facets(presentation, behavior, normalization, name, category, attributes, classifications):
    attributes = {
        **behavior.variant_defaults,
        **{key: value for key, value in attributes.items() if value is not None and value != ""},
    }
    return catalog_facets(
        presentation,
        name,
        category,
        attributes,
        classifications,
        normalized_source=normalization.normalized_source,
        derived=behavior.derived_facets,
    )


def _storefront_fields(product, presentation, behavior, parent_name, category, normalization):
    category = category_label(normalization, product.classifications, category)
    name = parent_name or product.name
    facets = erp_product_facets(
        presentation, behavior, normalization, name, category,
        product.variant_attributes, product.classifications,
    )
    return {
        "reference": product.reference,
        "name": public_text(normalization, name),
        "category": public_text(normalization, category),
        "facets": public_facets(normalization, facets),
        "group_id": quick_group(product, presentation, facets),
    }


def catalog_media(db, store, products, *, public_only=True):
    """Load only media metadata for eligible variants, without hydrating content."""
    local = {}
    references = {product.reference for product in products if product.reference}
    for data in db.scalars(
        select(Record.data).where(
            Record.tenant_id == store.tenant_id, Record.store_id == store.id,
            Record.kind == "product_media",
            Record.data["reference"].as_string().in_(references),
        )
    ):
        if data.get("approved"):
            local.setdefault(data.get("reference"), []).append(data)
    brand_id = store.storefront_brand_id
    policy = catalog_rules(db, store).media
    references = {
        catalog_media_identity(policy, p.reference, {}, sku=p.sku, barcode=p.barcode)[0]
        for p in products
    } if brand_id else set()
    galleries = brand_galleries(db, brand_id, references)

    @lru_cache(maxsize=8192)
    def allowed(url):
        return not excluded_photo(url, policy) and (not public_only or public_photo(url)) and (
            safe_image(url) or configured_image(url, policy) or (
                isinstance(url, str) and store_gallery_image(url, store.slug) is not None
            )
        )

    def galleries_for(product):
        attrs = {key: str(value) for key, value in product.variant_attributes.items()}
        local_media = matching_media(local.get(product.reference, ()), attrs)
        if not galleries:
            return local_media, ([], [], {})
        ref, attrs = catalog_media_identity(
            policy, product.reference, product.variant_attributes,
            sku=product.sku, barcode=product.barcode,
        )
        return local_media, matching_media(galleries.get(ref, ()), attrs)

    def has_photo(row):
        if row.asset_digest or (
            public_photo(row.asset_source) and safe_image(row.asset_source)
            and not excluded_photo(row.asset_source, policy)
        ) or any(allowed(url) for url in row.erp_images or ()):
            return True
        local_media, shared_media = galleries_for(row)
        return any(allowed(url) for url in local_media[0]) or any(
            public_photo(url) and not excluded_photo(url, policy) for url in shared_media[0]
        )

    def resolve(product, erp_images, uploaded=None, uploaded_source=None):
        (local_images, _, local_roles), (shared_images, videos, shared_roles) = galleries_for(product)
        if public_only:
            uploaded = uploaded if public_photo(uploaded) else None
            shared_images = [url for url in shared_images if public_photo(url)]
        uploaded = None if excluded_photo(uploaded, policy) else uploaded
        shared_images = [url for url in shared_images if not excluded_photo(url, policy)]
        local_images = [url for url in local_images if allowed(url)]
        erp_images = [url for url in erp_images or () if allowed(url)]
        primary = local_images or shared_images or erp_images
        # Allow a tagged model/complete photo from another approved source to
        # become the lead while keeping existing untagged gallery precedence.
        roles = {**shared_roles, **local_roles}
        if uploaded and uploaded_source and uploaded != uploaded_source:
            inferred = {0: "model", 1: "complete", 3: "part"}.get(photo_priority(uploaded_source, {}, policy))
            if inferred:
                roles[uploaded] = inferred
        preferred = [
            url for url in [*local_images, *shared_images, *erp_images]
            if photo_priority(url, roles, policy) <= 1
        ]
        images, priority = order_photos(
            [*([uploaded] if uploaded else []), *primary, *preferred], roles, policy
        )
        return images, videos, priority

    return resolve, has_photo


def variant_photo_flags(db, store, rows):
    if not rows:
        return {}
    _, has_photo = catalog_media(db, store, rows)
    return {row.id: has_photo(row) for row in rows}


def catalog_variant_rows(db, store, ready, *, prices=False, ranking=False):
    policy = catalog_rules(db, store).stock
    stock = stock_column(policy)
    joined = storefront_variant_rows(store, ready, policy)
    query = joined.with_only_columns(
        Product.id.label("product_id"),
        stock.label("order_stock"),
        Product.created_at,
        Record.id,
        Product.name,
        Product.reference,
        Product.sku,
        Product.barcode,
        Product.attributes["images"].label("erp_images"),
        StorefrontProductAsset.digest.label("asset_digest"),
        StorefrontProductAsset.source_url.label("asset_source"),
        Product.connection_id,
        joined.selected_columns.external_id,
        Product.parent_external_id,
        Product.classifications,
        Product.variant_attributes,
        Product.attributes["parent"]["nome"].as_string().label("parent_name"),
        Record.data["category"].as_string().label("category"),
    )
    if prices or ranking:
        query = query.add_columns(Product.attributes["variable_price"].label("variable_price"))
    if ranking:
        query = query.add_columns(Record.data["price"].label("base_price"))
    return db.execute(query.order_by(stock.desc(), Product.id)).all()


def catalog_variant(row, presentation, behavior, normalization):
    return {
        "id": row.id,
        "created_at": row.created_at,
        "rank_stock": Decimal(floor(row.order_stock)) if behavior.stock.whole_units else row.order_stock,
        **_storefront_fields(row, presentation, behavior, row.parent_name, row.category, normalization),
    }


def _live_storefront_page(
    db,
    store,
    connections,
    presentation,
    ready,
    clock,
    *,
    q,
    filters,
    sort,
    page,
    limit,
    score=None,
    liked=None,
):
    behavior = catalog_rules(db, store)
    ranking = isinstance(score, MerchandisingScore)
    needs_price = sort in PRICE_SORTS or (
        ranking and (score.weights["discount"] or score.weights["value"])
    )
    sales = sort == "best-sellers"
    rows = catalog_variant_rows(db, store, ready, prices=needs_price, ranking=ranking)
    photos = variant_photo_flags(db, store, rows)
    normalization = store_normalization(db, store)
    resolve_price = (
        _price_lookup(
            db,
            store,
            connections,
            clock,
            {(row.connection_id, row.external_id) for row in rows},
        )
        if rows and needs_price and ranking
        else None
    )

    def variants():
        for row in rows:
            variant = catalog_variant(row, presentation, behavior, normalization)
            variant["has_photo"] = photos[row.id]
            if resolve_price:
                price, original, _, _ = resolve_price(
                    row.connection_id,
                    "products",
                    row.external_id,
                    row.reference,
                    row.variable_price,
                )
                variant["price"] = float(price) if price is not None else None
                variant["original_price"] = (
                    float(original) if original is not None else None
                )
            if ranking:
                projection = project(row, behavior.projection)
                variant.update(
                    ranking_key=(
                        row.connection_id,
                        row.reference or row.parent_external_id or row.product_id,
                        str(projection.get("color", "")),
                    ),
                    external_key=(row.connection_id, row.external_id),
                    category=variant["category"],
                    collection=projection.get("collection", ""),
                    gender=projection.get("gender", ""),
                    base_price=float(row.base_price)
                    if isinstance(row.base_price, (int, float, Decimal))
                    else 0,
                    stock=float(variant["rank_stock"]),
                    price=variant.get("price"),
                    discountPercent=discount(variant) if resolve_price else 0,
                )
            yield variant

    def prepare_order(matches):
        if not matches:
            return
        sources = [by_record[variant["id"]] for variant in matches]
        sold = sold_by_product(db, store, clock, sources) if sales else {}
        price_for = (
            _price_lookup(db, store, connections, clock, {
                (row.connection_id, row.external_id) for row in sources
            })
            if needs_price else None
        )
        for variant, row in zip(matches, sources, strict=True):
            if sales:
                variant["sold"] = sold.get((row.connection_id, row.external_id), 0)
            if price_for:
                price, original, _, _ = price_for(
                    row.connection_id, "products", row.external_id, row.reference, row.variable_price
                )
                variant["price"] = float(price) if price is not None else None
                variant["original_price"] = float(original) if original is not None else None

    by_record = {row.id: row for row in rows}
    candidates = list(variants()) if ranking else variants()
    ranks = catalog_ranks(candidates, score, clock, store, db=db) if ranking else None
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
        prepare_order=prepare_order if (sales or needs_price) and not ranking else None,
    )
    product_ids = {row.id: row.product_id for row in rows}
    return [(id_, product_ids[id_]) for id_ in ids], next_page, options


def storefront_catalog_page(
    db,
    store,
    connections,
    presentation,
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
    clock = clock or now()
    ready = fresh_inventory(db, connections, clock)
    if not ready:
        raise HTTPException(
            503,
            "Estamos atualizando nosso estoque. Volte em breve.",
            headers={"Cache-Control": "no-store"},
        )
    result = (
        indexed_page(
            db,
            store,
            connections,
            presentation,
            ready,
            q=q,
            filters=filters,
            sort=sort,
            page=page,
            limit=limit,
            score=score,
            clock=clock,
            liked=liked,
        )
        if sort not in PRICE_SORTS and not isinstance(score, MerchandisingScore)
        else None
    )
    if result is None:
        result = _live_storefront_page(
            db,
            store,
            connections,
            presentation,
            ready,
            clock,
            q=q,
            filters=filters,
            sort=sort,
            page=page,
            limit=limit,
            score=score,
            liked=liked,
        )
    selected, next_page, options = result
    products = []
    if selected:
        details = read_catalog(
            db,
            store,
            connections,
            storefront=True,
            presentation=presentation,
            product_ids=[product_id for _, product_id in selected],
            record_ids=[record_id for record_id, _ in selected],
            clock=clock,
        )["products"]
        by_id = {item["id"]: item for item in details}
        products = [by_id[id_] for id_, _ in selected if id_ in by_id]
    return products, next_page, options


def storefront_detail_ids(db, store, connections, presentation, detail):
    ready = fresh_inventory(db, connections, now())
    behavior = catalog_rules(db, store)
    rows = erp_catalog_rows(store, ready, policy=behavior.stock, record_ids=[detail]).with_only_columns(
        Product.connection_id, Product.parent_external_id, Product.reference,
        Product.variant_attributes, Product.classifications, Product.name,
    )
    anchor = db.execute(rows).one_or_none()
    if anchor is None or not presentation.quick_add:
        return [detail]
    normalization = store_normalization(db, store)
    group = _storefront_fields(anchor, presentation, behavior, None, None, normalization)["group_id"]
    if not group:
        return [detail]
    family = Product.parent_external_id == anchor.parent_external_id if anchor.parent_external_id else (
        Product.parent_external_id.is_(None) & (Product.reference == anchor.reference)
    )
    siblings = erp_catalog_rows(store, ready, policy=behavior.stock).with_only_columns(
        Record.id, Product.connection_id, Product.parent_external_id, Product.reference,
        Product.variant_attributes, Product.classifications, Product.name,
    ).where(Product.connection_id == anchor.connection_id, family).order_by(Record.id).limit(150)
    return [detail, *[
        row.id for row in db.execute(siblings)
        if row.id != detail and _storefront_fields(
            row, presentation, behavior, None, None, normalization
        )["group_id"] == group
    ]]



@router.get("/api/v1/public/stores/{slug}/catalog")
def catalog(slug: str, response: Response, after: str = "", limit: int = 100):
    if not 1 <= limit <= 200:
        raise HTTPException(422)
    response.headers["Cache-Control"] = "no-store"
    with Session() as db:
        store = public_store_scope(db, slug)
        return read_catalog(
            db, store, store_connections(db, store), after=after, limit=limit
        )


def read_catalog(
    db,
    store,
    connections,
    *,
    after="",
    limit=None,
    storefront=False,
    q="",
    presentation=None,
    record_ids=None,
    product_ids=None,
    clock=None,
):
    clock = clock or now()
    settings = store.settings.get("storefront", {})
    store_info = {
        "name": settings.get("display_name") or store.name,
        "slug": store.slug,
        "whatsapp": store.settings.get("whatsapp", ""),
    }
    if not connections:
        return {"store": store_info, "products": [], "next_cursor": None}
    prefix = asset_prefix(db, store)
    ready = fresh_inventory(db, connections, clock)
    behavior = catalog_rules(db, store)
    page_in_database = not storefront and not q and limit is not None
    query = erp_catalog_rows(
        store,
        ready,
        policy=behavior.stock,
        allow_untracked=not storefront,
        record_ids=record_ids,
        product_ids=product_ids,
        after=after if not storefront else None,
        limit=limit + 1 if page_in_database else None,
    )
    if record_ids is not None or product_ids is not None:
        query = query.outerjoin(
            StorefrontProductAsset, StorefrontProductAsset.product_id == Record.id
        ).add_columns(Record, StorefrontProductAsset)
    query = query.options(
        load_only(
            Product.connection_id,
            Product.name,
            Product.reference,
            Product.sku,
            Product.barcode,
            Product.parent_external_id,
            Product.attributes,
            Product.classifications,
            Product.variant_attributes,
            Product.offering_type,
            Product.unit,
            Product.created_at,
            Product.tracking_mode,
        ),
        load_only(ProductSource.resource, ProductSource.external_id),
        load_only(InventoryBalance.on_hand, InventoryBalance.available),
        load_only(Record.data),
        load_only(StorefrontProductAsset.digest, StorefrontProductAsset.source_url),
    )
    if q and not storefront:
        query = query.where(
            or_(
                Product.name.icontains(q, autoescape=True),
                Product.reference.icontains(q, autoescape=True),
                Product.attributes["parent"]["nome"]
                .as_string()
                .icontains(q, autoescape=True),
                Record.data["description"].as_string().icontains(q, autoescape=True),
            )
        )
    if storefront:
        query = query.order_by(stock_column(behavior.stock).desc(), Product.id)
    else:
        query = query.order_by(Product.id)
    if limit is not None and not page_in_database:
        query = query.limit(limit + 1)
    rows = db.execute(query).all()
    if not ready and (storefront or not rows):
        raise HTTPException(
            503,
            "Estamos atualizando nosso estoque. Volte em breve.",
            headers={"Cache-Control": "no-store"},
        )
    page = rows[:limit] if limit is not None else rows
    if not page:
        return {"store": store_info, "products": [], "next_cursor": None}
    resolve_price = _price_lookup(
        db,
        store,
        connections,
        clock,
        {(product.connection_id, source.external_id) for product, source, *_ in page},
    )
    media, _ = catalog_media(db, store, [product for product, *_ in page], public_only=storefront)
    normalization = store_normalization(db, store)
    products = []
    search_term = fold(public_text(normalization, q.strip()))
    expiries = []
    show = settings.get("show_prices", True)
    profile = settings.get("catalog_profile")
    for product, source, balance, editorial, asset in page:
        stock = catalog_stock(behavior.stock, balance)
        price, original, _, expiry = resolve_price(
            product.connection_id,
            source.resource,
            source.external_id,
            product.reference,
            product.attributes.get("variable_price"),
        )
        if expiry:
            expiries.append(expiry)
        uploaded = (
            product_image(
                store,
                prefix,
                editorial,
                asset,
                public=bool(stock and stock > 0 and product.connection_id in ready),
            )
            if asset
            else None
        )
        if uploaded and not (asset.digest or safe_image(uploaded)):
            uploaded = None
        images, videos, photo_priority = media(product, product.attributes.get("images"), uploaded, asset.source_url if asset else None)
        parent_name = (product.attributes.get("parent") or {}).get("nome")
        if storefront:
            fields = _storefront_fields(
                product,
                presentation,
                behavior,
                parent_name,
                editorial.data.get("category"),
                normalization,
            )
            description = public_text(normalization, editorial.data.get("description"))
            if search_term and not any(
                search_term in fold(value or "")
                for value in (fields["name"], public_text(normalization, product.name), product.reference, description)
            ):
                continue
            legacy_variant = behavior.legacy_variant
            legacy_value = product.variant_attributes.get(legacy_variant) or behavior.variant_defaults.get(legacy_variant)

            products.append(
                {
                    "id": editorial.id,
                    **fields,
                    "description": description,
                    "sku_add": True,
                    "variant_summary": public_text(normalization, variant_summary(
                        product, presentation,
                        lambda key, value: normalized_label(value, normalization.field_rules.get(key)),
                    )),
                    "variants": [public_text(normalization, legacy_value)] if legacy_value else editorial.data.get("variants"),
                    "image": images[0] if images else None,
                    "images": images,
                    "photo_priority": photo_priority,
                    **({"videos": videos} if videos else {}),
                    "price": float(price) if show and price is not None else None,
                    "original_price": float(original)
                    if show and original is not None
                    else None,
                    "stock": float(stock),
                }
            )
            continue
        products.append(
            {
                "id": product.id,
                "reference": product.reference,
                "name": editorial.data.get("description")
                or parent_name
                or product.name,
                "offeringType": product.offering_type,
                "parentExternalId": product.parent_external_id,
                "unit": product.unit,
                "variantAttributes": product.variant_attributes,
                "classifications": product.classifications,
                **export_projection(product, behavior.projection, profile),
                "createdAt": product.created_at.isoformat()
                if product.created_at
                else None,
                "availabilityMode": "untracked"
                if product.tracking_mode == "none"
                else "inventory",
                "stock": format(stock, "f")
                if stock is not None and (not behavior.stock.allow_untracked or product.tracking_mode != "none")
                else None,
                "price": str(price) if show and price is not None else None,
                "originalPrice": str(original)
                if show and original is not None
                else None,
                "images": images,
                **({"videos": videos} if videos else {}),
                "discountPercent": str(
                    ((original - price) / original * 100).quantize(Decimal("0.1"))
                )
                if show and original
                else "0",
            }
        )
    return {
        "store": store_info,
        "products": products,
        "next_cursor": rows[limit - 1][0].id
        if limit is not None and len(rows) > limit
        else None,
        "priceExpiresAt": min(expiries).isoformat() if expiries else None,
        "serverTime": clock.isoformat(),
    }
