"""Public BFF: resolve live scope before contacting the private analytical service."""

from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from functools import lru_cache
import os
import re

import httpx
from pydantic import BaseModel, ConfigDict, Field
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import select, func

from ..auth import identity, store_access, authorize
from ..catalog_configuration import catalog_rules
from ..db import Connection, Membership, Record, Store, tenant_session, engine
from .catalog import available_topics
from .contracts import ReportRequest, Topic


@lru_cache
def analytics_client():
    return httpx.Client(
        timeout=httpx.Timeout(15, connect=2),
        limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        trust_env=False,
        follow_redirects=False,
    )


@asynccontextmanager
async def lifespan(router):
    yield
    if analytics_client.cache_info().currsize:
        analytics_client().close()
        analytics_client.cache_clear()


router = APIRouter(prefix="/api/v1/stores/{store_id}/bi", lifespan=lifespan)


def private(response):
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Vary"] = "Authorization"


def sources(db, access):
    return db.scalars(
        select(Connection)
        .where(
            Connection.tenant_id == access.tenant_id,
            Connection.store_id == access.store_id,
            Connection.branch_id != "",
        )
        .order_by(Connection.id)
    ).all()


def authorized_stores(db, access):
    memberships = db.scalars(
        select(Membership).where(
            Membership.subject == access.subject,
            Membership.tenant_id == access.tenant_id,
            Membership.active.is_(True),
        )
    ).all()
    query = select(Store).where(Store.tenant_id == access.tenant_id)
    if not any(member.store_id is None for member in memberships):
        query = query.where(Store.id.in_([member.store_id for member in memberships]))
    return db.scalars(query.order_by(Store.name, Store.id).limit(51)).all()


@router.get("/catalog")
def catalog(store_id: str, response: Response, claims=Depends(identity)):
    access, grants = store_access(claims, store_id)
    topics = available_topics(grants)
    if not topics:
        raise HTTPException(403, "Sem acesso a visões de gestão")
    private(response)
    with tenant_session(access) as db:
        connections = sources(db, access)
        return {
            "primary_source": next(
                (
                    item.id
                    for item in connections
                    if item.id
                    == db.get(Store, store_id).settings.get("bi_primary_connection")
                ),
                None,
            ),
            "topics": [
                {
                    "id": "overview",
                    "label": "Visão geral",
                    "description": "Prioridades e resultados pertinentes ao seu acesso.",
                    "scope": "store",
                },
                *topics,
            ],
            "sources": [
                {
                    "id": connection.id,
                    "provider": connection.provider,
                    "name": connection.config.get("source", {}).get("branch_name")
                    or connection.config.get("source", {}).get("name")
                    or f"{connection.provider.capitalize()} — origem {index + 1}",
                    "status": connection.status,
                    "fixture": connection.config.get("fixture")
                    if connection.status == "fixture"
                    else None,
                }
                for index, connection in enumerate(connections)
            ],
            "capabilities": {
                "costs": "bi_cost:read" in grants,
                "margins": "bi_margin:read" in grants,
                "customer_identity": "bi_customer_identity:read" in grants,
                "store_sales": "bi_sales:read" in grants,
                "customer_write": "bi_customers:write" in grants
                and "bi_customer_identity:read" in grants,
                "portfolio": len(authorized_stores(db, access)) > 1,
            },
        }


@router.get("/bank-balances")
def bank_balances(store_id: str, response: Response, claims=Depends(identity)):
    from .bank_balances import latest_balances

    access = authorize(claims, store_id, "bi_cash:read")
    private(response)
    with tenant_session(access) as db:
        return {"feeds": latest_balances(db, access.tenant_id, store_id)}


class PrimarySource(BaseModel):
    model_config = ConfigDict(extra="forbid")
    connection_id: str = Field(min_length=1, max_length=200)


@router.put("/primary-source")
def primary_source(store_id: str, value: PrimarySource, claims=Depends(identity)):
    access = authorize(claims, store_id, "connections:write")
    with tenant_session(access, write=True) as db:
        from ..main import lock_store, audit

        store = lock_store(db, access)
        if not any(
            connection.id == value.connection_id for connection in sources(db, access)
        ):
            raise HTTPException(404, "Origem não encontrada nesta loja")
        store.settings = {
            **store.settings,
            "bi_primary_connection": value.connection_id,
        }
        audit(db, access, "bi.primary_source", {"connection_id": value.connection_id})
    return {"ok": True}


def fetch_report(request):
    key = os.getenv("INTERNAL_API_KEY", "")
    if not key:
        raise HTTPException(503, "Serviço analítico indisponível")
    try:
        response = analytics_client().post(
            os.getenv("ANALYTICS_URL", "http://localhost:8001").rstrip("/") + "/report",
            json=request.model_dump(mode="json"),
            headers={"X-Internal-Key": key},
        )
        if response.status_code == 422:
            raise HTTPException(422, "Parâmetros de consulta inválidos")
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError):
        raise HTTPException(
            503,
            "Serviço analítico indisponível; tente novamente",
            headers={"Retry-After": "5"},
        ) from None


def public_daily_hours(value):
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r"([0-9]{1,2}):00\s*(?:[-–—]|às)\s*([0-9]{1,2}):00", value.strip())
    if match:
        opens, closes = map(int, match.groups())
        if 0 <= opens < closes <= 24:
            return opens, closes
    return None


def report_request(access, grants, db, topic, connection_id=None, **filters):
    store_id = access.store_id
    allowed = [entry["id"] for entry in available_topics(grants)]
    connections = sources(db, access)
    if connection_id:
        source = next((item for item in connections if item.id == connection_id), None)
        if not source:
            raise HTTPException(404, "Origem não encontrada nesta loja")
    elif db.get(Store, store_id).settings.get("bi_primary_connection") in {
        item.id for item in connections
    }:
        source = next(
            item
            for item in connections
            if item.id == db.get(Store, store_id).settings["bi_primary_connection"]
        )
    elif len(connections) == 1:
        source = connections[0]
    elif len(connections) > 1:
        raise HTTPException(
            409, "Selecione a origem ERP para evitar duplicar os mesmos fatos"
        )
    else:
        source = None
    # Current identity links are authorization evidence, not cached analytical data.
    seller_ids = None
    if "bi_sales:read" not in grants and "bi_sales:self" in grants:
        links = db.scalars(
            select(Record).where(
                Record.tenant_id == access.tenant_id,
                Record.store_id == store_id,
                Record.kind == "erp_identity_link",
            )
        ).all()
        seller_ids = [
            str(link.data["external_id"])
            for link in links
            if source
            and link.data.get("connection_id") == source.id
            and link.data.get("resource") == "sellers"
            and link.data.get("subject") == access.subject
            and link.source_id
            == source.id + ":sellers:" + str(link.data.get("external_id"))
        ]
        if len(seller_ids) > 100:
            raise HTTPException(
                422, "Há vínculos demais para esta consulta; revise a configuração"
            )
    store = db.get(Store, store_id)
    configured_hours = store.settings.get("bi_trading_hours")
    hours = configured_hours or (0, 24)
    fixture = (
        source.config.get("fixture")
        if source
        and source.status == "fixture"
        and source.paused
        and not source.credentials
        and (
            os.getenv("FQ_ENV") == "preview"
            or str(engine.url.database).endswith("_test")
        )
        else None
    )
    live_contacts = []
    live_events = []
    contact_total = 0
    if topic == "customers" and source:
        if (
            filters.get("customer_view") == "history"
            and "bi_customer_identity:read" not in grants
        ):
            raise HTTPException(403, "Sem permissão para o histórico de relacionamento")
        from .crm import states_for_report, events_for_report

        live_contacts = states_for_report(db, access, source.id)
        contact_total = db.scalar(
            select(func.count())
            .select_from(Record)
            .where(
                Record.tenant_id == access.tenant_id,
                Record.store_id == store_id,
                Record.kind == "crm_contact",
                Record.data["connection_id"].as_string() == source.id,
                Record.data["void"].as_boolean().is_not(True),
            )
        )
        if filters.get("customer_view") in {"history", "results"}:
            live_events = events_for_report(
                db,
                access,
                source.id,
                filters["start"],
                filters["end"] + timedelta(days=30)
                if filters.get("customer_view") == "results"
                else filters["end"],
                filters.get("include_revisions", False),
            )
    return ReportRequest(
        reference_at=datetime.fromisoformat(fixture["as_of"]) if fixture else None,
        inventory_reference_date=(
            date.fromisoformat(fixture["inventory_observed_at"][:10])
            if fixture and fixture.get("inventory_observed_at")
            else None
        ),
        assignment_seed=store.settings.get(
            "bi_customer_assignment_seed", "franquiliza:" + store_id
        ),
        profile_dimensions=store.settings.get("bi_customer_profile_dimensions", []),
        live_contacts=live_contacts,
        live_events=live_events,
        contact_total=contact_total,
        open_hour=hours[0],
        close_hour=hours[1],
        attendance_hours=configured_hours or public_daily_hours(store.settings.get("hours")),
        attendance_schedule=store.settings.get("bi_attendance_schedule") or {},
        tenant_id=access.tenant_id,
        store_id=store_id,
        topic=topic,
        connection_id=source.id if source else None,
        reference_cost_currency="BRL"
        if source and source.provider == "varejonline"
        else None,
        forecast_calendar=catalog_rules(db, store).forecast_calendar
        if topic == "sales" and not filters.get("headlines_only")
        else {},
        source_connected=bool(
            fixture or (source and source.status == "connected" and not source.paused)
        ),
        allowed_topics=allowed,
        seller_ids=seller_ids,
        costs="bi_cost:read" in grants,
        margins="bi_margin:read" in grants,
        customer_identity="bi_customer_identity:read" in grants,
        store_sales="bi_sales:read" in grants,
        **filters,
    )


@router.get("/portfolio")
def portfolio(
    store_id: str,
    response: Response,
    start: date,
    end: date,
    currency: str = Query(default="BRL", pattern=r"^[A-Z]{3}$"),
    connection_id: str | None = Query(default=None, max_length=200),
    claims=Depends(identity),
):
    access, _ = store_access(claims, store_id)
    if end < start or (end - start).days > 366:
        raise HTTPException(422, "Período inválido (máximo 366 dias)")
    with tenant_session(access) as db:
        candidates = [(store.id, store.name) for store in authorized_stores(db, access)]
        timezone = db.get(Store, store_id).timezone
    if len(candidates) > 50:
        raise HTTPException(422, "A consolidação aceita até 50 lojas por consulta")
    entries = []
    for id, name in candidates:
        scope, grants = store_access(claims, id)
        allowed = [topic["id"] for topic in available_topics(grants)]
        if not allowed:
            continue
        try:
            with tenant_session(scope) as db:
                request = report_request(
                    scope,
                    grants,
                    db,
                    "overview",
                    connection_id if id == store_id else None,
                    start=start,
                    end=end,
                    currency=currency,
                    summary_only=True,
                )
        except HTTPException as error:
            if error.status_code != 409:
                raise
            request = None
        entries.append({"id": id, "name": name, "allowed": allowed, "request": request})
    if not entries:
        raise HTTPException(403, "Sem acesso a visões de gestão nesta rede")
    from .portfolio import consolidate

    result = consolidate(entries, fetch_report, start, end, currency, timezone)
    private(response)
    return result


@router.get("/headlines")
def headlines(
    store_id: str,
    response: Response,
    connection_id: str | None = Query(default=None, max_length=200),
    claims=Depends(identity),
):
    access, grants = store_access(claims, store_id)
    if not available_topics(grants):
        raise HTTPException(403, "Sem acesso a visões de gestão")
    with tenant_session(access) as db:
        # The analytical service determines the store's observation dates.
        request = report_request(
            access,
            grants,
            db,
            "overview",
            connection_id,
            start=date.today(),
            end=date.today(),
            headlines_only=True,
        )
    private(response)
    return fetch_report(request)


@router.get("/{topic}")
def dashboard(
    store_id: str,
    topic: Topic,
    response: Response,
    start: date,
    end: date,
    connection_id: str | None = Query(default=None, max_length=200),
    currency: str = Query(default="BRL", pattern=r"^[A-Z]{3}$"),
    search: str = Query(default="", max_length=100),
    facet: str = Query(default="", max_length=100),
    unit: str = Query(default="", max_length=50),
    horizon: int = Query(default=30, ge=7, le=90),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10000),
    include_revisions: bool = Query(default=False),
    customer_view: str = Query(
        default="all", pattern="^(queue|agenda|all|history|results)$"
    ),
    customer_channel: str = Query(
        default="all", pattern="^(all|whatsapp|email|phone)$"
    ),
    customer_seller: str = Query(default="", max_length=200),
    cooldown: int = Query(default=30, ge=0, le=180),
    contact_pause: int = Query(default=14, ge=1, le=180),
    claims=Depends(identity),
):
    access, grants = store_access(claims, store_id)
    topics = available_topics(grants)
    allowed = [item["id"] for item in topics]
    if not topics or (topic != "overview" and topic not in allowed):
        raise HTTPException(403, "Sem acesso a esta visão")
    if end < start or (end - start).days > 366:
        raise HTTPException(422, "Período inválido (máximo 366 dias)")
    with tenant_session(access) as db:
        request = report_request(
            access,
            grants,
            db,
            topic,
            connection_id,
            start=start,
            end=end,
            currency=currency,
            search=search,
            facet=facet,
            unit=unit,
            horizon=horizon,
            limit=limit,
            offset=offset,
            include_revisions=include_revisions,
            customer_view=customer_view,
            customer_channel=customer_channel,
            customer_seller=customer_seller,
            cooldown=cooldown,
            contact_pause=contact_pause,
        )
        timezone = db.get(Store, store_id).timezone
    # No PostgreSQL transaction is held during the analytical request.
    result = fetch_report(request)
    result["meta"]["timezone"] = timezone
    private(response)
    return result
