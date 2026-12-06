"""ERP-qualified retail customer evidence and scoped portfolio ownership."""

from collections import defaultdict
from datetime import date, timedelta
import json
import re
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text, update

from .auth import effective_permissions, identity, store_access
from .bi.api import private, sources
from .catalog_configuration import catalog_rules
from .db import Membership, Record, Store, Tenant, now, tenant_session
from .operations import audit, lock_store

STORE_PATH = "/api/v1/stores/{store_id}/crm"
router = APIRouter(prefix=STORE_PATH)


def crm_access(claims, store_id, manage=False):
    access, grants = store_access(claims, store_id)
    if not {"crm:read", "crm:manage" if manage else "crm:read"} <= grants:
        raise HTTPException(403, "Sem acesso ao CRM desta loja")
    access.own_only = "crm:manage" not in grants
    return access


def record(db, access, kind, source_id):
    return db.scalar(
        select(Record).where(
            Record.tenant_id == access.tenant_id,
            Record.store_id == access.store_id,
            Record.kind == kind,
            Record.source_id == source_id,
        )
    )


def save_record(db, access, kind, source_id, data):
    row = record(db, access, kind, source_id)
    if row:
        row.data = data
        row.updated_at = now()
    else:
        db.add(
            Record(
                tenant_id=access.tenant_id,
                store_id=access.store_id,
                kind=kind,
                source_id=source_id,
                data=data,
            )
        )


def team(db, access):
    memberships = db.scalars(
        select(Membership)
        .where(
            Membership.tenant_id == access.tenant_id,
            Membership.active.is_(True),
            (Membership.store_id.is_(None) | (Membership.store_id == access.store_id)),
        )
        .order_by(Membership.name, Membership.id)
    ).all()
    subjects = {}
    for membership in memberships:
        subjects.setdefault(membership.subject, []).append(membership)
    modules = db.get(Tenant, access.tenant_id).modules
    return {
        subject: members[0].name
        for subject, members in subjects.items()
        if "crm:read"
        in effective_permissions(members, access.tenant_id, access.store_id, modules)
    }


def source_context(db, access, requested=None):
    store = db.get(Store, access.store_id)
    connections = sources(db, access)
    by_id = {connection.id: connection for connection in connections}
    primary = store.settings.get("bi_primary_connection")
    if requested and requested not in by_id:
        raise HTTPException(404, "Origem ERP não encontrada nesta loja")
    source = by_id.get(requested or primary)
    if not source and len(connections) == 1:
        source = connections[0]
    if not source and connections:
        raise HTTPException(409, "Selecione a origem principal de gestão para o CRM")
    return store, source


def phone_number(value):
    if not isinstance(value, str) or not re.fullmatch(r"[+0-9 .()\-]{8,30}", value):
        return None
    digits = re.sub(r"\D", "", value)
    return digits if re.fullmatch(r"[1-9]\d{7,14}", digits) else None


def phones(attributes):
    result = set()
    for item in attributes.get("phones") or []:
        if isinstance(item, dict):
            if item.get("ddi"):
                value = "".join(
                    str(item.get(key) or "") for key in ("ddi", "ddd", "numero")
                )
            else:
                value = item.get("numero")
                if not isinstance(value, str) or not value.lstrip().startswith("+"):
                    continue
        elif isinstance(item, str) and item.lstrip().startswith("+"):
            value = item
        else:
            continue
        parsed = phone_number(value)
        if parsed:
            result.add(parsed)
    return sorted(result)


def phone_owners(db, access, source, candidates):
    if not source or not candidates:
        return {}
    result = db.execute(
        text(
            "SELECT phone, owners FROM crm_phone_owners(:source, CAST(:phones AS text[]))"
        ),
        {"source": source.id, "phones": sorted(candidates)},
    )
    return {phone: count for phone, count in result}


def purchase_query():
    return """
    SELECT d.id, s.external_id, d.party_external_id, d.business_date, d.total, d.discount,
           d.references->'seller'->>'external_id' AS seller
    FROM erp_documents d JOIN erp_source_records s ON s.id=d.id AND s.mapping_error IS NULL
      AND s.tenant_id=:tenant AND s.store_id=:store AND s.connection_id=:source AND s.resource='sales_orders'
    WHERE d.tenant_id=:tenant AND d.store_id=:store AND d.connection_id=:source
      AND d.kind='sales_order' AND d.status<>'canceled' AND d.total>0
      AND d.currency='BRL' AND d.business_date<=:today
      AND d.party_external_id IS NOT NULL AND d.party_external_id<>''
    """


DIRECTORY_SCOPE = """
    tenant_id=:tenant AND store_id=:store AND connection_id=:source
    AND btrim(name)<>'' AND name NOT ILIKE '%divers%'
    AND coalesce(attributes->>'deleted','false')<>'true'
"""

# Build the normal portfolio from sales and explicit assignments. Most ERP
# directory entries have never purchased in this store.
DIRECTORY_BY_EVIDENCE = (
    """
SELECT p.*
FROM (
    SELECT party_external_id AS external_id FROM latest
    UNION SELECT external_id FROM owners
    ORDER BY external_id
) keys
CROSS JOIN LATERAL (
    SELECT p.id, p.external_id, p.name FROM crm_visible_customers p
    WHERE p.external_id=keys.external_id AND """
    + DIRECTORY_SCOPE
    + """ AND (:search='' OR strpos(lower(p.name),lower(:search))>0) LIMIT 1
) p
"""
)

# The plan ranks scoped IDs first. A separate bounded lookup resolves the
# contact card only for candidates whose salesperson still has work.
PLAN_PARTY_IDENTITIES = """
SELECT p.id, p.external_id
FROM (
    SELECT party_external_id AS external_id FROM latest
    UNION SELECT external_id FROM owners
    ORDER BY external_id
) keys
CROSS JOIN LATERAL (
    SELECT id, external_id FROM erp_party_sources
    WHERE external_id=keys.external_id AND tenant_id=:tenant AND store_id=:store
      AND connection_id=:source AND mapping_error IS NULL
    LIMIT 1
) p
"""

DIRECTORY_BY_ID = (
    """
SELECT id, external_id, name, attributes, tax_id, EXISTS (
    SELECT 1 FROM jsonb_array_elements(CASE WHEN jsonb_typeof(roles)='array'
        THEN roles ELSE '[]'::jsonb END) AS role
    WHERE lower(coalesce(role->>'nome', role#>>'{}')) IN ('cliente','clientes')
) AS customer_role FROM crm_visible_customers
WHERE """
    + DIRECTORY_SCOPE
    + """ AND id=:customer_id
"""
)

PORTFOLIO_SCOPE = """
    owners AS MATERIALIZED (
        SELECT substr(source_id,length(:source)+2) AS external_id, data->>'subject' AS subject
        FROM records WHERE tenant_id=:tenant AND store_id=:store AND kind='crm_assignment'
          AND starts_with(source_id,:source||':')
    ),
    {target_directory}
    purchases AS MATERIALIZED (
        SELECT d.id, d.party_external_id, d.business_date {purchase_amount},
               d.references->'seller'->>'external_id' AS seller
        FROM erp_documents d
        JOIN erp_source_records s ON s.id=d.id AND s.mapping_error IS NULL
          AND s.tenant_id=:tenant AND s.store_id=:store AND s.connection_id=:source AND s.resource='sales_orders'
        WHERE d.tenant_id=:tenant AND d.store_id=:store AND d.connection_id=:source
          AND d.kind='sales_order' AND d.status<>'canceled' AND d.total>0
          AND d.currency='BRL' AND d.business_date<=:today
          AND d.party_external_id IS NOT NULL AND d.party_external_id<>''
          {purchase_scope}
    ),
    {purchase_days}
    latest AS (
        SELECT DISTINCT ON (party_external_id) party_external_id, seller
        FROM {owner_sales} ORDER BY party_external_id, business_date DESC{owner_tie}
    ),
    {directory}
    ownership AS (
        SELECT p.*,
            CASE WHEN owner.external_id IS NOT NULL THEN
                CASE WHEN owner.subject=ANY(:team) THEN owner.subject END
            WHEN link.data->>'subject'=ANY(:team) THEN link.data->>'subject' END AS assignee
        FROM directory p
        LEFT JOIN latest ON latest.party_external_id=p.external_id
        LEFT JOIN owners owner ON owner.external_id=p.external_id
        LEFT JOIN records link ON link.tenant_id=:tenant AND link.store_id=:store
          AND link.kind='erp_identity_link' AND link.source_id=:source||':sellers:'||latest.seller
          AND link.data->>'resource'='sellers' AND link.data->>'connection_id'=:source
          AND link.data->>'external_id'=latest.seller
    ),
    assignment AS MATERIALIZED (
        SELECT * FROM ownership
        WHERE (:assignee='' OR assignee=:assignee OR (:assignee='unassigned' AND assignee IS NULL))
          {assignment_scope}
    )
"""

PLAN_PURCHASE_DAYS = """
    purchase_days AS MATERIALIZED (
        SELECT DISTINCT ON (party_external_id,business_date) party_external_id,business_date,seller
        FROM purchases ORDER BY party_external_id,business_date DESC,id DESC
    ),
"""

PLAN_PURCHASE_STATS = """
    , gaps AS (
        SELECT party_external_id,business_date,business_date-lead(business_date) OVER (
            PARTITION BY party_external_id ORDER BY business_date DESC) AS gap
        FROM purchase_days
    ), stats AS MATERIALIZED (
        SELECT party_external_id, max(business_date) AS last_purchase, count(*) AS visits,
            percentile_cont(0.5) WITHIN GROUP (ORDER BY gap) AS interval_days
        FROM gaps GROUP BY 1
    ), filtered AS (
        SELECT assignment.*,coalesce(stats.visits,0) AS visits,stats.interval_days,
            cast(:today AS date)-stats.last_purchase AS recency_days
        FROM assignment LEFT JOIN stats ON stats.party_external_id=assignment.external_id
    )
"""

SUMMARY_SQL = """
    , visits AS (
        SELECT p.party_external_id, count(DISTINCT p.business_date) AS visits
        FROM purchases p
        WHERE p.business_date<=:end GROUP BY 1
    ), segments AS (
        SELECT CASE WHEN visits.visits IS NULL THEN 'unknown' WHEN visits.visits=1 THEN 'single'
                    ELSE 'repeat' END AS segment
        FROM assignment LEFT JOIN visits ON visits.party_external_id=assignment.external_id
    )
    SELECT segment, count(*) AS customers FROM segments
    WHERE (:segment='all' OR segment=:segment) GROUP BY segment ORDER BY segment
"""

PORTFOLIO_STATS = """
    , days AS (
        SELECT p.party_external_id, p.business_date, count(*) AS orders, sum(p.total) AS spend
        FROM purchases p
        WHERE p.business_date<=:end GROUP BY 1,2
    ), gaps AS (
        SELECT *, business_date-lag(business_date) OVER (
            PARTITION BY party_external_id ORDER BY business_date) AS gap FROM days
    ), stats AS MATERIALIZED (
        SELECT party_external_id, min(business_date) AS first_purchase, max(business_date) AS last_purchase,
               count(*) AS visits, percentile_cont(0.5) WITHIN GROUP (ORDER BY gap) AS interval_days,
               count(*) FILTER (WHERE business_date>=:start) AS period_visits,
               coalesce(sum(orders) FILTER (WHERE business_date>=:start),0)::int AS orders,
               sum(spend) FILTER (WHERE business_date>=:start) AS spend
        FROM gaps GROUP BY 1
    ), filtered AS (
        SELECT assignment.*, stats.first_purchase, stats.last_purchase,
               coalesce(stats.visits,0) AS visits, stats.interval_days,
               coalesce(stats.period_visits,0) AS period_visits, coalesce(stats.orders,0) AS orders,
               stats.spend, cast(:end AS date)-stats.last_purchase AS recency_days,
               CASE WHEN stats.visits IS NULL THEN 'unknown' WHEN stats.visits=1 THEN 'single'
                    ELSE 'repeat' END AS segment
        FROM assignment LEFT JOIN stats ON stats.party_external_id=assignment.external_id
    )
"""

MAP_SORTS = {
    "name": "name",
    "assignee_name": "assignee_name",
    "period_visits": "period_visits",
    "last_purchase": "last_purchase",
    "recency_days": "recency_days",
    "interval_days": "interval_days",
    "spend": "spend",
}


def portfolio_scope(*, selected=False, plan=False):
    if selected:
        return "WITH " + PORTFOLIO_SCOPE.format(
            purchase_amount=", d.total",
            purchase_days="",
            owner_sales="purchases",
            owner_tie=",id DESC",
            target_directory="directory AS MATERIALIZED (" + DIRECTORY_BY_ID + "),",
            purchase_scope="AND d.party_external_id IN (SELECT external_id FROM directory)",
            directory="",
            assignment_scope="",
        )
    return "WITH " + PORTFOLIO_SCOPE.format(
        purchase_amount="" if plan else ", d.total",
        purchase_days=PLAN_PURCHASE_DAYS if plan else "",
        owner_sales="purchase_days" if plan else "purchases",
        owner_tie="" if plan else ",id DESC",
        target_directory="",
        purchase_scope="",
        directory="directory AS MATERIALIZED ("
        + (PLAN_PARTY_IDENTITIES if plan else DIRECTORY_BY_EVIDENCE)
        + "),",
        assignment_scope="AND assignee=ANY(:team)" if plan else "",
    )


def bind_scope(access, source):
    return {"tenant": access.tenant_id, "store": access.store_id, "source": source.id}


def portfolio(
    db,
    access,
    source,
    start,
    end,
    today,
    *,
    customer_id="",
    assignee="",
    search="",
    segment="all",
    offset=0,
    limit=50,
    sort="last_purchase",
    direction="desc",
    include_summary=True,
    active_team=None,
    context_only=False,
):
    if not source:
        return [], []
    # This interactive query reuses staged sets. Compiling the expanded ERP
    # views for each page costs more than executing their indexed scans.
    db.execute(text("SET LOCAL jit=off"))
    active_team = team(db, access) if active_team is None else active_team
    if access.own_only:
        assignee = access.subject
    params = dict(
        bind_scope(access, source),
        start=start,
        end=end,
        today=today,
        customer_id=customer_id,
        team=list(active_team),
        team_names=list(active_team.values()),
        assignee=assignee,
        search=search,
        segment=segment,
        offset=offset,
        limit=limit,
    )
    scope = portfolio_scope(selected=bool(customer_id))
    if limit == 0:
        return [], db.execute(text(scope + SUMMARY_SQL), params).mappings().all()
    if customer_id:
        stats = "" if context_only else PORTFOLIO_STATS
        table = "assignment" if context_only else "filtered"
        query = (
            scope
            + stats
            + f"""
            SELECT f.* FROM {table} f
            WHERE EXISTS(SELECT 1 FROM latest WHERE party_external_id=f.external_id)
                  OR EXISTS(SELECT 1 FROM owners WHERE external_id=f.external_id)
                  OR f.customer_role
        """
        )
    else:
        order = MAP_SORTS[sort] + (" ASC" if direction == "asc" else " DESC")
        page = f"""
            SELECT filtered.*, names.name AS assignee_name
            FROM filtered LEFT JOIN unnest(CAST(:team AS text[]), CAST(:team_names AS text[]))
                AS names(subject,name) ON names.subject=filtered.assignee
            WHERE (:segment='all' OR segment=:segment)
            ORDER BY {order} NULLS LAST, filtered.name,id
            LIMIT :limit OFFSET :offset
        """
        query = scope + PORTFOLIO_STATS
        if include_summary:
            result = (
                db.execute(
                    text(
                        query
                        + f""", page AS ({page}),
                counts AS (
                    SELECT segment,count(*) AS customers FROM filtered
                    WHERE (:segment='all' OR segment=:segment) GROUP BY segment
                )
                SELECT (SELECT jsonb_agg(to_jsonb(page) ORDER BY {order} NULLS LAST,name,id) FROM page) AS items,
                       (SELECT jsonb_agg(to_jsonb(counts) ORDER BY segment) FROM counts) AS chart
            """
                    ),
                    params,
                )
                .mappings()
                .one()
            )
            return result["items"] or [], result["chart"] or []
        query += page
    result = db.execute(text(query), params).mappings().all()
    return [dict(row) for row in result], []


def customer(
    db, access, source, customer_id, today, start=None, end=None, *, context_only=True
):
    rows, _ = portfolio(
        db,
        access,
        source,
        start or today - timedelta(days=364),
        end or today,
        today,
        customer_id=customer_id,
        context_only=context_only,
    )
    if not rows:
        raise HTTPException(404, "Cliente fora da carteira autorizada")
    return rows[0]


def public_customer(row, active_team):
    return {
        key: value
        for key, value in row.items()
        if key not in {"attributes", "external_id", "tax_id", "customer_role"}
    } | {"assignee_name": active_team.get(row["assignee"])}


def observed_traits(variants, classifications):
    result = {}
    for key, value in list((variants or {}).items()) + [
        (item.get("scheme"), item.get("name"))
        for item in classifications or []
        if isinstance(item, dict)
    ]:
        if (
            isinstance(key, str)
            and isinstance(value, (str, int))
            and str(value).strip()
        ):
            result.setdefault(key.strip().upper(), str(value).strip())
    return result


def purchase_details(db, access, source, row, start, end):
    return [
        dict(value)
        for value in db.execute(
            text(
                """
        SELECT purchased.id AS order_id, purchased.business_date AS day,
               coalesce(nullif(l.description,''),nullif(p.name,'')) AS description,
               l.quantity, l.total, l.discount,
               coalesce(p.variant_attributes,'{}') AS variants,
               coalesce(p.classifications,'[]') AS classifications,
               p.offering_type
        FROM ("""
                + purchase_query()
                + """) purchased
        JOIN erp_document_lines l ON l.document_id=purchased.id AND l.tenant_id=:tenant
            AND l.store_id=:store AND l.connection_id=:source AND l.quantity>0
        LEFT JOIN erp_source_records src ON src.connection_id=:source AND src.tenant_id=:tenant
            AND src.store_id=:store AND src.external_id=l.product_external_id AND src.mapping_error IS NULL
            AND src.resource=coalesce(l.references->'product'->>'resource','products')
        LEFT JOIN erp_products p ON p.id=src.id AND p.connection_id=:source
        WHERE purchased.party_external_id=:party AND purchased.business_date>=:start
        ORDER BY purchased.business_date DESC,l.id LIMIT 501
    """
            ),
            dict(
                bind_scope(access, source),
                party=row["external_id"],
                start=start,
                today=end,
            ),
        ).mappings()
    ]


@router.get("/customers")
def customers(
    store_id: str,
    response: Response,
    start: date | None = None,
    end: date | None = None,
    assignee: str = Query("", max_length=200),
    search: str = Query("", max_length=100),
    segment: str = Query("all", pattern="^(all|unknown|single|repeat)$"),
    offset: int = Query(0, ge=0, le=100000),
    limit: int = Query(50, ge=1, le=50),
    sort: Literal[
        "name",
        "assignee_name",
        "period_visits",
        "last_purchase",
        "recency_days",
        "interval_days",
        "spend",
    ] = "last_purchase",
    direction: Literal["asc", "desc"] = "desc",
    include_summary: bool = True,
    summary_only: bool = False,
    claims=Depends(identity),
):
    access = crm_access(claims, store_id)
    private(response)
    with tenant_session(access) as db:
        store, source = source_context(db, access)
        today = now().astimezone(ZoneInfo(store.timezone)).date()
        start, end = period(start, end, today)
        active_team = team(db, access)
        items, chart = portfolio(
            db,
            access,
            source,
            start,
            end,
            today,
            assignee=assignee,
            search=search.strip(),
            segment=segment,
            offset=offset,
            limit=0 if summary_only else limit + 1,
            sort=sort,
            direction=direction,
            include_summary=include_summary or summary_only,
            active_team=active_team,
        )
        return {
            "start": start,
            "end": end,
            "clock": today,
            "currency": "BRL",
            "source": source.provider if source else None,
            "synced_at": source.last_sync if source else None,
            "items": [public_customer(row, active_team) for row in items[:limit]],
            "chart": chart,
            "total": sum(row["customers"] for row in chart)
            if include_summary or summary_only
            else None,
            "more": len(items) > limit and offset + limit <= 100000,
        }


def period(start, end, today):
    end = end or today
    start = start or end - timedelta(days=364)
    if not start <= end <= today or end - start > timedelta(days=730):
        raise HTTPException(422, "Selecione um período passado de até dois anos")
    return start, end


@router.get("/customers/{customer_id}")
def customer_detail(
    store_id: str,
    customer_id: str,
    response: Response,
    start: date | None = None,
    end: date | None = None,
    claims=Depends(identity),
):
    access = crm_access(claims, store_id)
    private(response)
    with tenant_session(access) as db:
        store, source = source_context(db, access)
        today = now().astimezone(ZoneInfo(store.timezone)).date()
        start, end = period(start, end, today)
        row = customer(
            db, access, source, customer_id, today, start, end, context_only=False
        )
        args = dict(
            bind_scope(access, source), party=row["external_id"], start=start, today=end
        )
        purchase_meta = purchase_summary(db, args, row["spend"])
        for key in ("discount", "discount_records"):
            row[key] = purchase_meta.pop(key)
        timeline = purchase_timeline(db, args, 0, TIMELINE_PAGE_SIZE)
        legacy = legacy_state(db, access, source, row)
        action = record(db, access, "crm_action", row["id"])
        from .crm_models import Message
        from .crm_plan import opt_out_query, phone_key
        from sqlalchemy import or_

        contact_phones = phones(row["attributes"])
        inbound_opt_out = db.execute(
            opt_out_query(access)
            .where(
                or_(
                    Message.dedupe_key.in_(
                        [phone_key(phone) for phone in contact_phones]
                    ),
                    (Message.store_id == store_id) & (Message.customer_id == row["id"]),
                )
            )
            .limit(1)
        ).first()
        birth_date = row["attributes"].get("birth_date")
        behavior = catalog_rules(db, store)
        return {
            "customer": public_customer(row, team(db, access)),
            "start": start,
            "end": end,
            "phones": contact_phones,
            "opt_out": bool(
                inbound_opt_out
                or legacy.get("opt_out")
                or (action and action.data.get("opt_out"))
            ),
            "consent": row["attributes"].get("whatsapp_consent") is True,
            **timeline,
            "traits": purchase_traits(db, args, behavior.customer_traits),
            "trait_labels": {key: trait.label for key, trait in behavior.customer_traits.items()},
            **purchase_meta,
            "erp_birth_date": birth_date[:10] if isinstance(birth_date, str) else None,
        }


PURCHASE_DOCUMENTS = (
    """
    WITH returns AS (
        SELECT d.id, d.business_date AS day, abs(d.total) AS amount
        FROM erp_documents d
        JOIN erp_source_records src ON src.id=d.id AND src.mapping_error IS NULL
        LEFT JOIN erp_source_records linked ON linked.connection_id=:source
           AND linked.tenant_id=:tenant AND linked.store_id=:store AND linked.resource='sales_orders'
           AND linked.external_id=d.references->'sales_order'->>'external_id' AND linked.mapping_error IS NULL
        LEFT JOIN erp_documents purchase ON purchase.id=linked.id AND purchase.connection_id=:source
           AND purchase.tenant_id=:tenant AND purchase.store_id=:store
           AND purchase.kind='sales_order' AND purchase.status<>'canceled' AND purchase.total>0
           AND purchase.currency='BRL' AND purchase.business_date<=:today
           AND nullif(purchase.party_external_id,'') IS NOT NULL
        WHERE d.tenant_id=:tenant AND d.store_id=:store AND d.connection_id=:source
          AND d.kind='sales_return' AND src.resource='sales_returns'
          AND d.status<>'canceled' AND d.currency='BRL' AND d.business_date BETWEEN :start AND :today
          AND (d.party_external_id=:party OR
               ((d.party_external_id IS NULL OR d.party_external_id='') AND purchase.party_external_id=:party))
          AND (purchase.party_external_id IS NULL OR purchase.party_external_id=:party)
    ), documents AS (
        SELECT id, business_date AS day, 'sale' AS kind, total AS amount, discount
        FROM ("""
    + purchase_query()
    + """
          AND d.party_external_id=:party AND d.business_date>=:start) sales
        UNION ALL SELECT id, day, 'return', amount, NULL FROM returns
    )
"""
)

PURCHASE_LINES = """
    LEFT JOIN erp_source_records src ON src.connection_id=:source AND src.tenant_id=:tenant
        AND src.store_id=:store AND src.external_id=l.product_external_id AND src.mapping_error IS NULL
        AND src.resource=coalesce(l.references->'product'->>'resource','products')
    LEFT JOIN erp_products p ON p.id=src.id AND p.connection_id=:source
"""

TIMELINE_PAGE_SIZE = 20
PURCHASE_LINE_LIMIT = 25


def purchase_summary(db, arguments, spend):
    result = (
        db.execute(
            text(
                PURCHASE_DOCUMENTS
                + """
        , discounts AS (
            SELECT l.document_id, sum(l.discount) AS discount
            FROM erp_document_lines l JOIN documents d ON d.id=l.document_id AND d.kind='sale'
            WHERE l.tenant_id=:tenant AND l.store_id=:store AND l.connection_id=:source AND l.quantity>0
            GROUP BY l.document_id
        )
        SELECT count(*) AS timeline_total, sum(amount) FILTER (WHERE kind='return') AS returned,
            count(*) FILTER (WHERE kind='return') AS return_count,
            count(*) FILTER (WHERE kind='return' AND amount IS NULL) AS unknown_returns,
            sum(coalesce(discounts.discount,documents.discount)) AS discount,
            count(coalesce(discounts.discount,documents.discount)) AS discount_records
        FROM documents LEFT JOIN discounts ON discounts.document_id=documents.id
    """
            ),
            arguments,
        )
        .mappings()
        .one()
    )
    returned = result["returned"]
    return dict(result) | {
        "net_spend": (spend or 0) - (returned or 0)
        if (spend is not None or returned is not None) and not result["unknown_returns"]
        else None,
    }


def purchase_traits(db, arguments, dimensions):
    if not dimensions:
        return {}
    rows = db.execute(
        text(
            """
        WITH line_traits AS (
            SELECT l.quantity, attributes.values
            FROM erp_documents d
            JOIN erp_source_records purchase ON purchase.id=d.id AND purchase.mapping_error IS NULL
              AND purchase.tenant_id=:tenant AND purchase.store_id=:store
              AND purchase.connection_id=:source AND purchase.resource='sales_orders'
            JOIN erp_document_lines l ON l.tenant_id=:tenant AND l.store_id=:store
                AND l.connection_id=:source AND l.document_id=d.id AND l.quantity>0
            """
            + PURCHASE_LINES
            + """
            CROSS JOIN LATERAL (
                SELECT jsonb_object_agg(key,value) AS values FROM (
                    SELECT DISTINCT ON (key) key, value FROM (
                        SELECT 'variant:' || upper(btrim(key)) AS key, btrim(value #>> '{}') AS value, 0 AS precedence, 0 AS sequence
                        FROM jsonb_each(CASE WHEN jsonb_typeof(p.variant_attributes)='object'
                            THEN p.variant_attributes ELSE '{}'::jsonb END)
                        WHERE jsonb_typeof(value) IN ('string','number')
                        UNION ALL
                        SELECT 'classification:' || upper(btrim(item->>'scheme')),btrim(item->>'name'),1,position
                        FROM jsonb_array_elements(CASE WHEN jsonb_typeof(p.classifications)='array'
                            THEN p.classifications ELSE '[]'::jsonb END) WITH ORDINALITY c(item,position)
                        WHERE jsonb_typeof(item->'scheme')='string'
                            AND jsonb_typeof(item->'name') IN ('string','number')
                    ) raw
                    WHERE key IS NOT NULL AND value<>'' ORDER BY key,precedence,sequence
                ) cleaned
            ) attributes
            WHERE d.tenant_id=:tenant AND d.store_id=:store AND d.connection_id=:source
              AND d.party_external_id=:party AND d.kind='sales_order' AND d.status<>'canceled'
              AND d.total>0 AND d.currency='BRL' AND d.business_date BETWEEN :start AND :today
        ), totals AS (
            SELECT dimension, concat_ws(' · ', main.label, detail.label) AS label,
              sum(quantity) AS units
            FROM line_traits
            CROSS JOIN jsonb_to_recordset(CAST(:dimensions AS jsonb))
                AS d(dimension text, fields text[], detail_fields text[])
            CROSS JOIN LATERAL (
                SELECT values->>key AS label FROM unnest(d.fields) WITH ORDINALITY f(key, n)
                WHERE values ? key ORDER BY n LIMIT 1
            ) main
            LEFT JOIN LATERAL (
                SELECT values->>key AS label FROM unnest(d.detail_fields) WITH ORDINALITY f(key, n)
                WHERE values ? key ORDER BY n LIMIT 1
            ) detail ON true
            GROUP BY dimension, concat_ws(' · ', main.label, detail.label)
        ), ranked AS (
            SELECT *, row_number() OVER (PARTITION BY dimension ORDER BY units DESC,label) AS rank FROM totals
        )
        SELECT dimension, label, units FROM ranked WHERE rank<=5 ORDER BY dimension,rank
    """
        ),
        {
            **arguments,
            "dimensions": json.dumps([
                {"dimension": key, "fields": spec.fields, "detail_fields": spec.detail_fields}
                for key, spec in dimensions.items()
            ]),
        },
    )
    traits = defaultdict(list)
    for dimension, label, units in rows:
        traits[dimension].append({"label": label, "units": units})
    return dict(traits)


def purchase_lines(db, arguments, ids, offset=0):
    by_order = defaultdict(list)
    if ids:
        rows = db.execute(
            text(
                """
            SELECT orders.id AS order_id,
                coalesce(nullif(l.description,''),nullif(p.name,'')) AS description,
                l.quantity, l.total, l.discount, p.offering_type,
                p.variant_attributes AS variants, p.classifications
            FROM unnest(CAST(:ids AS text[])) orders(id)
            CROSS JOIN LATERAL (
                SELECT * FROM erp_document_lines
                WHERE document_id=orders.id AND tenant_id=:tenant AND store_id=:store
                  AND connection_id=:source AND quantity>0 ORDER BY id LIMIT :line_probe OFFSET :line_offset
            ) l """
                + PURCHASE_LINES
                + """ ORDER BY orders.id,l.id
        """
            ),
            arguments
            | {
                "ids": ids,
                "line_probe": PURCHASE_LINE_LIMIT + 1,
                "line_offset": offset,
            },
        ).mappings()
        for line in rows:
            by_order[line["order_id"]].append(
                {
                    key: line[key]
                    for key in (
                        "description",
                        "quantity",
                        "total",
                        "discount",
                        "offering_type",
                    )
                }
                | {"traits": observed_traits(line["variants"], line["classifications"])}
            )
    return by_order


def purchase_timeline(db, arguments, offset, limit):
    page = (
        db.execute(
            text(
                PURCHASE_DOCUMENTS
                + """
        SELECT * FROM documents ORDER BY day DESC,id LIMIT :probe OFFSET :offset
    """
            ),
            arguments | {"probe": limit + 1, "offset": offset},
        )
        .mappings()
        .all()
    )
    sale_ids = [item["id"] for item in page[:limit] if item["kind"] == "sale"]
    discounts = (
        dict(
            db.execute(
                text("""
        SELECT document_id,sum(discount) FROM erp_document_lines
        WHERE tenant_id=:tenant AND store_id=:store AND connection_id=:source AND quantity>0
          AND document_id=ANY(:ids) AND discount IS NOT NULL GROUP BY document_id
    """),
                arguments | {"ids": sale_ids},
            ).all()
        )
        if sale_ids
        else {}
    )
    by_order = purchase_lines(db, arguments, sale_ids)
    timeline = []
    for item in page[:limit]:
        discount, amount = discounts.get(item["id"], item["discount"]), item["amount"]
        lines = by_order[item["id"]]
        timeline.append(
            dict(item)
            | {
                "discount": discount,
                "discount_rate": discount / (amount + discount)
                if amount is not None and discount is not None and amount + discount > 0
                else None,
                "lines": lines[:PURCHASE_LINE_LIMIT],
                "lines_more": len(lines) > PURCHASE_LINE_LIMIT,
            }
        )
    return {
        "timeline": timeline,
        "timeline_more": len(page) > limit and offset + limit <= 100000,
    }


@router.get("/customers/{customer_id}/purchases")
def customer_purchases(
    store_id: str,
    customer_id: str,
    response: Response,
    start: date | None = None,
    end: date | None = None,
    offset: int = Query(0, ge=0, le=100000),
    limit: int = Query(TIMELINE_PAGE_SIZE, ge=1, le=TIMELINE_PAGE_SIZE),
    claims=Depends(identity),
):
    access = crm_access(claims, store_id)
    private(response)
    with tenant_session(access) as db:
        store, source = source_context(db, access)
        today = now().astimezone(ZoneInfo(store.timezone)).date()
        start, end = period(start, end, today)
        row = customer(db, access, source, customer_id, today, start, end)
        args = dict(
            bind_scope(access, source), party=row["external_id"], start=start, today=end
        )
        return purchase_timeline(db, args, offset, limit)


@router.get("/customers/{customer_id}/purchases/{purchase_id}/lines")
def customer_purchase_lines(
    store_id: str,
    customer_id: str,
    purchase_id: str,
    response: Response,
    start: date | None = None,
    end: date | None = None,
    offset: int = Query(0, ge=0, le=100000),
    claims=Depends(identity),
):
    access = crm_access(claims, store_id)
    private(response)
    with tenant_session(access) as db:
        store, source = source_context(db, access)
        today = now().astimezone(ZoneInfo(store.timezone)).date()
        start, end = period(start, end, today)
        row = customer(db, access, source, customer_id, today)
        args = dict(
            bind_scope(access, source),
            party=row["external_id"],
            start=start,
            today=end,
            id=purchase_id,
        )
        found = db.scalar(
            text(
                "SELECT id FROM ("
                + purchase_query()
                + """
            AND d.id=:id AND d.party_external_id=:party AND d.business_date>=:start) purchase
        """
            ),
            args,
        )
        if not found:
            raise HTTPException(404, "Compra fora do perfil autorizado")
        lines = purchase_lines(db, args, [purchase_id], offset)[purchase_id]
        return {
            "lines": lines[:PURCHASE_LINE_LIMIT],
            "lines_more": len(lines) > PURCHASE_LINE_LIMIT
            and offset + PURCHASE_LINE_LIMIT <= 100000,
        }


def legacy_state(db, access, source, row):
    state = record(
        db, access, "crm_customer_state", f"{source.id}:{row['external_id']}"
    )
    return state.data if state else {}


class Assignment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    assignee: str | None = Field(default=None, max_length=200)


@router.put("/customers/{customer_id}/assignment")
def assign_customer(
    store_id: str, customer_id: str, value: Assignment, claims=Depends(identity)
):
    access = crm_access(claims, store_id, manage=True)
    with tenant_session(access, write=True) as db:
        lock_store(db, access)
        store, source = source_context(db, access)
        active = team(db, access)
        if value.assignee is not None and value.assignee not in active:
            raise HTTPException(422, "Responsável sem acesso ativo ao CRM nesta loja")
        row = customer(
            db,
            access,
            source,
            customer_id,
            now().astimezone(ZoneInfo(store.timezone)).date(),
        )
        from .crm_models import Conversation

        save_record(
            db,
            access,
            "crm_assignment",
            f"{source.id}:{row['external_id']}",
            {"subject": value.assignee},
        )
        # All channels follow the same portfolio assignee.
        db.execute(
            update(Conversation)
            .where(
                Conversation.tenant_id == access.tenant_id,
                Conversation.store_id == store_id,
                Conversation.customer_id == customer_id,
            )
            .values(assignee=value.assignee)
        )
        audit(
            db,
            access,
            "crm.customer_assigned",
            {"customer_id": customer_id, "assignee": value.assignee},
        )
    return {"ok": True}
