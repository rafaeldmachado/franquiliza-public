import asyncio
import json
import os
import re
from datetime import date, timedelta
from zoneinfo import ZoneInfo
from urllib.parse import urlencode
import httpx
from fastapi import FastAPI, Depends, HTTPException, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.responses import JSONResponse, StreamingResponse, RedirectResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select, text
from .trading_schedule import AttendanceSchedule
from .db import (
    Session,
    Tenant,
    Store,
    Membership,
    Record,
    Event,
    Connection,
    Job,
    now,
    uid,
    tenant_session,
)
from .auth import identity, authorize, effective_permissions
from .integrations.api import router as integration_router, ERPConfig
from .integrations.logging import install_redaction
from .integrations.webhooks import router as webhook_router
from .integrations.reporting import router as reporting_router
from .integrations.catalog import router as catalog_router
from .integrations.policies import brand_router as brand_policies_router
from .integrations.policies import router as policies_router
from .integrations.onboarding import router as onboarding_router
from .integrations.bank_api import router as bank_router
from .bi.api import router as bi_router
from .bi.crm import router as crm_router
from .crm_customers import router as customer_portfolio_router
from .crm_plan import router as crm_plan_router
from .crm_channels import router as crm_channels_router
from .crm_inbox import router as crm_inbox_router, webhooks as crm_webhook_router
from .crm_drafts import router as crm_drafts_router
from .crm_usage import router as crm_usage_router
from .integrations.bigdatacorp import router as bigdatacorp_router
from .operations import audit, lock_store, rows, wire
from .queue import router as queue_router
from .reconciliation.api import router as reconciliation_router
from .members import router as member_router
from .storefront_customers import router as storefront_customer_router
from .storefront import router as storefront_router
from .storefront_analytics import router as storefront_analytics_router
from .storefront_analytics_report import router as storefront_analytics_report_router
from .storefront_assets import router as storefront_assets_router
from .storefront_config import router as storefront_config_router
from .workforce import (
    Assignment,
    bounds,
    router as workforce_router,
    shift_rows,
    validate_assignment,
)
from .workforce_attendance import router as workforce_attendance_router
from .workforce_kiosk import router as workforce_kiosk_router
from .seasonal.api import router as seasonal_router

app = FastAPI(
    title="Franquiliza",
    version="0.1.0",
    openapi_url="/api/v1/openapi.json",
    docs_url="/api/v1/docs",
)

@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    path = request.url.path
    if "/crm/" in path or path.endswith("/integrations/bigdatacorp"):
        return JSONResponse(status_code=422, content={"detail": "Verifique os campos informados."})
    return await request_validation_exception_handler(request, exc)


app.include_router(integration_router)
app.include_router(webhook_router)
app.include_router(reporting_router)
app.include_router(catalog_router)
app.include_router(policies_router)
app.include_router(brand_policies_router)
app.include_router(onboarding_router)
app.include_router(bank_router)
app.include_router(bi_router)
app.include_router(crm_router)
app.include_router(customer_portfolio_router)
app.include_router(crm_plan_router)
app.include_router(crm_channels_router)
app.include_router(crm_inbox_router)
app.include_router(crm_webhook_router)
app.include_router(crm_drafts_router)
app.include_router(crm_usage_router)
app.include_router(bigdatacorp_router)
app.include_router(queue_router)
app.include_router(reconciliation_router)
app.include_router(member_router)
app.include_router(storefront_router)
app.include_router(storefront_customer_router)
app.include_router(storefront_analytics_router)
app.include_router(storefront_analytics_report_router)
app.include_router(storefront_assets_router)
app.include_router(storefront_config_router)
app.include_router(workforce_router)
app.include_router(workforce_attendance_router)
app.include_router(workforce_kiosk_router)
app.include_router(seasonal_router)

install_redaction()


class Command(BaseModel):
    action: str
    subject: str | None = None
    reason: str = Field(default="", max_length=500)


class ShiftInput(Assignment):
    break_minutes: int = Field(default=60, ge=0, le=240)
    published: bool = False


class ConnectionInput(BaseModel):
    branch_id: str = Field(min_length=1, max_length=100, pattern=r"^[0-9]+$")
    provider: str = "varejonline"
    config: ERPConfig = Field(default_factory=ERPConfig)


class Correction(BaseModel):
    reason: str = Field(min_length=3, max_length=500)
    data: dict


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/api/v1/me")
def me(c=Depends(identity)):
    with Session() as db:
        memberships = db.scalars(
            select(Membership).where(
                Membership.subject == c["sub"], Membership.active.is_(True)
            )
        ).all()
        stores = (
            db.scalars(
                select(Store).where(
                    Store.tenant_id.in_([m.tenant_id for m in memberships])
                )
            ).all()
            if memberships
            else []
        )
        store_profiles = []
        for store in stores:
            if not any(
                m.tenant_id == store.tenant_id and m.store_id in (None, store.id)
                for m in memberships
            ):
                continue
            modules = db.get(Tenant, store.tenant_id).modules
            disabled_purchase_permissions = []
            if "catalog" not in modules:
                # This hint explains hidden links without granting access to either API.
                disabled_purchase_permissions = [
                    permission
                    for permission in effective_permissions(
                        memberships, store.tenant_id, store.id, {"catalog"}
                    )
                    if permission in {"receiving:read", "seasonal:read"}
                ]
            store_profiles.append(
                {
                    "id": store.id,
                    "name": store.name,
                    "tenant_id": store.tenant_id,
                    "slug": store.slug,
                    "modules": modules,
                    "timezone": store.timezone,
                    "permissions": effective_permissions(
                        memberships, store.tenant_id, store.id, modules
                    ),
                    "disabled_purchase_permissions": disabled_purchase_permissions,
                }
            )
        return {
            "name": c.get("name", c["sub"]),
            "subject": c["sub"],
            "platform_admin": c.get("platform_admin", False),
            "stores": store_profiles,
        }


@app.get("/api/v1/stores/{store_id}/dashboard")
def metrics(store_id: str, start: date, end: date, c=Depends(identity)):
    authorize(c, store_id, "dashboard:read")
    # The old compatibility endpoint is a sales report, not an unrestricted
    # overview for newly added operational/marketing/finance dashboards.
    a = authorize(c, store_id, "bi_sales:read")
    if end < start or (end - start).days > 366:
        raise HTTPException(422, "Período inválido (máximo 366 dias)")
    with httpx.Client(timeout=30) as client:
        r = client.get(
            os.environ.get("ANALYTICS_URL", "http://localhost:8001") + "/metrics",
            params={
                "tenant_id": a.tenant_id,
                "store_id": store_id,
                "start": str(start),
                "end": str(end),
                **({"seller": a.subject} if a.own_only else {}),
            },
            headers={"X-Internal-Key": os.environ["INTERNAL_API_KEY"]},
        )
    if r.status_code != 200:
        raise HTTPException(503, "Analytics indisponível")
    with tenant_session(a) as db:
        connections = db.scalars(
            select(Connection).where(
                Connection.tenant_id == a.tenant_id, Connection.store_id == store_id
            )
        ).all()
        synced = [x.last_sync for x in connections if x.last_sync]
        target_month = (
            start.strftime("%Y-%m")
            if (start.year, start.month) == (end.year, end.month)
            else None
        )
        target = find_target(db, a, target_month) if target_month else None
        return {
            **r.json(),
            "last_sync": min(synced).isoformat() if synced else None,
            "stale": r.json().get("analytics_stale", False)
            or not synced
            or any(
                x.status != "connected"
                or not x.last_sync
                or now() - x.last_sync > timedelta(minutes=10)
                for x in connections
            ),
            "target": target.data.get("amount", 0) if target else 0,
            "target_month": target_month,
        }


@app.get("/api/v1/stores/{store_id}/team")
def team(store_id: str, c=Depends(identity)):
    a = authorize(c, store_id, "team:read")
    with tenant_session(a) as db:
        return [
            {"subject": m.subject, "name": m.name, "role": m.role}
            for m in db.scalars(
                select(Membership).where(
                    Membership.tenant_id == a.tenant_id, Membership.active.is_(True)
                )
            )
            if m.store_id in (None, store_id)
        ]


@app.get("/api/v1/stores/{store_id}/shifts")
def shifts(
    store_id: str,
    start: date | None = None,
    end: date | None = None,
    c=Depends(identity),
):
    a = authorize(c, store_id, "shifts:read")
    with tenant_session(a) as db:
        if bool(start) != bool(end):
            raise HTTPException(422, "Informe o início e o fim do período")
        if start and end:
            lower, upper = bounds(
                start, end, ZoneInfo(db.get(Store, store_id).timezone)
            )
            return [
                {k: v for k, v in shift.items() if k != "store_id"}
                for shift in shift_rows(
                    db, a, lower, upper, subject=a.subject if a.own_only else None
                )
                if not a.own_only or shift.get("published")
            ]
        return [
            wire(r)
            for r in rows(db, a, "shift")
            if not r.data.get("cancelled")
            and (
                not a.own_only
                or (r.data["subject"] == a.subject and r.data["published"])
            )
        ]


def validate_shift(db, a, p, exclude_id=None):
    # Lock the tenant before store rows to serialize cross-store employee conflicts.
    db.scalar(select(Tenant).where(Tenant.id == a.tenant_id).with_for_update())
    lock_store(db, a)
    validate_assignment(db, a, p.subject, p.start, p.end)
    if any(
        s["id"] != exclude_id
        for s in shift_rows(db, a, p.start, p.end, all_stores=True, subject=p.subject)
    ):
        raise HTTPException(409, "O colaborador já possui um turno neste horário")


@app.post("/api/v1/stores/{store_id}/shifts")
def create_shift(store_id: str, p: ShiftInput, c=Depends(identity)):
    a = authorize(c, store_id, "shifts:write")
    with tenant_session(a, write=True) as db:
        validate_shift(db, a, p)
        r = Record(
            tenant_id=a.tenant_id,
            store_id=store_id,
            kind="shift",
            source_id=uid(),
            data={**p.model_dump(mode="json"), "version": 1},
        )
        db.add(r)
        db.flush()
        audit(db, a, "shift.created", {"shift_id": r.id, **r.data})
        return {"ok": True, "id": r.id, "version": 1}


class ShiftUpdate(ShiftInput):
    version: int = Field(ge=1)


@app.put("/api/v1/stores/{store_id}/shifts/{shift_id}")
def edit_shift(store_id: str, shift_id: str, p: ShiftUpdate, c=Depends(identity)):
    a = authorize(c, store_id, "shifts:write")
    with tenant_session(a, write=True) as db:
        db.scalar(select(Tenant).where(Tenant.id == a.tenant_id).with_for_update())
        lock_store(db, a)
        r = db.get(Record, shift_id)
        if (
            not r
            or (r.tenant_id, r.store_id, r.kind) != (a.tenant_id, store_id, "shift")
            or r.data.get("cancelled")
        ):
            raise HTTPException(404)
        if r.data.get("version", 1) != p.version:
            raise HTTPException(
                409,
                "O turno foi alterado por outra pessoa. Atualize a escala e tente novamente.",
            )
        validate_shift(db, a, p, shift_id)
        before = r.data
        r.data = {**p.model_dump(mode="json"), "version": p.version + 1}
        r.updated_at = now()
        audit(
            db,
            a,
            "shift.updated",
            {"shift_id": r.id, "before": before, "after": r.data},
        )
        return {"ok": True, "version": r.data["version"]}


@app.delete("/api/v1/stores/{store_id}/shifts/{shift_id}")
def cancel_shift(store_id: str, shift_id: str, version: int, c=Depends(identity)):
    a = authorize(c, store_id, "shifts:write")
    with tenant_session(a, write=True) as db:
        db.scalar(select(Tenant).where(Tenant.id == a.tenant_id).with_for_update())
        lock_store(db, a)
        r = db.get(Record, shift_id)
        if (
            not r
            or (r.tenant_id, r.store_id, r.kind) != (a.tenant_id, store_id, "shift")
            or r.data.get("cancelled")
        ):
            raise HTTPException(404)
        if r.data.get("version", 1) != version:
            raise HTTPException(409, "Atualize a escala antes de cancelar este turno")
        r.data = {**r.data, "cancelled": True, "version": version + 1}
        r.updated_at = now()
        audit(db, a, "shift.cancelled", {"shift_id": shift_id, "version": version + 1})
    return {"ok": True}


@app.get("/api/v1/stores/{store_id}/attendance")
def attendance(store_id: str, c=Depends(identity)):
    a = authorize(c, store_id, "attendance:read")
    with tenant_session(a) as db:
        return [
            {
                "id": e.id,
                "subject": e.subject,
                "kind": e.kind,
                "created_at": e.created_at,
                **e.data,
            }
            for e in db.scalars(
                select(Event)
                .where(
                    Event.tenant_id == a.tenant_id,
                    Event.store_id == store_id,
                    Event.kind.in_(
                        (
                            "attendance.start",
                            "attendance.break",
                            "attendance.return",
                            "attendance.end",
                            "attendance.correction",
                        )
                    ),
                )
                .order_by(Event.created_at.desc())
                .limit(500)
            )
            if not a.own_only or e.subject == a.subject
        ]


@app.post("/api/v1/stores/{store_id}/attendance")
def punch(
    store_id: str,
    p: Command,
    idempotency_key: str = Header(min_length=8, max_length=100),
    c=Depends(identity),
):
    a = authorize(c, store_id, "attendance:write")
    if p.subject and p.subject != a.subject:
        raise HTTPException(403, "Marcação deve ser pessoal")
    allowed = {
        None: "start",
        "end": "start",
        "start": "break",
        "break": "return",
        "return": "end",
    }
    with tenant_session(a, write=True) as db:
        lock_store(db, a)
        if db.scalar(
            select(Event).where(
                Event.tenant_id == a.tenant_id, Event.idempotency_key == idempotency_key
            )
        ):
            return {"ok": True}
        last = db.scalar(
            select(Event)
            .where(
                Event.tenant_id == a.tenant_id,
                Event.store_id == store_id,
                Event.subject == a.subject,
                Event.kind.in_(
                    [
                        "attendance.start",
                        "attendance.break",
                        "attendance.return",
                        "attendance.end",
                    ]
                ),
            )
            .order_by(Event.created_at.desc())
            .limit(1)
        )
        previous = last.kind.split(".")[1] if last else None
        if allowed.get(previous) != p.action:
            raise HTTPException(409, "Sequência de marcação inválida")
        audit(
            db,
            a,
            "attendance." + p.action,
            {"received_at": now().isoformat()},
            idempotency_key,
        )
    return {"ok": True}


@app.post("/api/v1/stores/{store_id}/events/{event_id}/corrections")
def correct(store_id: str, event_id: str, p: Correction, c=Depends(identity)):
    a = authorize(c, store_id, "attendance:correct")
    with tenant_session(a, write=True) as db:
        e = db.get(Event, event_id)
        if not e or (e.tenant_id, e.store_id) != (a.tenant_id, store_id):
            raise HTTPException(404)
        if e.kind not in (
            "attendance.start",
            "attendance.break",
            "attendance.return",
            "attendance.end",
        ):
            raise HTTPException(422, "Selecione uma marcação original de presença")
        audit(
            db,
            a,
            "attendance.correction",
            {"event_id": event_id, **p.model_dump()},
            subject=e.subject,
        )
    return {"ok": True}


@app.get("/api/v1/stores/{store_id}/events")
async def events(store_id: str, request: Request, c=Depends(identity)):
    authorize(c, store_id, "queue:read")

    async def stream():
        # Recheck authorization each cycle; never expose another module's event payload.
        for _ in range(12):
            if await request.is_disconnected():
                break
            authorize(c, store_id, "queue:read")
            yield (
                "data: "
                + json.dumps({"type": "refresh", "store_id": store_id})
                + "\n\n"
            )
            await asyncio.sleep(5)

    return StreamingResponse(
        stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"}
    )


@app.get("/api/v1/stores/{store_id}/connections")
def connections(store_id: str, c=Depends(identity)):
    a = authorize(c, store_id, "connections:write")
    with tenant_session(a) as db:
        return [
            {
                "id": x.id,
                "provider": x.provider,
                "branch_id": x.branch_id,
                "branch_name": x.config.get("source", {}).get("branch_name"),
                "status": x.status,
                "paused": x.paused,
                "last_sync": x.last_sync,
                "interval_seconds": x.interval_seconds,
                "config": x.config,
            }
            for x in db.scalars(
                select(Connection).where(
                    Connection.tenant_id == a.tenant_id, Connection.store_id == store_id
                )
            )
        ]


@app.post("/api/v1/stores/{store_id}/connections")
def add_connection(store_id: str, p: ConnectionInput, c=Depends(identity)):
    a = authorize(c, store_id, "connections:write")
    with tenant_session(a, write=True) as db:
        if p.provider != "varejonline":
            raise HTTPException(422, "Provedor ainda não implementado")
        x = Connection(
            tenant_id=a.tenant_id,
            store_id=store_id,
            branch_id=p.branch_id,
            provider=p.provider,
            config=p.config.model_dump(mode="json"),
        )
        db.add(x)
        db.flush()
        audit(db, a, "connection.created", {"connection_id": x.id})
        return {"id": x.id}


@app.post("/api/v1/stores/{store_id}/connections/{connection_id}/authorize")
def connect(store_id: str, connection_id: str, c=Depends(identity)):
    a = authorize(c, store_id, "connections:write")
    from .integrations.onboarding import authorization_url, configured
    from .integrations.api import connection_for

    if not configured():
        raise HTTPException(503, "A integração aguarda configuração da plataforma")
    with tenant_session(a, write=True) as db:
        connection = connection_for(db, a, connection_id, lock=True)
        return {"url": authorization_url(db, connection)}


@app.get("/api/v1/oauth/varejonline/callback")
def callback(state: str, code: str | None = None, error: str | None = None):
    from .integrations.oauth import (
        authorization_context,
        complete_authorization,
        reject_authorization,
    )

    result = authorization_context(state)
    if error:
        result = reject_authorization(state)
        outcome = "canceled" if error == "access_denied" else "failed"
    elif code:
        try:
            result = complete_authorization(code, state)
            outcome = "authorized"
        except HTTPException:
            outcome = "failed"
    else:
        raise HTTPException(400, "Resposta de autorização inválida")
    return RedirectResponse(
        "/integracoes?" + urlencode({**result, "oauth": outcome}), status_code=303
    )


@app.get("/api/v1/admin")
def admin(c=Depends(identity)):
    if not c.get("platform_admin"):
        raise HTTPException(403)
    with Session() as db:
        return {
            "tenants": [
                {"id": t.id, "name": t.name, "modules": t.modules}
                for t in db.scalars(select(Tenant))
            ],
            "connections": [
                {
                    "id": x.id,
                    "store_id": x.store_id,
                    "provider": x.provider,
                    "status": x.status,
                    "paused": x.paused,
                    "interval_seconds": x.interval_seconds,
                    "last_sync": x.last_sync,
                    "checkpoints": x.checkpoints,
                }
                for x in db.scalars(select(Connection))
            ],
            "jobs": [
                {
                    "id": j.id,
                    "connection_id": j.connection_id,
                    "resource": j.resource,
                    "lease_until": j.lease_until,
                    "status": j.status,
                    "attempts": j.attempts,
                    "rows": j.rows,
                    "error": j.error,
                    "finished_at": j.finished_at,
                }
                for j in db.scalars(
                    select(Job).order_by(Job.available_at.desc()).limit(50)
                )
            ],
        }


@app.post("/api/v1/admin/connections/{connection_id}/{action}")
def admin_action(connection_id: str, action: str, c=Depends(identity)):
    if not c.get("platform_admin"):
        raise HTTPException(403)
    if action not in ("pause", "resume", "retry"):
        raise HTTPException(422)
    with Session.begin() as db:
        x = db.scalar(
            select(Connection).where(Connection.id == connection_id).with_for_update()
        )
        if not x:
            raise HTTPException(404)
        if action == "pause":
            x.paused = True
        if action == "resume":
            x.paused = False
        if action == "retry":
            from .erp_models import SyncStream

            for stream in db.scalars(
                select(SyncStream).where(
                    SyncStream.connection_id == x.id, SyncStream.status == "failed"
                )
            ):
                stream.status = "pending"
                stream.error = None
                stream.next_poll_at = now()
        if action == "retry" and not db.scalar(
            select(Job).where(
                Job.connection_id == x.id, Job.status.in_(["pending", "running"])
            )
        ):
            db.add(Job(connection_id=x.id))
        db.execute(
            text("SELECT set_config('app.tenant_id', :tenant, true)"),
            {"tenant": x.tenant_id},
        )
        db.add(
            Event(
                tenant_id=x.tenant_id,
                store_id=x.store_id,
                subject=c["sub"],
                kind="admin." + action,
                data={"connection_id": x.id},
            )
        )
    return {"ok": True}


def store_month(db, a):
    return (
        now().astimezone(ZoneInfo(db.get(Store, a.store_id).timezone)).strftime("%Y-%m")
    )


def find_target(db, a, month):
    return next((r for r in rows(db, a, "target") if r.source_id == month), None)


class TargetInput(BaseModel):
    amount: float = Field(ge=0, le=1e10, allow_inf_nan=False)
    month: str | None = Field(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$")


@app.get("/api/v1/stores/{store_id}/target")
def read_target(store_id: str, month: str | None = None, c=Depends(identity)):
    a = authorize(c, store_id, "targets:write")
    if month and not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
        raise HTTPException(422, "Mês inválido")
    with tenant_session(a) as db:
        month = month or store_month(db, a)
        r = find_target(db, a, month)
        return {"month": month, "amount": r.data.get("amount", 0) if r else 0}


@app.put("/api/v1/stores/{store_id}/target")
def update_target(store_id: str, p: TargetInput, c=Depends(identity)):
    a = authorize(c, store_id, "targets:write")
    with tenant_session(a, write=True) as db:
        lock_store(db, a)
        month = p.month or store_month(db, a)
        r = next((r for r in rows(db, a, "target") if r.source_id == month), None)
        data = {"amount": p.amount, "month": month}
        if r:
            r.data = data
        else:
            db.add(
                Record(
                    tenant_id=a.tenant_id,
                    store_id=store_id,
                    kind="target",
                    source_id=month,
                    data=data,
                )
            )
        audit(db, a, "target.updated", data)
    return {"ok": True}


class TenantInput(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    store_name: str = Field(min_length=1, max_length=100)
    slug: str = Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=100)
    owner_subject: str = Field(min_length=1, max_length=200)
    owner_name: str = Field(min_length=1, max_length=100)


@app.post("/api/v1/admin/tenants")
def provision(p: TenantInput, c=Depends(identity)):
    if not c.get("platform_admin"):
        raise HTTPException(403)
    with Session.begin() as db:
        if db.scalar(select(Store).where(Store.slug == p.slug)):
            raise HTTPException(409, "Endereço já está em uso")
        t = Tenant(name=p.name)
        db.add(t)
        db.flush()
        s = Store(tenant_id=t.id, name=p.store_name, slug=p.slug)
        db.add(s)
        db.flush()
        db.add(
            Membership(
                tenant_id=t.id,
                store_id=s.id,
                subject=p.owner_subject,
                name=p.owner_name,
                role="owner",
            )
        )
        return {"tenant_id": t.id, "store_id": s.id}


class ModulesInput(BaseModel):
    modules: list[str]


@app.put("/api/v1/admin/tenants/{tenant_id}/modules")
def entitlements(tenant_id: str, p: ModulesInput, c=Depends(identity)):
    if not c.get("platform_admin"):
        raise HTTPException(403)
    if not set(p.modules) <= {"dashboard", "catalog", "queue", "shifts"}:
        raise HTTPException(422)
    with Session.begin() as db:
        t = db.get(Tenant, tenant_id)
        if not t:
            raise HTTPException(404)
        t.modules = p.modules
    return {"ok": True}


class StoreInput(BaseModel):
    address: str = Field(default="", max_length=500)
    hours: str = Field(default="", max_length=500)
    whatsapp: str = Field(default="", pattern=r"^\d{0,15}$")
    instagram: str = Field(default="", pattern=r"^[a-zA-Z0-9_.]{0,50}$")

    trading_hours: tuple[int, int] | None = None
    attendance_schedule: AttendanceSchedule | None = None

    @field_validator("trading_hours")
    @classmethod
    def validate_trading_hours(cls, value):
        if value is not None and not 0 <= value[0] < value[1] <= 24:
            raise ValueError("A abertura deve ser anterior ao fechamento, entre 0 e 24 horas.")
        return value


@app.put("/api/v1/stores/{store_id}/details")
def store_details(store_id: str, p: StoreInput, c=Depends(identity)):
    a = authorize(c, store_id, "store:write")
    with tenant_session(a, write=True) as db:
        s = lock_store(db, a)
        settings = p.model_dump(mode="json", exclude={"trading_hours", "attendance_schedule"})
        if "trading_hours" in p.model_fields_set:
            settings["bi_trading_hours"] = list(p.trading_hours) if p.trading_hours is not None else None
        if "attendance_schedule" in p.model_fields_set:
            schedule = p.attendance_schedule or AttendanceSchedule()
            settings["bi_attendance_schedule"] = schedule.model_dump(mode="json")
        s.settings = {**s.settings, **settings}
        audit(db, a, "store.updated", settings)
    return {"ok": True}


@app.get("/api/v1/stores/{store_id}/details")
def read_store_details(store_id: str, c=Depends(identity)):
    a = authorize(c, store_id, "store:read")
    with tenant_session(a) as db:
        store = db.get(Store, store_id)
        return {
            "name": store.name,
            "timezone": store.timezone,
            "trading_hours": store.settings.get("bi_trading_hours"),
            "attendance_schedule": store.settings.get("bi_attendance_schedule") or AttendanceSchedule().model_dump(),
            **{
                key: store.settings.get(key, "")
                for key in ("address", "hours", "whatsapp", "instagram")
            },
        }


@app.get("/api/v1/health")
@app.head("/api/v1/health", include_in_schema=False)
def readiness():
    try:
        with Session() as db:
            db.execute(text("SELECT 1"))
        r = httpx.get(
            os.environ.get("ANALYTICS_URL", "http://localhost:8001") + "/health",
            timeout=3,
        )
        r.raise_for_status()
    except Exception:
        raise HTTPException(503, "Dependências indisponíveis")
    return {"status": "ok", "release": os.environ.get("RELEASE_SHA", "local")}
