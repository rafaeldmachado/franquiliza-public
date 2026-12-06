"""Enrolled attendance terminals and personal kiosk PINs."""

import hashlib
import hmac
import os
import re
import secrets
from datetime import timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy.dialects.postgresql import insert

from .auth import Access, authorize, identity
from .db import Record, Session, Store, Tenant, now, tenant_session, uid
from .operations import lock_store
from .queue import (
    BoardCommand,
    Revert,
    apply_transition,
    board_view,
    daily_history,
    in_terminal,
    members,
    undo_transition,
)
from .workforce import (
    PROFILE,
    log_event,
    profile_block,
    records,
    require_terminal,
    roster,
    saved,
)
from .workforce_attendance import MarkReceipt, append_once, personal_access, public_mark

router = APIRouter(prefix="/api/v1/stores/{store_id}/workforce/kiosk")
COLLECTOR = "attendance.collector"
PIN = "attendance.pin"
COOKIE = "__Secure-fq-attendance"
COOKIE_AGE = 90 * 24 * 60 * 60
DEVICE_WINDOW = 60
PIN_WINDOW = 15 * 60


class PinChange(BaseModel):
    pin: SecretStr | None = None


class CollectorInput(BaseModel):
    name: str = Field(default="Terminal da loja", min_length=1, max_length=80)


class PunchInput(BaseModel):
    subject: str = Field(min_length=1, max_length=200)
    pin: SecretStr


def pin_digest(pin, salt):
    pepper = os.environ.get("INTERNAL_API_KEY")
    if not pepper:
        raise HTTPException(503, "Identificação por PIN indisponível")
    key = hmac.digest(pepper.encode(), pin.encode(), "sha256")
    return hashlib.scrypt(
        key, salt=bytes.fromhex(salt), n=2**15, r=8, p=3, maxmem=64 * 1024**2
    ).hex()


def no_store(response):
    response.headers["Cache-Control"] = "no-store"


@router.get("/pin")
def pin_status(store_id: str, response: Response, c=Depends(identity)):
    a = personal_access(c, store_id)
    no_store(response)
    with tenant_session(a) as db:
        return {"configured": saved(db, a, PIN, a.subject) is not None}


@router.put("/pin")
def change_pin(store_id: str, p: PinChange, response: Response, c=Depends(identity)):
    a = personal_access(c, store_id)
    generated = p.pin is None
    value = (
        f"{secrets.randbelow(1_000_000):06d}" if generated else p.pin.get_secret_value()
    )
    if not re.fullmatch(r"[0-9]{6}", value):
        raise HTTPException(422, "O PIN deve conter seis dígitos")
    if not generated and (
        len(set(value)) == 1 or value in {"123456", "654321", "012345"}
    ):
        raise HTTPException(422, "Escolha um PIN menos previsível")
    salt = secrets.token_hex(16)
    data = {"salt": salt, "digest": pin_digest(value, salt)}
    no_store(response)
    with tenant_session(a, write=True) as db:
        statement = insert(Record).values(
            tenant_id=a.tenant_id,
            store_id=a.store_id,
            kind=PIN,
            source_id=a.subject,
            data=data,
        )
        db.execute(
            statement.on_conflict_do_update(
                index_elements=[
                    Record.tenant_id,
                    Record.store_id,
                    Record.kind,
                    Record.source_id,
                ],
                set_={"data": data, "updated_at": now()},
            )
        )
        log_event(db, a, PIN + ".changed", {})
    return {"configured": True, "generated_pin": value if generated else None}


@router.get("/collectors")
def list_collectors(store_id: str, response: Response, c=Depends(identity)):
    a = authorize(c, store_id, "shifts:write")
    no_store(response)
    with tenant_session(a) as db:
        return [
            {
                "id": row.source_id,
                "name": row.data["name"],
                "expires_at": row.data["expires_at"],
            }
            for row in db.scalars(
                records(db, a, COLLECTOR).order_by(Record.updated_at.desc())
            )
            if live(row)
        ]


@router.post("/collectors", status_code=201)
def enroll_collector(
    store_id: str, p: CollectorInput, response: Response, c=Depends(identity)
):
    a = authorize(c, store_id, "shifts:write")
    label = p.name.strip()
    if not label:
        raise HTTPException(422, "Informe um nome para o terminal")
    collector = uid()
    secret = secrets.token_urlsafe(32)
    with tenant_session(a, write=True) as db:
        db.add(
            Record(
                tenant_id=a.tenant_id,
                store_id=a.store_id,
                kind=COLLECTOR,
                source_id=collector,
                data={
                    "name": label,
                    "digest": hashlib.sha256(secret.encode()).hexdigest(),
                    "expires_at": (now() + timedelta(seconds=COOKIE_AGE)).isoformat(),
                },
            )
        )
        log_event(
            db, a, COLLECTOR + ".enrolled", {"collector_id": collector, "name": label}
        )
    response.set_cookie(
        COOKIE,
        collector + "." + secret,
        max_age=COOKIE_AGE,
        path=f"/api/v1/stores/{store_id}/workforce/kiosk",
        httponly=True,
        secure=True,
        samesite="strict",
    )
    no_store(response)
    return {"id": collector}


@router.delete("/collectors/{collector_id}")
def revoke_collector(store_id: str, collector_id: str, c=Depends(identity)):
    a = authorize(c, store_id, "shifts:write")
    with tenant_session(a, write=True) as db:
        row = db.scalar(
            records(db, a, COLLECTOR)
            .where(Record.source_id == collector_id)
            .with_for_update()
        )
        if row and not row.data.get("revoked_at"):
            row.data = {**row.data, "revoked_at": now().isoformat()}
            log_event(db, a, COLLECTOR + ".revoked", {"collector_id": collector_id})
    return {"revoked": True}


def live(row):
    return (
        row
        and not row.data.get("revoked_at")
        and row.data["expires_at"] > now().isoformat()
    )


def collector_access(request, store_id):
    token = request.cookies.get(COOKIE, "")
    if not re.fullmatch(r"[0-9a-f-]{36}\.[a-zA-Z0-9_-]{43}", token):
        raise HTTPException(401, "Terminal não habilitado")
    collector, secret = token.split(".")
    with Session() as db:
        store = db.get(Store, store_id)
        if not store or "shifts" not in db.get(Tenant, store.tenant_id).modules:
            raise HTTPException(401, "Terminal não habilitado")
        return Access(store.tenant_id, store_id, collector, "", False), secret


def verify_collector(db, a, secret, *, write=False):
    query = records(db, a, COLLECTOR).where(Record.source_id == a.subject)
    row = db.scalar(query.with_for_update() if write else query)
    if not live(row) or not hmac.compare_digest(
        row.data["digest"], hashlib.sha256(secret.encode()).hexdigest()
    ):
        raise HTTPException(401, "Terminal não habilitado")
    require_terminal(db, a)
    return row


def active(profile, at, zone):
    return not profile_block(profile, at, at + timedelta(microseconds=1), zone)


@router.get("/roster")
def station_roster(store_id: str, request: Request, response: Response):
    a, secret = collector_access(request, store_id)
    no_store(response)
    with tenant_session(a) as db:
        verify_collector(db, a, secret)
        store = db.get(Store, store_id)
        zone = ZoneInfo(store.timezone)
        at = now()
        profiles = {
            row.source_id: row.data for row in db.scalars(records(db, a, PROFILE))
        }
        pins = set(db.scalars(records(db, a, PIN).with_only_columns(Record.source_id)))
        return {
            "store": store.name,
            "timezone": store.timezone,
            "server_time": at,
            "queue": in_terminal(db, a, store),
            "people": [
                {"subject": subject, "name": name, "pin_ready": subject in pins}
                for subject, name in sorted(
                    roster(db, a).items(), key=lambda person: person[1].casefold()
                )
                if active(profiles.get(subject, {}), at, zone)
            ],
        }


def failures(data, at, interval):
    return [value for value in data.get("failures", []) if value > at - interval]


@router.post("/punch", status_code=201, response_model=MarkReceipt)
def punch(
    store_id: str,
    p: PunchInput,
    request: Request,
    response: Response,
    idempotency_key: str = Header(min_length=8, max_length=100),
):
    at = now()
    a, secret = collector_access(request, store_id)
    no_store(response)
    value = p.pin.get_secret_value()
    if not re.fullmatch(r"[0-9]{6}", value):
        raise HTTPException(422, "O PIN deve conter seis dígitos")
    with tenant_session(a, write=True) as db:
        terminal = verify_collector(db, a, secret, write=True)
        since = at.timestamp()
        device_failures = failures(terminal.data, since, DEVICE_WINDOW)
        if len(device_failures) >= 20:
            raise HTTPException(
                429,
                "Use sua conta ou aguarde para tentar o PIN",
                headers={"Retry-After": str(DEVICE_WINDOW)},
            )
        employee = db.scalar(
            records(db, a, PIN).where(Record.source_id == p.subject).with_for_update()
        )
        employee_failures = (
            failures(employee.data, since, PIN_WINDOW) if employee else []
        )
        if len(employee_failures) >= 6:
            raise HTTPException(
                429,
                "Use sua conta ou aguarde para tentar o PIN",
                headers={"Retry-After": str(PIN_WINDOW)},
            )
        zone = ZoneInfo(db.get(Store, store_id).timezone)
        profile = saved(db, a, PROFILE, p.subject)
        if (
            employee
            and p.subject in roster(db, a)
            and active(profile.data if profile else {}, at, zone)
            and hmac.compare_digest(
                employee.data["digest"], pin_digest(value, employee.data["salt"])
            )
        ):
            if employee.data.get("failures"):
                employee.data = {**employee.data, "failures": []}
            actor = Access(a.tenant_id, store_id, p.subject, "", True)
            row = append_once(
                db,
                actor,
                idempotency_key,
                "attendance.mark",
                {"action": "punch", "channel": "kiosk", "collector_id": a.subject},
                subject=p.subject,
                at=now(),
            )
            return public_mark(row)
        terminal.data = {**terminal.data, "failures": [*device_failures, since]}
        if employee:
            employee.data = {**employee.data, "failures": [*employee_failures, since]}
    raise HTTPException(
        401, "PIN inválido ou indisponível. Você também pode usar sua conta."
    )



def terminal_queue(db, a, secret):
    # The enrolled device acts as the shared floor session; the event names the seller.
    store = lock_store(db, a)
    terminal = verify_collector(db, a, secret)
    if not in_terminal(db, a, store):
        raise HTTPException(403, "A Lista da vez não está disponível neste terminal")
    return store, terminal, members(db, a)


@router.get("/queue")
def queue_state(store_id: str, request: Request, response: Response):
    a, secret = collector_access(request, store_id)
    no_store(response)
    with tenant_session(a, write=True) as db:
        return board_view(db, a, *terminal_queue(db, a, secret))


@router.get("/queue/history")
def queue_history(
    store_id: str,
    request: Request,
    response: Response,
    cursor: str | None = Query(default=None, max_length=36),
):
    a, secret = collector_access(request, store_id)
    no_store(response)
    with tenant_session(a, write=True) as db:
        store, _, _ = terminal_queue(db, a, secret)
        return daily_history(db, a, store, cursor)


@router.post("/queue")
def queue_command(
    store_id: str,
    payload: BoardCommand,
    request: Request,
    idempotency_key: str = Header(min_length=8, max_length=100),
):
    a, secret = collector_access(request, store_id)
    with tenant_session(a, write=True) as db:
        store, terminal, team = terminal_queue(db, a, secret)
        return apply_transition(db, a, store, payload, idempotency_key, team, terminal)


@router.post("/queue/revert")
def queue_revert(
    store_id: str,
    payload: Revert,
    request: Request,
    idempotency_key: str = Header(min_length=8, max_length=100),
):
    a, secret = collector_access(request, store_id)
    with tenant_session(a, write=True) as db:
        store, terminal, team = terminal_queue(db, a, secret)
        return undo_transition(db, a, store, payload, idempotency_key, team, terminal)
