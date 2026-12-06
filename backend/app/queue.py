from datetime import date, datetime, time, timedelta
from hashlib import sha256
from secrets import token_urlsafe
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from pydantic import BaseModel, Field, StringConstraints, field_validator
from sqlalchemy import case, delete, func, select, tuple_
from sqlalchemy.orm import aliased

from .auth import Access, authorize, effective_permissions, identity
from .db import (
    Event,
    Membership,
    Record,
    Session,
    Store,
    Tenant,
    now,
    tenant_session,
    uid,
)
from .operations import audit, lock_store, rows

router = APIRouter(prefix="/api/v1/stores/{store_id}/queue")
FLOOR_SESSION = "queue_session"
SESSION_DURATION = timedelta(hours=16)
Transition = Literal[
    "checkin", "checkout", "pause", "resume", "sale", "lost", "outcome", "override"
]
Rotation = Literal["keep_position", "move_end"]
TRANSITIONS = (
    "checkin",
    "checkout",
    "pause",
    "resume",
    "sale",
    "lost",
    "outcome",
    "override",
)
Reason = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)
]
ReasonId = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_-]{1,48}$")]


class OutcomeReason(BaseModel):
    id: ReasonId
    label: Reason
    success: bool
    note_mode: Literal["disabled", "optional", "required"]
    rotation: Rotation | None = None
    note_label: Annotated[
        str, StringConstraints(strip_whitespace=True, max_length=120)
    ] = ""


class ConfigInput(BaseModel):
    strategy: Literal["fifo", "round_robin"] = "round_robin"
    pause_behavior: Literal["resume_position", "move_end"] = "resume_position"
    reset_hour: int = Field(default=2, ge=0, le=23)
    sale_behavior: Rotation = "move_end"
    lost_behavior: Rotation = "move_end"
    lost_reasons: list[Reason] = Field(
        default_factory=lambda: [
            "Só olhando",
            "Preço",
            "Produto sem estoque",
            "Variante indisponível",
            "Vai voltar depois",
        ],
        max_length=20,
    )
    floor_enabled: bool = True
    in_attendance_terminal: bool = False
    version: int | None = Field(default=None, ge=0)
    reasons: list[OutcomeReason] = Field(
        default_factory=list, min_length=1, max_length=30
    )

    @field_validator("lost_reasons")
    @classmethod
    def unique(cls, reasons):
        return list(dict.fromkeys(reasons))

    @field_validator("reasons")
    @classmethod
    def unique_outcomes(cls, reasons):
        if len({r.id for r in reasons}) != len(reasons) or len(
            {r.label.casefold() for r in reasons}
        ) != len(reasons):
            raise ValueError("Use um nome único para cada motivo")
        return reasons


class Command(BaseModel):
    model_config = {"str_strip_whitespace": True}
    action: Transition
    subject: str | None = Field(default=None, min_length=1, max_length=200)
    reason: str = Field(default="", max_length=500)
    reason_id: ReasonId | None = None
    note: str = Field(default="", max_length=500)
    config_version: int | None = Field(default=None, ge=0)


class BoardCommand(Command):
    action: Literal["checkin", "checkout", "pause", "resume", "sale", "lost", "outcome"]
    subject: str = Field(min_length=1, max_length=200)
    day: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    expected_event_id: str | None = Field(max_length=36)


class Revert(BaseModel):
    model_config = {"str_strip_whitespace": True}
    event_id: str = Field(min_length=1, max_length=36)
    reason: str = Field(min_length=1, max_length=500)


def manage(claims, store_id):
    access = authorize(claims, store_id, "queue:write")
    if access.own_only:
        raise HTTPException(403, "Sem permissão para administrar a fila")
    return access


def config(store):
    settings = {
        **ConfigInput().model_dump(exclude={"version", "reasons"}),
        **store.settings.get("queue", {}),
        "version": store.settings.get("queue", {}).get("version", 0),
    }
    return {**settings, "reasons": settings.get("reasons") or legacy_reasons(settings)}


def legacy_reasons(settings):
    required_notes = {
        "produto sem estoque": "Qual produto estava em falta?",
        "variante indisponível": "Qual variante do produto o cliente procurava?",
        "outro motivo": "Qual foi o motivo?",
    }
    reasons = [
        OutcomeReason(
            id="sale",
            label="Venda",
            success=True,
            note_mode="disabled",
            rotation="keep_position"
            if settings["sale_behavior"] == "keep_position"
            else None,
        )
    ]
    seen = {"venda"}
    for label in [*settings["lost_reasons"], "Outro motivo"]:
        normalized = label.casefold()
        if normalized in seen:
            continue
        seen.add(normalized)
        reasons.append(
            OutcomeReason(
                id="lost-" + sha256(normalized.encode()).hexdigest()[:32],
                label=label,
                success=False,
                note_mode="required" if normalized in required_notes else "optional",
                note_label=required_notes.get(
                    normalized,
                    "O cliente mencionou um concorrente?"
                    if normalized == "preço"
                    else "",
                ),
                rotation="keep_position"
                if settings["lost_behavior"] == "keep_position"
                else None,
            )
        )
    return [reason.model_dump() for reason in reasons]


def members(db, access):
    # A store-specific name takes precedence. Grants still combine both scopes.
    memberships = db.scalars(
        select(Membership)
        .where(
            Membership.tenant_id == access.tenant_id,
            Membership.active.is_(True),
            (Membership.store_id == access.store_id) | Membership.store_id.is_(None),
        )
        .order_by(Membership.store_id.nulls_last(), Membership.id)
    )
    grouped = {}
    for member in memberships:
        grouped.setdefault(member.subject, []).append(member)
    return grouped


def queue_event(db, access, action, data, *, subject=None, key=None, session=None):
    return audit(
        db,
        access,
        "queue." + action,
        {
            **data,
            "channel": channel(session),
            **(
                {"session_id": session.id, "actor_name": session.data["name"]}
                if session
                else {}
            ),
        },
        key,
        subject,
    )


def channel(session):
    if not session:
        return "admin"
    return "floor" if session.kind == FLOOR_SESSION else "terminal"


def actor_name(team, access, session):
    return session.data["name"] if session else team[access.subject][0].name


def queue_day(db, access, store, current, settings):
    local = now().astimezone(ZoneInfo(store.timezone))
    day = (local - timedelta(hours=settings["reset_hour"])).date().isoformat()
    # Moving the reset hour can advance an open day, but cannot reopen an older one.
    day = max(day, *(r.data.get("day", "") for r in current)) if current else day
    reset = [r for r in current if r.data.get("day") != day]
    affected = [
        {
            "subject": r.source_id,
            "name": r.data.get("name", r.source_id),
            **snapshot(r.data),
        }
        for r in reset
        if r.data["status"] != "out"
    ]
    if affected:
        remember_action(store, None)
        audit(
            db,
            Access(access.tenant_id, access.store_id, "system", "", False),
            "queue.reset",
            {
                "day": day,
                "channel": "system",
                "actor_name": "Sistema",
                "affected": affected,
            },
        )
    for r in reset:
        r.data = {
            **r.data,
            "status": "out",
            "position": 0,
            "day": day,
            "last_event_id": None,
        }
    return day


def queue_records(db, access, store):
    settings = config(store)
    current = rows(db, access, "queue")
    day = queue_day(db, access, store, current, settings)
    return current, settings, day


def snapshot(data):
    return {"status": data["status"], "position": data["position"], "day": data["day"]}


def people(current):
    return [
        {
            "id": r.id,
            "subject": r.source_id,
            "name": r.data["name"],
            **snapshot(r.data),
            "last_event_id": r.data.get("last_event_id"),
        }
        for r in sorted(current, key=lambda r: (r.data["position"], r.source_id))
        if r.data["status"] != "out"
    ]


def event_query(access):
    return select(Event).where(
        Event.tenant_id == access.tenant_id,
        Event.store_id == access.store_id,
        Event.kind.like("queue.%"),
    )


def latest_order_event(db, access, store):
    event_id = store.settings.get("queue_last_action_id")
    if event_id:
        return db.scalar(event_query(access).where(Event.id == event_id))
    return None


def remember_action(store, event_id):
    store.settings = {**store.settings, "queue_last_action_id": event_id}


def reversible(event, day):
    return (
        event is not None
        and event.kind.removeprefix("queue.") in TRANSITIONS
        and "before" in event.data
        and event.data.get("day") == day
    )


def request_key(access, key, session):
    return (
        "queue:"
        + sha256(
            "\0".join(
                (access.store_id, access.subject, session.id if session else "", key)
            ).encode()
        ).hexdigest()
    )


def duplicate(db, access, raw_key, action, subject, data, session=None):
    key = request_key(access, raw_key, session)
    prior = db.scalar(event_query(access).where(Event.idempotency_key == key))
    if not prior and not session:
        # Preserve retries for direct API operations created by the previous queue.
        prior = db.scalar(event_query(access).where(Event.idempotency_key == raw_key))
    if prior and (
        prior.kind != "queue." + action
        or prior.subject != subject
        or prior.data.get("actor") != access.subject
        or any(prior.data.get(name) != value for name, value in data.items())
    ):
        raise HTTPException(409, "Esta solicitação já foi usada para outra ação")
    return key, prior


def outcome_details(payload, settings):
    if payload.config_version != settings["version"]:
        raise HTTPException(
            409, "Os motivos mudaram. Confira a configuração e tente novamente"
        )
    reason = next(
        (r for r in settings["reasons"] if r["id"] == payload.reason_id), None
    )
    if not reason:
        raise HTTPException(422, "Selecione um motivo de atendimento")
    if reason["note_mode"] == "required" and not payload.note:
        raise HTTPException(422, "Preencha a observação para este motivo")
    if reason["note_mode"] == "disabled" and payload.note:
        raise HTTPException(422, "Este motivo não aceita observação")
    rotation = reason["rotation"] or (
        "move_end" if settings["strategy"] == "round_robin" else "keep_position"
    )
    return {
        "label": reason["label"],
        "success": reason["success"],
        "rotation": rotation,
    }


def apply_transition(db, access, store, payload, key, team, session=None):
    subject = payload.subject or access.subject
    if access.own_only and (subject != access.subject or payload.action == "override"):
        raise HTTPException(403, "Sem permissão para esta ação")
    if subject not in team:
        raise HTTPException(422, "Colaborador não pertence à loja")
    board = isinstance(payload, BoardCommand)
    visible = eligible_sellers(team, access) if board else team
    if subject not in visible:
        raise HTTPException(422, "Colaborador não habilitado para a fila")
    if payload.action in ("lost", "override") and not payload.reason:
        raise HTTPException(422, "Informe o motivo")
    action = payload.action
    request_details = {"reason": payload.reason}
    if action == "outcome":
        if payload.reason:
            raise HTTPException(422, "Use o campo de observação")
        request_details.update(
            reason_id=payload.reason_id,
            note=payload.note,
            config_version=payload.config_version,
        )
    if board:
        request_details.update(
            day=payload.day, previous_event_id=payload.expected_event_id
        )
    key, prior = duplicate(db, access, key, action, subject, request_details, session)
    if prior:
        return {"ok": True, "event_id": prior.id}

    current, settings, day = queue_records(db, access, store)
    r = next((r for r in current if r.source_id == subject), None)
    if board and (
        payload.day != day
        or payload.expected_event_id != (r.data.get("last_event_id") if r else None)
    ):
        raise HTTPException(409, "A fila mudou. Confira a ordem e tente novamente")

    if action in ("sale", "lost") and store.settings.get("queue", {}).get("reasons"):
        raise HTTPException(
            422, "Atualize a tela e use um motivo de atendimento configurado"
        )
    outcome = outcome_details(payload, settings) if action == "outcome" else None
    before = snapshot(r.data) if r else {"status": "out", "position": 0, "day": day}
    after = before.copy()
    status = before["status"]
    tail = max((r.data["position"] for r in current), default=0) + 1
    if action == "checkin":
        if status != "out":
            raise HTTPException(409, "Já está na fila")
        after.update(status="waiting", position=tail)
    elif status == "out":
        raise HTTPException(409, "Faça check-in primeiro")
    elif action == "checkout":
        after["status"] = "out"
    elif action == "pause" and status == "waiting":
        after["status"] = "paused"
    elif action == "resume" and status == "paused":
        after["status"] = "waiting"
        if settings["pause_behavior"] == "move_end":
            after["position"] = tail
    elif action in ("sale", "lost", "outcome", "override") and status == "waiting":
        first = min(
            (
                r
                for r in current
                if r.data["status"] == "waiting" and r.source_id in visible
            ),
            key=lambda r: (r.data["position"], r.source_id),
        )
        if action != "override" and first.source_id != subject:
            raise HTTPException(409, "Aguarde sua vez")
        if (
            action == "override"
            or (outcome["rotation"] if outcome else settings[action + "_behavior"])
            == "move_end"
        ):
            after["position"] = tail
    else:
        raise HTTPException(409, "Esta ação não está disponível neste estado")

    name = team[subject][0].name
    e = queue_event(
        db,
        access,
        action,
        {
            **request_details,
            "day": day,
            "name": name,
            "before": before,
            "after": after,
            "actor_name": actor_name(team, access, session),
            **({"outcome": outcome} if outcome else {}),
        },
        subject=subject,
        key=key,
        session=session,
    )
    db.flush()
    if not r:
        r = Record(
            tenant_id=access.tenant_id,
            store_id=access.store_id,
            kind="queue",
            source_id=subject,
        )
        db.add(r)
    r.data = {**after, "subject": subject, "name": name, "last_event_id": e.id}
    remember_action(store, e.id)
    return {"ok": True, "event_id": e.id}


def undo_transition(db, access, store, payload, key, team, session=None):
    original = db.scalar(event_query(access).where(Event.id == payload.event_id))
    if not original:
        raise HTTPException(404, "Ação não encontrada")
    if access.own_only and original.subject != access.subject:
        raise HTTPException(403, "Sem permissão para esta ação")
    details = {"reverts_event_id": original.id, "reason": payload.reason}
    key, prior = duplicate(
        db, access, key, "revert", original.subject, details, session
    )
    if prior:
        return {"ok": True, "event_id": prior.id}
    current, _, day = queue_records(db, access, store)
    latest = latest_order_event(db, access, store)
    if latest != original or not reversible(original, day):
        raise HTTPException(409, "Só a última ação da fila pode ser desfeita")
    r = next((r for r in current if r.source_id == original.subject), None)
    if not r or r.data.get("last_event_id") != original.id:
        raise HTTPException(409, "A fila mudou desde esta ação")
    if original.subject not in eligible_sellers(team, access):
        raise HTTPException(409, "O colaborador não está mais habilitado para a fila")
    e = queue_event(
        db,
        access,
        "revert",
        {
            **details,
            "day": day,
            "name": r.data["name"],
            "reverts_action": original.kind.removeprefix("queue."),
            "before": snapshot(r.data),
            "after": original.data["before"],
            "actor_name": actor_name(team, access, session),
        },
        subject=original.subject,
        key=key,
        session=session,
    )
    db.flush()
    r.data = {**r.data, **original.data["before"], "last_event_id": e.id}
    remember_action(store, None)
    return {"ok": True, "event_id": e.id}


@router.get("")
def queue(store_id: str, c=Depends(identity)):
    access = authorize(c, store_id, "queue:read")
    with tenant_session(access, write=True) as db:
        current, settings, _ = queue_records(db, access, lock_store(db, access))
        return {"config": settings, "people": people(current)}


@router.get("/config")
def read_config(store_id: str, c=Depends(identity)):
    access = manage(c, store_id)
    with tenant_session(access) as db:
        return config(db.get(Store, access.store_id))


@router.put("/config")
def write_config(store_id: str, payload: ConfigInput, c=Depends(identity)):
    access = manage(c, store_id)
    with tenant_session(access, write=True) as db:
        store = lock_store(db, access)
        before = config(store)
        changes = payload.model_dump(exclude={"version"}, exclude_unset=True)
        # Preserve the old configuration contract until a store saves its reason list.
        explicit_reasons = "reasons" in changes or "reasons" in store.settings.get(
            "queue", {}
        )
        after = {**before, **changes}
        if not explicit_reasons:
            after["reasons"] = legacy_reasons(after)
        if before == after:
            return {"ok": True, "version": before["version"]}
        if payload.version is not None and payload.version != before["version"]:
            raise HTTPException(409, "A configuração mudou. Recarregue antes de salvar")
        current, _, _ = queue_records(db, access, store)
        after["version"] += 1
        store.settings = {
            **store.settings,
            "queue": {
                k: v for k, v in after.items() if k != "reasons" or explicit_reasons
            },
            "queue_last_action_id": None,
        }
        queue_event(
            db,
            access,
            "config",
            {
                "before": before,
                "after": after,
                "actor_name": members(db, access)[access.subject][0].name,
            },
        )
        queue_day(db, access, store, current, after)
        return {"ok": True, "version": after["version"]}


def history_page(db, query, cursor, *, shared=False):
    if cursor:
        previous = db.scalar(query.where(Event.id == cursor))
        if not previous:
            raise HTTPException(422, "Página do histórico inválida")
        query = query.where(
            tuple_(Event.created_at, Event.id) < (previous.created_at, previous.id)
        )
    events = db.scalars(
        query.order_by(Event.created_at.desc(), Event.id.desc()).limit(26)
    ).all()
    return {
        "events": [
            {
                "id": event.id,
                "action": event.kind.removeprefix("queue."),
                "created_at": event.created_at,
                **(
                    {"data": shared_history_details(event.data)}
                    if shared
                    else {"data": event.data, "subject": event.subject}
                ),
            }
            for event in events[:25]
        ],
        "next_cursor": events[24].id if len(events) > 25 else None,
    }


def shared_history_details(data):
    # The shared screens can show the operational record without customer notes or credentials.
    details = {
        key: data[key]
        for key in ("name", "actor_name", "channel", "reverts_action")
        if key in data
    }
    if outcome := data.get("outcome"):
        details["outcome"] = {"label": outcome["label"], "success": outcome["success"]}
    if affected := data.get("affected"):
        details["affected"] = [{"name": seller["name"]} for seller in affected]
    return details


def daily_history(db, access, store, cursor):
    _, _, day = queue_records(db, access, store)
    kinds = ["queue." + action for action in (*TRANSITIONS, "reset", "revert")]
    query = event_query(access).where(
        Event.kind.in_(kinds), Event.data["day"].as_string() == day
    )
    return {"day": day, **history_page(db, query, cursor, shared=True)}


@router.get("/history")
def history(
    store_id: str,
    cursor: str | None = Query(default=None, max_length=36),
    c=Depends(identity),
):
    access = manage(c, store_id)
    with tenant_session(access) as db:
        return history_page(db, event_query(access), cursor)


@router.post("")
def queue_command(
    store_id: str,
    payload: Command,
    idempotency_key: str = Header(min_length=8, max_length=100),
    c=Depends(identity),
):
    access = authorize(c, store_id, "queue:write")
    with tenant_session(access, write=True) as db:
        store = lock_store(db, access)
        return apply_transition(
            db, access, store, payload, idempotency_key, members(db, access)
        )


@router.get("/board")
def read_board(store_id: str, response: Response, c=Depends(identity)):
    access = authorize(c, store_id, "queue:write")
    with tenant_session(access, write=True) as db:
        store = lock_store(db, access)
        response.headers["Cache-Control"] = "no-store"
        return board_view(db, access, store, None, members(db, access))


@router.post("/board")
def board_command(
    store_id: str,
    payload: BoardCommand,
    idempotency_key: str = Header(min_length=8, max_length=100),
    c=Depends(identity),
):
    access = authorize(c, store_id, "queue:write")
    with tenant_session(access, write=True) as db:
        store = lock_store(db, access)
        return apply_transition(
            db, access, store, payload, idempotency_key, members(db, access)
        )


@router.post("/board/revert")
def board_revert(
    store_id: str,
    payload: Revert,
    idempotency_key: str = Header(min_length=8, max_length=100),
    c=Depends(identity),
):
    access = authorize(c, store_id, "queue:write")
    with tenant_session(access, write=True) as db:
        store = lock_store(db, access)
        return undo_transition(
            db, access, store, payload, idempotency_key, members(db, access)
        )


@router.get("/metrics")
def queue_metrics(
    store_id: str,
    response: Response,
    start: date | None = None,
    end: date | None = None,
    c=Depends(identity),
):
    access = authorize(c, store_id, "queue:write")
    with tenant_session(access) as db:
        store = db.get(Store, access.store_id)
        zone = ZoneInfo(store.timezone)
        today = now().astimezone(zone).date()
        start = start or today.replace(day=1)
        end = end or today
        if not 0 <= (end - start).days <= 366 or end == date.max:
            raise HTTPException(422, "Selecione um intervalo válido de até 366 dias")
        lower = datetime.combine(start, time.min, zone)
        upper = datetime.combine(end + timedelta(days=1), time.min, zone)
        reverted = aliased(Event)
        active_outcomes = (
            ~select(reverted.id)
            .where(
                reverted.tenant_id == Event.tenant_id,
                reverted.store_id == Event.store_id,
                reverted.kind == "queue.revert",
                reverted.created_at >= lower,
                reverted.data["reverts_event_id"].as_string() == Event.id,
            )
            .exists()
        )
        outcome = Event.data["outcome"]
        label = case(
            (Event.kind == "queue.sale", "Venda"),
            (Event.kind == "queue.lost", "Sem venda (histórico)"),
            else_=outcome["label"].as_string(),
        )
        success = case(
            (Event.kind == "queue.outcome", outcome["success"].as_boolean()),
            else_=Event.kind == "queue.sale",
        )
        query = (
            select(
                label.label("label"),
                success.label("success"),
                func.count().label("count"),
            )
            .where(
                Event.tenant_id == access.tenant_id,
                Event.store_id == access.store_id,
                Event.kind.in_(("queue.outcome", "queue.sale", "queue.lost")),
                Event.created_at >= lower,
                Event.created_at < upper,
                active_outcomes,
            )
            .group_by(label, success)
            .order_by(func.count().desc(), label, success.desc())
        )
        if access.own_only:
            query = query.where(Event.subject == access.subject)
        reasons = [dict(row) for row in db.execute(query).mappings()]
    response.headers["Cache-Control"] = "no-store"
    return {
        "reasons": reasons,
        "total": sum(reason["count"] for reason in reasons),
        "successes": sum(reason["count"] for reason in reasons if reason["success"]),
        "start": start,
        "end": end,
    }


def eligible_sellers(team, access):
    return {
        subject: memberships[0].name
        for subject, memberships in team.items()
        if set(
            effective_permissions(
                memberships, access.tenant_id, access.store_id, ["queue"]
            )
        )
        & {"queue:self", "queue:write"}
    }


def floor_member(db, access, team, store):
    tenant = db.get(Tenant, access.tenant_id)
    if access.subject not in team or "queue" not in tenant.modules:
        raise HTTPException(403, "Sua conta não tem acesso à Lista da vez desta loja")
    if not config(store)["floor_enabled"]:
        raise HTTPException(403, "A tela da loja está desabilitada")


def in_terminal(db, access, store):
    # The enrolled attendance terminal checks its own credential and enablement.
    settings = config(store)
    return (
        settings["floor_enabled"]
        and settings["in_attendance_terminal"]
        and "queue" in db.get(Tenant, access.tenant_id).modules
    )


def floor_credentials(store_id: str, authorization: str = Header(default="")):
    prefix = "Bearer floor."
    if not authorization.startswith(prefix) or len(authorization) != len(prefix) + 43:
        raise HTTPException(401, "Entre para abrir a Lista da vez")
    with Session() as db:
        store = db.get(Store, store_id)
        if not store:
            raise HTTPException(401, "Sessão da loja inválida ou expirada")
        return Access(store.tenant_id, store_id, "", "", False), sha256(
            authorization[len(prefix) :].encode()
        ).hexdigest()


def floor_context(db, credentials):
    access, digest = credentials
    store = lock_store(db, access)
    session = db.scalar(
        select(Record).where(
            Record.tenant_id == access.tenant_id,
            Record.store_id == access.store_id,
            Record.kind == FLOOR_SESSION,
            Record.source_id == digest,
        )
    )
    if not session or datetime.fromisoformat(session.data["expires_at"]) <= now():
        raise HTTPException(401, "Sessão da loja inválida ou expirada")
    access.subject = session.data["subject"]
    team = members(db, access)
    floor_member(db, access, team, store)
    return access, store, session, team


@router.post("/floor/session")
def start_floor(store_id: str, response: Response, c=Depends(identity)):
    with Session() as db:
        store = db.get(Store, store_id)
        if not store:
            raise HTTPException(
                403, "Sua conta não tem acesso à Lista da vez desta loja"
            )
        access = Access(store.tenant_id, store.id, c["sub"], "", False)
    with tenant_session(access, write=True) as db:
        store = lock_store(db, access)
        team = members(db, access)
        floor_member(db, access, team, store)
        issued = now()
        db.execute(
            delete(Record).where(
                Record.tenant_id == access.tenant_id,
                Record.store_id == access.store_id,
                Record.kind == FLOOR_SESSION,
                Record.updated_at <= issued - SESSION_DURATION,
            )
        )
        token = token_urlsafe(32)
        session = Record(
            id=uid(),
            tenant_id=access.tenant_id,
            store_id=store_id,
            kind=FLOOR_SESSION,
            source_id=sha256(token.encode()).hexdigest(),
            updated_at=issued,
            data={
                "subject": access.subject,
                "name": team[access.subject][0].name,
                "expires_at": (issued + SESSION_DURATION).isoformat(),
            },
        )
        db.add(session)
        queue_event(
            db,
            access,
            "login",
            {"expires_at": session.data["expires_at"]},
            session=session,
        )
    response.headers["Cache-Control"] = "no-store"
    return {"token": "floor." + token}


def board_view(db, access, store, session, team):
    current, settings, day = queue_records(db, access, store)
    latest = latest_order_event(db, access, store)
    roster = eligible_sellers(team, access)
    active = [
        {**p, "name": roster[p["subject"]]}
        for p in people(current)
        if p["subject"] in roster
    ]
    latest_ids = {r.source_id: r.data.get("last_event_id") for r in current}
    return {
        "store_name": store.name,
        "timezone": store.timezone,
        "day": day,
        "people": active,
        "operator": session.data["name"] if session else None,
        "own_subject": access.subject if access.own_only else None,
        "floor_enabled": settings["floor_enabled"],
        "reasons": settings["reasons"],
        "config_version": settings["version"],
        "lost_reasons": settings["lost_reasons"],
        "roster": [
            {
                "subject": subject,
                "name": name,
                "last_event_id": latest_ids.get(subject),
            }
            for subject, name in sorted(
                roster.items(), key=lambda pair: pair[1].casefold()
            )
            if not access.own_only or subject == access.subject
        ],
        "undo": {
            "id": latest.id,
            "action": latest.kind.removeprefix("queue."),
            "name": latest.data["name"],
            **(
                {"label": latest.data["outcome"]["label"]}
                if "outcome" in latest.data
                else {}
            ),
        }
        if reversible(latest, day)
        and latest.subject in roster
        and (not access.own_only or latest.subject == access.subject)
        else None,
    }


@router.get("/floor")
def floor_state(response: Response, credentials=Depends(floor_credentials)):
    with tenant_session(credentials[0], write=True) as db:
        response.headers["Cache-Control"] = "no-store"
        return board_view(db, *floor_context(db, credentials))


@router.get("/floor/history")
def floor_history(
    response: Response,
    cursor: str | None = Query(default=None, max_length=36),
    credentials=Depends(floor_credentials),
):
    with tenant_session(credentials[0], write=True) as db:
        access, store, _, _ = floor_context(db, credentials)
        response.headers["Cache-Control"] = "no-store"
        return daily_history(db, access, store, cursor)


@router.post("/floor")
def floor_command(
    payload: BoardCommand,
    idempotency_key: str = Header(min_length=8, max_length=100),
    credentials=Depends(floor_credentials),
):
    with tenant_session(credentials[0], write=True) as db:
        access, store, session, team = floor_context(db, credentials)
        return apply_transition(
            db, access, store, payload, idempotency_key, team, session
        )


@router.post("/floor/revert")
def floor_revert(
    payload: Revert,
    idempotency_key: str = Header(min_length=8, max_length=100),
    credentials=Depends(floor_credentials),
):
    with tenant_session(credentials[0], write=True) as db:
        access, store, session, team = floor_context(db, credentials)
        return undo_transition(
            db, access, store, payload, idempotency_key, team, session
        )


@router.delete("/floor/session")
def end_floor(credentials=Depends(floor_credentials)):
    with tenant_session(credentials[0], write=True) as db:
        access, _, session, _ = floor_context(db, credentials)
        queue_event(db, access, "logout", {}, session=session)
        db.delete(session)
    return {"ok": True}
