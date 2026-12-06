"""Store-scoped product visibility shared by storefronts and image delivery."""

from datetime import timedelta
from math import floor

from sqlalchemy import Numeric, and_, case, cast, func, null, or_, select, true
from sqlalchemy.orm import aliased

from .catalog_configuration import StockPolicy, catalog_rules
from .db import Connection, Record, StorefrontProductAsset
from .erp_models import InventoryBalance, SourceRecord, SyncStream
from .integrations.datasets import VisibleProduct as Product
from .integrations.datasets import VisibleProductSource as ProductSource

STOCK_MAX_AGE = timedelta(hours=24)


def erp_record_key():
    return (
        ProductSource.connection_id
        + ":"
        + case((ProductSource.resource == "services", "services:"), else_="")
        + ProductSource.external_id
    )


def erp_record_match():
    return and_(
        Record.tenant_id == ProductSource.tenant_id,
        Record.store_id == ProductSource.store_id,
        Record.kind == "product",
        ProductSource.resource.in_(("products", "services")),
        Record.source_id == erp_record_key(),
    )


def store_connections(db, store):
    return db.scalars(
        select(Connection).where(
            Connection.tenant_id == store.tenant_id, Connection.store_id == store.id
        )
    ).all()


def fresh_inventory(db, connections, clock):
    connected = [c.id for c in connections if c.status == "connected" and not c.paused]
    return set(
        db.scalars(
            select(SyncStream.connection_id).where(
                SyncStream.connection_id.in_(connected),
                SyncStream.resource == "inventory_current",
                SyncStream.last_success_at >= clock - STOCK_MAX_AGE,
            )
        )
    )


def stock_column(policy):
    return InventoryBalance.on_hand if policy.balance == "on_hand" else InventoryBalance.available


def _stock_minimum(column, policy):
    minimum = max(policy.minimum, 1) if policy.whole_units else policy.minimum
    return column >= minimum if minimum else column > 0


def _saleable_products(store, policy):
    filters = (
        Product.tenant_id == store.tenant_id,
        Product.store_id == store.id,
        Product.active.is_(True),
        Product.saleable.is_(True),
        Product.is_parent.is_not(True),
    )
    rule = policy.classification
    if not rule:
        return filters

    brands = func.jsonb_array_elements(Product.classifications).column_valued(
        "catalog_classification", joins_implicitly=True
    )
    return (
        *filters,
        select(1)
        .where(
            func.lower(brands.op("->>")("scheme")) == rule.scheme.lower(),
            func.lower(brands.op("->>")("name")).contains(rule.contains.lower(), autoescape=True),
        )
        .correlate(Product)
        .exists(),
    )


def erp_facet_rows(db, store, policy, fields, *, category=False, editorial_category=False):
    """Project distinct metadata for grouping independently of current stock."""
    name = (
        func.coalesce(func.nullif(Product.attributes["parent"]["nome"].as_string(), ""), Product.name)
        if "$name" in fields else null()
    )
    classifications = (
        Product.classifications
        if category or any(key.startswith("classification:") for key in fields)
        else null()
    )
    attributes = Product.variant_attributes if any(key.startswith("variant:") for key in fields) else null()
    query = (
        select(name.label("name"), classifications.label("classifications"), attributes.label("variant_attributes"))
        .select_from(Product)
        .where(*_saleable_products(store, policy))
    )
    legacy = null()
    if editorial_category:
        # Resolve the scoped source key once. The product view already excludes mapping errors.
        sources = (
            select(ProductSource.id, ProductSource.connection_id, erp_record_key().label("record_key"))
            .where(ProductSource.tenant_id == store.tenant_id, ProductSource.store_id == store.id)
            .cte("catalog_facet_sources")
            .prefix_with("MATERIALIZED")
        )
        query = query.outerjoin(
            sources,
            (sources.c.id == Product.id) & (sources.c.connection_id == Product.connection_id),
        )
        legacy = (
            select(Record.data["category"].as_string())
            .where(*_editorial_scope(store), Record.source_id == sources.c.record_key)
            .correlate(sources)
            .scalar_subquery()
        )
    query = query.add_columns(legacy.label("category")).distinct()
    return db.execute(query.execution_options(yield_per=500))


def _erp_product_rows(store, fresh, policy, *, allow_untracked=False):
    balance_source = aliased(SourceRecord)
    visibility = and_(
        _stock_minimum(stock_column(policy), policy),
        Product.connection_id.in_(fresh),
        balance_source.mapping_error.is_(None),
    )
    if allow_untracked and policy.allow_untracked:
        visibility = or_(visibility, Product.tracking_mode == "none")
    return (
        select(Product, ProductSource, InventoryBalance)
        .select_from(Product)
        .join(ProductSource, ProductSource.id == Product.id)
        .join(Connection, Connection.id == Product.connection_id)
        .outerjoin(
            InventoryBalance,
            (ProductSource.resource == "products")
            & (InventoryBalance.connection_id == Product.connection_id)
            & (InventoryBalance.product_external_id == ProductSource.external_id)
            & (InventoryBalance.location_external_id == Connection.branch_id)
            & (InventoryBalance.balance_type == "operational_current"),
        )
        .outerjoin(balance_source, balance_source.id == InventoryBalance.id)
        .where(
            *_saleable_products(store, policy),
            Connection.status == "connected",
            Connection.paused.is_(False),
            ProductSource.mapping_error.is_(None),
            visibility,
        )
    )


def _stocked_product_rows(store, fresh, policy, *, record_ids=None):
    # Establish the small set of sellable balances before resolving ERP product
    # lineage. The current-stock slice excludes fiscal and historical balances.
    stock = (
        select(
            InventoryBalance.id,
            InventoryBalance.connection_id,
            InventoryBalance.product_external_id,
        )
        .join(Connection, Connection.id == InventoryBalance.connection_id)
        .join(SourceRecord, SourceRecord.id == InventoryBalance.id)
        .where(
            InventoryBalance.tenant_id == store.tenant_id,
            InventoryBalance.store_id == store.id,
            InventoryBalance.connection_id.in_(fresh),
            InventoryBalance.location_external_id == Connection.branch_id,
            InventoryBalance.balance_type == "operational_current",
            Connection.status == "connected",
            Connection.paused.is_(False),
            SourceRecord.mapping_error.is_(None),
            _stock_minimum(stock_column(policy), policy),
        )
    )
    if record_ids is not None:
        targets = select(Record.source_id).where(
            *_editorial_scope(store), Record.id.in_(record_ids)
        )
        stock = stock.where(
            (InventoryBalance.connection_id + ":" + InventoryBalance.product_external_id).in_(
                targets
            )
        )
    stock = stock.cte("catalog_current_stock").prefix_with("MATERIALIZED")

    # The provider-qualified lookup uses the unique source identity index.
    source = (
        select(ProductSource.id)
        .where(
            ProductSource.connection_id == stock.c.connection_id,
            ProductSource.resource == "products",
            ProductSource.external_id == stock.c.product_external_id,
            ProductSource.tenant_id == store.tenant_id,
            ProductSource.store_id == store.id,
            ProductSource.mapping_error.is_(None),
        )
        .correlate(stock)
        .limit(1)
        .lateral("catalog_product_source")
    )
    return (
        select(
            Product.id.label("product_id"),
            stock.c.id.label("balance_id"),
            (stock.c.connection_id + ":" + stock.c.product_external_id).label("record_key"),
            stock.c.product_external_id.label("external_id"),
        )
        .select_from(stock)
        .join(source, true())
        .join(Product, Product.id == source.c.id)
        .where(*_saleable_products(store, policy))
    )


def _editorial_scope(store):
    return (
        Record.tenant_id == store.tenant_id,
        Record.store_id == store.id,
        Record.kind == "product",
    )


def erp_catalog_rows(
    store,
    fresh,
    *,
    policy: StockPolicy,
    allow_untracked=False,
    record_ids=None,
    product_ids=None,
    after=None,
    limit=None,
):
    if record_ids is not None or product_ids is not None:
        query = (
            _erp_product_rows(store, fresh, policy)
            .join(Record, erp_record_match())
            .where(*_editorial_scope(store))
        )
        if record_ids is not None:
            query = query.where(Record.id.in_(record_ids))
        if product_ids is not None:
            query = query.where(Product.id.in_(product_ids))
        return query
    if allow_untracked and policy.allow_untracked:
        candidates = (
            _erp_product_rows(store, fresh, policy, allow_untracked=True)
            .where(ProductSource.resource.in_(("products", "services")))
            .with_only_columns(
                Product.id.label("product_id"),
                InventoryBalance.id.label("balance_id"),
                erp_record_key().label("record_key"),
                ProductSource.external_id.label("external_id"),
            )
        )
    else:
        candidates = _stocked_product_rows(store, fresh, policy)
    keys = _catalog_keys(store, candidates, after=after, limit=limit)
    return (
        _catalog_display_rows(keys)
        .add_columns(ProductSource)
        .join(ProductSource, ProductSource.id == keys.c.product_id)
        .with_only_columns(Product, ProductSource, InventoryBalance, Record, StorefrontProductAsset)
    )


def storefront_variant_rows(store, fresh, policy):
    keys = _catalog_keys(store, _stocked_product_rows(store, fresh, policy))
    return _catalog_display_rows(keys).add_columns(keys.c.external_id.label("external_id"))


def _catalog_keys(store, candidates, *, after=None, limit=None):
    if after is not None:
        candidates = candidates.where(Product.id > after)
    candidates = candidates.cte("catalog_candidates").prefix_with("MATERIALIZED")
    editorial = (
        select(Record.id)
        .where(*_editorial_scope(store), Record.source_id == candidates.c.record_key)
        .correlate(candidates)
        .limit(1)
        .lateral("catalog_editorial")
    )
    keys = (
        select(
            candidates.c.product_id,
            candidates.c.balance_id,
            candidates.c.external_id,
            editorial.c.id.label("record_id"),
        )
        .select_from(candidates)
        .join(editorial, true())
    )
    if limit is not None:
        # Resolve visibility and take the page before loading product or media data.
        keys = keys.order_by(candidates.c.product_id).limit(limit)
    return keys.subquery("catalog_keys")


def _catalog_display_rows(keys):
    return (
        select(Product, InventoryBalance, Record, StorefrontProductAsset)
        .select_from(keys)
        .join(Product, Product.id == keys.c.product_id)
        .outerjoin(InventoryBalance, InventoryBalance.id == keys.c.balance_id)
        .join(Record, Record.id == keys.c.record_id)
        .outerjoin(
            StorefrontProductAsset, StorefrontProductAsset.product_id == Record.id
        )
    )


def catalog_stock(policy, balance):
    if balance is None:
        return None
    amount = getattr(balance, policy.balance)
    return floor(amount) if policy.whole_units and amount is not None else amount


def local_catalog_rows(store, policy):
    # Standalone demo and older catalogs have explicit stock in the local record.
    # ERP-backed stores always use the canonical balance instead.
    value = Record.data["stock"].as_string()
    stock = case(
        (func.json_typeof(Record.data["stock"]) == "number", cast(value, Numeric))
    )
    available = _stock_minimum(stock, policy)
    if policy.whole_units:
        stock = func.floor(stock)
    return (
        select(Record, StorefrontProductAsset, stock.label("stock"))
        .outerjoin(
            StorefrontProductAsset, StorefrontProductAsset.product_id == Record.id
        )
        .where(
            Record.tenant_id == store.tenant_id,
            Record.store_id == store.id,
            Record.kind == "product",
            Record.data["active"].as_string().is_distinct_from("false"),
            Record.data["saleable"].as_string().is_distinct_from("false"),
            Record.data["is_parent"].as_string().is_distinct_from("true"),
            available,
        )
    )


def public_record_ids(db, store, clock, ids=None):
    if ids is not None and not ids:
        return set()
    connections = store_connections(db, store)
    policy = catalog_rules(db, store).stock
    if connections:
        ready = fresh_inventory(db, connections, clock)
        keys = _catalog_keys(
            store, _stocked_product_rows(store, ready, policy, record_ids=ids)
        )
        return set(db.scalars(select(keys.c.record_id)))
    query = local_catalog_rows(store, policy)
    if ids is not None:
        query = query.where(Record.id.in_(ids))
    return set(db.scalars(query.with_only_columns(Record.id)))
