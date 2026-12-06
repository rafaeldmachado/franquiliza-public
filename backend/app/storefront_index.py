"""Persist the eligibility and grouping work needed to browse a store catalog."""

import logging
from datetime import timedelta

from sqlalchemy import Numeric, Text, cast, delete, func, literal, or_, select, text, true, update
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, distinct_on, insert
from sqlalchemy.exc import DBAPIError

from .db import Session, Store, Tenant, now, uid
from .storefront_index_models import StorefrontCatalogState, StorefrontCatalogVariant
from .storefront_inventory import fresh_inventory, store_connections
from .catalog_configuration import catalog_rules
from .storefront_normalization import store_normalization
from .storefront_order import indexed_order_values
from .storefront_paging import (
    FacetGroups,
    ScopedChoice,
    facet_fields,
    facet_options,
    group_key,
    name_order,
    searchable_terms,
)
from .storefront_presentation import configured_keys, fold, presentation_for
from .storefront_ranking_signals import sold_by_product

log = logging.getLogger(__name__)
State = StorefrontCatalogState
Variant = StorefrontCatalogVariant
REFRESH_DELAY = timedelta(seconds=2)


def queue_catalog_refresh(db, tenant_id, store_id):
    # Invalidate with the source transaction. An older snapshot becomes invisible
    # to readers at exactly the same commit as the updated stock or product.
    values = {"revision": uid(), "requested_at": now() + REFRESH_DELAY}
    db.execute(
        insert(State)
        .values(tenant_id=tenant_id, store_id=store_id, **values)
        .on_conflict_do_update(
            index_elements=[State.store_id],
            set_=values,
            where=State.tenant_id == tenant_id,
        )
    )


def queue_brand_catalog_refresh(db, brand_id):
    stores = db.execute(
        select(Store.tenant_id, Store.id)
        .where(Store.storefront_brand_id == brand_id)
        .order_by(Store.tenant_id, Store.id)
    ).all()
    for tenant_id, store_id in stores:
        # The platform-admin / brand-agent authorization precedes this fan-out.
        # Each enqueue still writes through the store's normal RLS policy.
        db.execute(
            text("""
            SELECT set_config('app.tenant_id', :tenant, true),
                   set_config('app.store_id', :store, true)
        """),
            {"tenant": tenant_id, "store": store_id},
        )
        queue_catalog_refresh(db, tenant_id, store_id)


def catalog_scope(db, store, connections, presentation, ready):
    routes = db.execute(
        text("""
        SELECT connection_id, source_connection_id FROM erp_dataset_routes
        WHERE tenant_id = :tenant AND store_id = :store AND resource = 'products'
    """),
        {"tenant": store.tenant_id, "store": store.id},
    ).all()
    settings = presentation.model_dump(mode="json")
    return {
        "brand": store.storefront_brand_id,
        "presentation": settings,
        "product_routes": dict(routes),
        "connections": {
            connection.id: connection.branch_id
            for connection in connections
            if connection.id in ready
        },
    }


def queue_if_inventory_scope_changed(db, connection):
    state = db.get(State, connection.store_id)
    if state and state.published_revision != state.revision:
        return
    store = db.get(Store, connection.store_id)
    connections = store_connections(db, store)
    ready = fresh_inventory(db, connections, now())
    if not state or state.scope != catalog_scope(
        db, store, connections, presentation_for(db, store), ready
    ):
        queue_catalog_refresh(db, store.tenant_id, store.id)


def indexed_page(
    db,
    store,
    connections,
    presentation,
    ready,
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
    state = db.get(State, store.id)
    if (
        not state
        or state.tenant_id != store.tenant_id
        or state.published_revision != state.revision
        or state.scope != catalog_scope(db, store, connections, presentation, ready)
    ):
        return None
    if liked is not None and not liked:
        return [], None, {}
    offset = (page - 1) * limit
    if offset >= 2**63:
        return [], None, {}

    term = fold(q.strip())
    filters = {
        key: values if isinstance(values, list) else [values]
        for key, values in filters.items()
    }
    text_parameters = term + "".join(
        value for values in filters.values() for value in values
    )
    # Keep the Python matcher for inputs PostgreSQL text cannot represent.
    if "\x00" in text_parameters:
        return None
    try:
        text_parameters.encode("utf-8")
    except UnicodeEncodeError:
        return None

    query = select(
        Variant.product_id,
        Variant.record_id,
        Variant.group_key,
        Variant.stock,
        Variant.position,
        Variant.name_rank,
        Variant.has_photo,
    ).where(Variant.tenant_id == store.tenant_id, Variant.store_id == store.id)
    if liked is not None:
        query = query.where(Variant.group_key.in_(liked))
    if term:
        value = func.unnest(Variant.search_terms).column_valued("term")
        query = query.where(
            select(1).where(func.strpos(value, term) > 0).correlate(Variant).exists()
        )
    conditions = {
        key: Variant.facets[key].has_any(cast(values, ARRAY(Text)))
        for key, values in filters.items()
    }
    options = {}
    if page == 1:
        options = state.facet_options or {}
        if filters or term or liked is not None:
            field = func.jsonb_each(Variant.facets).table_valued("key", "value").lateral()
            choice = func.jsonb_array_elements_text(field.c.value).table_valued("value").lateral()
            rows = db.execute(
                query.with_only_columns(field.c.key, choice.c.value)
                .join_from(Variant, field, true())
                .join(choice, true())
                .where(
                    field.c.key.in_(options),
                    *(or_(field.c.key == key, condition) for key, condition in conditions.items()),
                )
                .distinct()
            )
            available = {}
            for key, value in rows:
                available.setdefault(key, set()).add(value)
            options = {
                key: [choice for choice in choices if choice["value"] in available[key]]
                for key, choices in options.items()
                if key in available
            }

    query = query.where(*conditions.values())
    sales = sort == "best-sellers"
    ranked = sort in ("newest", "merchandising") or sales
    if sales:
        sources = db.execute(query.with_only_columns(
            Variant.record_id, Variant.connection_id, Variant.external_id
        )).all()
        sold = sold_by_product(db, store, clock, sources)
        quantities = {
            row.record_id: sold[row.connection_id, row.external_id]
            for row in sources if sold.get((row.connection_id, row.external_id))
        }
    elif ranked:
        query = query.add_columns(Variant.created_at)
    matching = query.cte("matching_variants").prefix_with("MATERIALIZED")
    columns = matching.c
    groups = (
        select(
            columns.group_key,
            columns.stock,
            columns.product_id,
            columns.position,
            columns.name_rank,
            func.bool_or(columns.has_photo)
            .over(partition_by=columns.group_key)
            .label("group_photo"),
        )
        .ext(distinct_on(columns.group_key))
        .order_by(
            columns.group_key,
            columns.stock.desc(),
            columns.product_id,
            columns.position,
        )
    )
    if sales:
        units = cast(literal(quantities, type_=JSONB)[columns.record_id].as_string(), Numeric)
        groups = groups.add_columns(
            func.sum(func.coalesce(units, 0)).over(partition_by=columns.group_key).label("rank_score")
        )
    elif ranked:
        groups = groups.add_columns(
            indexed_order_values(
                columns, sort, score, clock, catalog_rules(db, store).stock.whole_units
            ).label("rank_score")
        )
    groups = groups.subquery()

    def group_order(columns):
        default = (columns.stock.desc(), columns.product_id, columns.position)
        photo = columns.group_photo.desc()
        if ranked:
            return (photo, columns.rank_score.desc().nulls_last(), *default)
        return (
            (photo, columns.name_rank, *default)
            if sort == "name"
            else (photo, *default)
        )

    selected = (
        select(groups)
        .order_by(*group_order(groups.c))
        .offset(offset)
        .limit(limit + 1)
        .subquery()
    )
    rows = db.execute(
        select(columns.record_id, columns.product_id, columns.group_key)
        .join(selected, selected.c.group_key == columns.group_key)
        .order_by(
            *group_order(selected.c),
            columns.stock.desc(),
            columns.product_id,
            columns.position,
        )
    ).all()
    group_keys = list(dict.fromkeys(row.group_key for row in rows))
    extra = group_keys[-1] if len(group_keys) > limit else None
    return (
        [(row.record_id, row.product_id) for row in rows if row.group_key != extra],
        page + 1 if extra is not None else None,
        options,
    )


def _snapshot(db, store, ready, presentation):
    from .integrations.catalog import (
        catalog_variant,
        catalog_variant_rows,
        variant_photo_flags,
    )

    behavior = catalog_rules(db, store)
    fields = facet_fields(presentation)
    visible = configured_keys(presentation, grouping_sources=False)
    grouping = FacetGroups(presentation)
    rows = catalog_variant_rows(db, store, ready) if ready else []
    normalization = store_normalization(db, store)
    photos = variant_photo_flags(db, store, rows)
    variants = [
        catalog_variant(row, presentation, behavior, normalization) for row in rows
    ]
    ranks = [name_order(variant["name"] or "") for variant in variants]
    name_ranks = {key: rank for rank, key in enumerate(sorted(set(ranks)))}
    options = {field: {} for field in fields}

    entries = []
    for position, (row, variant, rank) in enumerate(zip(rows, variants, ranks)):
        facets = {field: grouping.choices(variant["facets"], field) for field in fields}
        for field, choices in facets.items():
            for value, label in choices.items():
                options[field].setdefault(value, label)
        entries.append(
            {
                "store_id": store.id,
                "tenant_id": store.tenant_id,
                "position": position,
                "product_id": row.product_id,
                "record_id": row.id,
                "connection_id": row.connection_id,
                "external_id": row.external_id,
                "group_key": group_key(variant),
                "stock": row.order_stock,
                "name_rank": name_ranks[rank],
                "has_photo": photos[row.id],
                "created_at": row.created_at,
                "search_terms": searchable_terms(variant, visible),
                "facets": {
                    field: list(dict.fromkeys([
                        *choices,
                        *(choice.base_value for choice in choices.values() if isinstance(choice, ScopedChoice)),
                    ]))
                    for field, choices in facets.items() if choices
                },
            }
        )
    return entries, facet_options(options)


def ensure_shared_editorial_records(db, store, ready):
    # Canonical product data lives with the publisher. These recipient records
    # are the store-owned anchors for descriptions, images and bag SKU IDs.
    db.execute(
        text("""
        INSERT INTO records (id, tenant_id, store_id, kind, source_id, data, updated_at)
        SELECT gen_random_uuid()::text, r.tenant_id, r.store_id, 'product',
            r.connection_id || ':' || balance.product_external_id,
            jsonb_build_object('name', product.name, 'active', product.active,
                'category', coalesce(product.classifications->0->>'name', ''),
                'price', src.payload->'preco'), now()
        FROM erp_dataset_routes r
        JOIN connections c ON c.id = r.connection_id
        JOIN erp_inventory_balances balance ON balance.connection_id = r.connection_id
            AND balance.balance_type = 'operational_current'
            AND balance.location_external_id = c.branch_id AND balance.on_hand > 0
        JOIN erp_source_records src ON src.connection_id = r.source_connection_id
            AND src.resource = 'products' AND src.external_id = balance.product_external_id
            AND src.mapping_error IS NULL
        JOIN erp_products product ON product.id = src.id
            AND product.active IS TRUE AND product.saleable IS TRUE AND product.is_parent IS NOT TRUE
        WHERE r.tenant_id = :tenant AND r.store_id = :store
            AND r.resource = 'products' AND r.connection_id = ANY(:ready)
        ON CONFLICT (tenant_id, store_id, kind, source_id) DO UPDATE
            SET data = records.data::jsonb || excluded.data::jsonb, updated_at = excluded.updated_at
            WHERE NOT records.data::jsonb @> excluded.data::jsonb
    """),
        {"tenant": store.tenant_id, "store": store.id, "ready": list(ready)},
    )

    db.execute(
        text("""
        INSERT INTO storefront_catalog_fields (tenant_id, store_id, key)
        SELECT DISTINCT r.tenant_id, r.store_id, field.key
        FROM erp_dataset_routes r
        JOIN connections c ON c.id = r.source_connection_id
        JOIN storefront_catalog_fields field ON field.store_id = c.store_id
            AND field.tenant_id = c.tenant_id
        WHERE r.tenant_id = :tenant AND r.store_id = :store AND r.resource = 'products'
        ON CONFLICT DO NOTHING
    """),
        {"tenant": store.tenant_id, "store": store.id},
    )


def _publish(db, store, state):
    connections = store_connections(db, store)
    presentation = presentation_for(db, store)
    enabled = "catalog" in db.get(Tenant, store.tenant_id).modules
    ready = fresh_inventory(db, connections, now()) if enabled else set()
    if ready:
        ensure_shared_editorial_records(db, store, ready)
    entries, options = _snapshot(db, store, ready, presentation)
    # A concurrent source commit changes the revision and aborts this snapshot
    # under repeatable read. A later worker can pick the retained request.
    db.execute(
        update(State)
        .where(State.store_id == store.id, State.revision == state.revision)
        .values(
            published_revision=state.revision,
            scope=catalog_scope(db, store, connections, presentation, ready),
            facet_options=options,
        )
    )
    db.execute(delete(Variant).where(Variant.store_id == store.id))
    for offset in range(0, len(entries), 500):
        db.execute(insert(Variant), entries[offset : offset + 500])


def refresh_one_catalog():
    with Session() as db:
        pending = db.execute(
            select(State.store_id, State.revision)
            .where(
                State.published_revision.is_distinct_from(State.revision),
                State.requested_at <= now(),
            )
            .order_by(State.requested_at, State.store_id)
            .limit(8)
        ).all()
    for store_id, revision in pending:
        try:
            with Session.begin() as db:
                db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
                db.execute(text("SET LOCAL statement_timeout = '30s'"))
                if not db.scalar(
                    select(
                        func.pg_try_advisory_xact_lock(
                            func.hashtextextended("storefront-catalog:" + store_id, 0)
                        )
                    )
                ):
                    continue
                state = db.get(State, store_id)
                if (
                    not state
                    or state.revision != revision
                    or state.published_revision == revision
                ):
                    continue
                _publish(db, db.get(Store, store_id), state)
            return True
        except Exception as error:
            if (
                isinstance(error, DBAPIError)
                and getattr(error.orig, "sqlstate", "") == "40001"
            ):
                continue
            log.warning(
                "Storefront catalog refresh failed type=%s", type(error).__name__
            )
            with Session.begin() as db:
                db.execute(
                    update(State)
                    .where(
                        State.store_id == store_id,
                        State.revision == revision,
                        State.published_revision.is_distinct_from(State.revision),
                    )
                    .values(requested_at=now() + timedelta(seconds=30))
                )
    return False
