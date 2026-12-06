"""Personal attendance capture and append-only manager treatment."""

from collections import defaultdict
from datetime import UTC, date, datetime
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import DateTime, cast, or_, select
from sqlalchemy.dialects.postgresql import insert

from .auth import authorize, identity, store_access
from .db import Event, Store, Tenant, now, tenant_session
from .workforce import (
    DAY,
    bounds,
    lock_tenant,
    minutes_between,
    parse,
    planned_minutes,
    require_terminal,
    shift_rows,
)

router = APIRouter(prefix="/api/v1/stores/{store_id}/workforce")
TypedAction = Literal["start", "break", "return", "end"]
Action = Literal[TypedAction, "punch"]
LEGACY = ("attendance.start", "attendance.break", "attendance.return", "attendance.end")
MARKS = ("attendance.mark", *LEGACY)
ADJUSTMENT = "attendance.adjustment"


class MarkInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Action
    channel: Literal["kiosk", "workspace", "api"] = "api"


class MarkReceipt(BaseModel):
    id: str
    subject: str
    at: datetime
    action: Action
    channel: str


class StationState(BaseModel):
    store: str
    timezone: str
    server_time: datetime
    subject: str
    name: str
    last_mark: MarkReceipt | None


class PersonMeasurement(BaseModel):
    subject: str
    recorded_minutes: int
    planned_minutes: int
    sequence_issues: int
    open_intervals: int


class AppliedAdjustment(BaseModel):
    id: str
    subject: str
    created_at: datetime
    actor: str
    operation: Literal["add", "replace", "ignore", "restore"]
    event_id: str | None
    action: Action | None
    at: datetime | None
    reason: str


class AttendanceMeasurements(BaseModel):
    timezone: str
    people: list[PersonMeasurement]
    original_marks: list[MarkReceipt]
    adjustments: list[AppliedAdjustment]


class AdjustmentInput(BaseModel):
    operation: Literal["add", "replace", "ignore", "restore"]
    event_id: str | None = Field(None, min_length=1, max_length=100)
    subject: str | None = Field(None, min_length=1, max_length=200)
    action: Action | None = None
    at: AwareDatetime | None = None
    reason: str = Field(min_length=3, max_length=500)

    @model_validator(mode="after")
    def valid(self):
        if len(self.reason.strip()) < 3:
            raise ValueError("Informe o motivo do ajuste")
        if self.operation == "add":
            valid = self.subject and not self.event_id
        else:
            valid = self.event_id and not self.subject
        edited = self.operation in ("add", "replace")
        if (
            not valid
            or (edited and not (self.action and self.at))
            or (not edited and (self.action or self.at))
        ):
            raise ValueError("Campos incompatíveis com o tipo de ajuste")
        if self.at and self.at > now():
            raise ValueError("O horário do ajuste não pode ser futuro")
        return self


def events(a):
    return select(Event).where(
        Event.tenant_id == a.tenant_id, Event.store_id == a.store_id
    )


def public_mark(row):
    return {
        "id": row.id,
        "subject": row.subject,
        "at": row.created_at,
        "action": (
            row.data["action"]
            if row.kind == "attendance.mark"
            else row.kind.split(".")[1]
        ),
        "channel": row.data.get("channel", "legacy"),
    }


def idempotent(db, a, key, kind, payload):
    row = db.scalar(
        select(Event).where(
            Event.tenant_id == a.tenant_id, Event.idempotency_key == key
        )
    )
    if row and (
        row.kind != kind
        or row.store_id != a.store_id
        or row.data.get("actor") != a.subject
        or any(row.data.get(field) != value for field, value in payload.items())
    ):
        raise HTTPException(409, "Identificador já usado em outra operação")
    return row


def append_once(db, a, key, kind, payload, *, subject, extra=None, at=None):
    statement = (
        insert(Event)
        .values(
            tenant_id=a.tenant_id,
            store_id=a.store_id,
            subject=subject,
            kind=kind,
            data={**payload, **(extra or {}), "actor": a.subject},
            idempotency_key=key,
            created_at=at or now(),
        )
        .on_conflict_do_nothing(index_elements=[Event.tenant_id, Event.idempotency_key])
        .returning(Event)
    )
    return db.scalar(statement) or idempotent(db, a, key, kind, payload)


def personal_access(c, store_id):
    a, _ = store_access(c, store_id)
    # Opening and using a station needs personal attendance access, with no team-wide grants.
    with tenant_session(a) as db:
        if "shifts" not in db.get(Tenant, a.tenant_id).modules:
            raise HTTPException(403, "Módulo de escalas indisponível")
    return a


@router.get("/station", response_model=StationState)
def station(store_id: str, response: Response, c=Depends(identity)):
    a = personal_access(c, store_id)
    response.headers["Cache-Control"] = "no-store"
    with tenant_session(a) as db:
        require_terminal(db, a)
        store = db.get(Store, store_id)
        recent = db.scalar(
            events(a)
            .where(Event.subject == a.subject, Event.kind.in_(MARKS))
            .order_by(Event.created_at.desc(), Event.id.desc())
            .limit(1)
        )
        return {
            "store": store.name,
            "timezone": store.timezone,
            "server_time": now(),
            "subject": a.subject,
            "name": c.get("name") or c.get("preferred_username") or "Colaborador",
            "last_mark": public_mark(recent) if recent else None,
        }


@router.post("/marks", status_code=201, response_model=MarkReceipt)
def mark(
    store_id: str,
    p: MarkInput,
    response: Response,
    idempotency_key: str = Header(min_length=8, max_length=100),
    c=Depends(identity),
):
    a = personal_access(c, store_id)
    response.headers["Cache-Control"] = "no-store"
    payload = p.model_dump()
    with tenant_session(a, write=True) as db:
        if p.channel == "kiosk":
            require_terminal(db, a)
        row = append_once(
            db, a, idempotency_key, "attendance.mark", payload, subject=a.subject
        )
        return public_mark(row)


@router.post("/adjustments", status_code=201)
def adjustment(
    store_id: str,
    p: AdjustmentInput,
    idempotency_key: str = Header(min_length=8, max_length=100),
    c=Depends(identity),
):
    a = authorize(c, store_id, "attendance:correct")
    payload = p.model_dump(mode="json")
    with tenant_session(a, write=True) as db:
        lock_tenant(db, a)
        existing = idempotent(db, a, idempotency_key, ADJUSTMENT, payload)
        if existing:
            return {"id": existing.id}
        if p.event_id:
            original = db.scalar(
                events(a).where(
                    Event.id == p.event_id,
                    or_(
                        Event.kind.in_(MARKS),
                        (Event.kind == ADJUSTMENT)
                        & (Event.data["operation"].as_string() == "add"),
                    ),
                )
            )
            if not original:
                raise HTTPException(404, "Marcação de referência não encontrada")
            subject = original.subject
            anchor = (
                parse(original.data["at"])
                if original.kind == ADJUSTMENT
                else original.created_at
            )
            if p.at and abs(p.at - anchor) > DAY:
                raise HTTPException(
                    422, "O horário corrigido deve estar a até 24 horas da marcação"
                )
        else:
            subject = p.subject
            anchor = p.at
            if not db.scalar(
                events(a)
                .where(Event.subject == subject, Event.kind.in_(MARKS))
                .limit(1)
            ):
                from .workforce import roster

                if subject not in roster(db, a):
                    raise HTTPException(404, "Colaborador não encontrado na loja")
        row = append_once(
            db,
            a,
            idempotency_key,
            ADJUSTMENT,
            payload,
            subject=subject,
            extra={"anchor_at": anchor.isoformat()},
        )
        return {"id": row.id}


def interpreted(originals, adjustments):
    latest = {}
    manual = []
    for row in adjustments:
        if row.data["operation"] == "add":
            manual.append(
                {
                    "id": row.id,
                    "subject": row.subject,
                    "at": parse(row.data["at"]),
                    "action": row.data["action"],
                    "channel": "adjustment",
                }
            )
        else:
            latest[row.data["event_id"]] = row
    result = []
    for original in [*(public_mark(row) for row in originals), *manual]:
        correction = latest.get(original["id"])
        if correction and correction.data["operation"] == "ignore":
            continue
        if correction and correction.data["operation"] == "replace":
            original.update(
                at=parse(correction.data["at"]),
                action=correction.data["action"],
                channel="adjustment",
            )
        result.append(original)
    return sorted(result, key=lambda m: (m["at"], m["id"]))


def calculate(marks, lower, upper, zone=UTC):
    result = defaultdict(
        lambda: {"recorded_minutes": 0, "sequence_issues": 0, "open_intervals": 0}
    )
    previous = {}
    allowed = {
        None: {"start"},
        "start": {"break", "end"},
        "break": {"return"},
        "return": {"break", "end"},
        "end": {"start"},
    }
    for mark in marks:
        subject, at, action = mark["subject"], mark["at"], mark["action"]
        prior = previous.get(subject)
        last, start = (prior["action"], prior["at"]) if prior else (None, at)
        if action == "punch":
            if prior and start.astimezone(zone).date() != at.astimezone(zone).date():
                if lower <= start < upper and last != "end":
                    result[subject]["open_intervals"] += 1
                last, start = None, at
            if at - start <= DAY and last in ("start", "return"):
                action = "end"
            elif at - start <= DAY and last == "break":
                action = "return"
            else:
                action = "start"
        if action not in allowed[last] or at - start > DAY:
            if lower <= at < upper:
                result[subject]["sequence_issues"] += 1
        elif last in ("start", "return"):
            result[subject]["recorded_minutes"] += minutes_between(
                max(start, lower), min(at, upper)
            )
        # Resume at the latest mark, even if a preceding pair needs review.
        previous[subject] = {**mark, "action": action}
    for subject, row in previous.items():
        if lower <= row["at"] < upper and row["action"] != "end":
            result[subject]["open_intervals"] += 1
    return result


@router.get("/measurements", response_model=AttendanceMeasurements)
def measurements(
    store_id: str, start: date, end: date, response: Response, c=Depends(identity)
):
    a = authorize(c, store_id, "attendance:read")
    response.headers["Cache-Control"] = "no-store"
    with tenant_session(a) as db:
        zone = ZoneInfo(db.get(Store, store_id).timezone)
        lower, upper = bounds(start, end, zone)
        # Read one day of context for overnight pairs, plus up to one day of adjustment displacement.
        first, last = lower - 2 * DAY, upper + 2 * DAY
        query = events(a)
        if a.own_only:
            query = query.where(Event.subject == a.subject)
        anchor = cast(Event.data["anchor_at"].as_string(), DateTime(timezone=True))
        present = db.scalars(
            query.where(
                or_(
                    Event.kind.in_(MARKS)
                    & (Event.created_at >= first)
                    & (Event.created_at < last),
                    (Event.kind == ADJUSTMENT) & (anchor >= first) & (anchor < last),
                )
            )
            .order_by(Event.created_at, Event.id)
            .limit(20001)
        ).all()
        if len(present) > 20000:
            raise HTTPException(422, "Reduza o período para consultar as marcações")
        originals = [row for row in present if row.kind in MARKS]
        adjustments = [row for row in present if row.kind == ADJUSTMENT]
        treated = interpreted(originals, adjustments)
        metrics = calculate(treated, lower, upper, zone)
        for shift in shift_rows(
            db, a, lower, upper, subject=a.subject if a.own_only else None
        ):
            if shift["published"]:
                values = metrics[shift["subject"]]
                values["planned_minutes"] = values.get(
                    "planned_minutes", 0
                ) + planned_minutes(shift, lower, upper)
        ids = {row.id for row in originals if lower <= row.created_at < upper}
        return {
            "timezone": str(zone),
            "people": [
                {
                    "subject": subject,
                    **{k: round(v) for k, v in values.items()},
                    "planned_minutes": round(values.get("planned_minutes", 0)),
                }
                for subject, values in metrics.items()
            ],
            "original_marks": [
                public_mark(row) for row in reversed(originals) if row.id in ids
            ],
            "adjustments": [
                {
                    **row.data,
                    "id": row.id,
                    "subject": row.subject,
                    "created_at": row.created_at,
                }
                for row in reversed(adjustments)
                if row.data["event_id"] in ids
                or lower <= parse(row.data["anchor_at"]) < upper
                or (row.data["at"] and lower <= parse(row.data["at"]) < upper)
            ],
        }
