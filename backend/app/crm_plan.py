"""Work queue and the contact policy shared by planning and dispatch."""

from collections import defaultdict
from datetime import datetime, time, timedelta
from itertools import batched
from math import ceil
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import or_, select, text

from .auth import identity, store_access
from .bi.api import private
from .crm_customers import (
    STORE_PATH,
    crm_access,
    customer,
    phone_owners,
    phones,
    record,
    save_record,
    source_context,
    team,
)
from .crm_models import Conversation, Message
from .db import Event, Store, now, tenant_session
from .operations import audit, lock_store
from .crm_plan_reads import PLAN_BATCH, candidates, plan_cards, work_calendar

router = APIRouter(prefix=STORE_PATH)
OUTCOMES = {
    "contacted": "Contato registrado",
    "resolved": "Solicitação resolvida",
    "not_now": "Sem interesse agora",
    "opt_out": "Não deseja receber promoções",
}


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start_hour: int = Field(9, ge=0, le=23)
    end_hour: int = Field(19, ge=1, le=24)
    work_days: set[int] = Field(
        default_factory=lambda: {0, 1, 2, 3, 4, 5}, min_length=1, max_length=7
    )
    minimum_gap_days: int = Field(7, ge=1, le=90)
    promotional_30_days: int = Field(2, ge=0, le=10)
    daily_cap: int = Field(12, ge=0, le=50)
    weekly_cap: int = Field(48, ge=0, le=250)
    cold_start: int = Field(4, ge=0, le=25)

    @model_validator(mode="after")
    def validate_window(self):
        if self.start_hour >= self.end_hour or any(
            day not in range(7) for day in self.work_days
        ):
            raise ValueError("Defina um horário válido e os dias de atendimento")
        return self


def policy_for(store):
    return Policy.model_validate(store.settings.get("crm_contact_policy", {}))


def open_hours(policy, local):
    return (
        local.weekday() in policy.work_days
        and policy.start_hour <= local.hour < policy.end_hour
    )


def phone_key(phone):
    return f"phone:{phone}" if phone else None


def opt_out_query(access):
    return select(Message.dedupe_key, Message.store_id, Message.customer_id).where(
        Message.tenant_id == access.tenant_id,
        Message.direction == "inbound",
        Message.intent == "opt_out",
    )


def promotional_phone_gate(
    phone_counts, contact_phones, opt_out_phones, customer_opt_out
):
    if customer_opt_out or any(
        phone_key(phone) in opt_out_phones for phone in contact_phones
    ):
        return "O destinatário pediu para interromper promoções no WhatsApp"
    if not any(phone_counts.get(phone) == 1 for phone in contact_phones):
        return "Revise os telefones compartilhados na origem ERP"
    return None


def recent_promotions(
    db, access, instant, gap_days, *, keys=None, customer_id=None, skip_id=None
):
    filters = [
        Message.tenant_id == access.tenant_id,
        Message.direction == "outbound",
        Message.intent == "promotion",
        Message.status.not_in(("rejected", "failed")),
        Message.created_at > instant - timedelta(days=max(30, gap_days)),
    ]
    if keys is not None:
        filters.append(
            or_(
                Message.dedupe_key.in_(keys),
                (Message.store_id == access.store_id)
                & (Message.customer_id == customer_id),
            )
        )
    if skip_id:
        filters.append(Message.id != skip_id)
    return db.execute(
        select(
            Message.dedupe_key,
            Message.store_id,
            Message.customer_id,
            Message.created_at,
        )
        .where(*filters)
        .order_by(Message.created_at.desc())
        .limit(10)
    ).all()


def promotion_block(policy, local, row, state, action, recent, *, check_hours=True):
    if action.get("opt_out") or state.get("opt_out"):
        return "Cliente não deseja receber promoções"
    if state.get("invalid") or not phones(row["attributes"]):
        return "Telefone autorizado indisponível"
    if row["attributes"].get("whatsapp_consent") is not True:
        return "Sem autorização explícita para WhatsApp no ERP"
    if check_hours and not open_hours(policy, local):
        return "Fora do horário de contato da loja"
    if (
        action.get("deferred_until")
        and datetime.fromisoformat(action["deferred_until"]) > local
    ):
        return "Contato adiado pela equipe"
    if state.get("next_at") and datetime.fromisoformat(state["next_at"]) > local:
        return "Aguarde o retorno combinado"
    if (
        not policy.promotional_30_days
        or sum(at > local - timedelta(days=30) for at in recent)
        >= policy.promotional_30_days
    ):
        return "Limite de promoções em 30 dias atingido"
    last = max(recent, default=None)
    if state.get("last_at"):
        previous = datetime.fromisoformat(state["last_at"])
        last = max(last, previous) if last else previous
    if last and last > local - timedelta(days=policy.minimum_gap_days):
        return "Intervalo mínimo desde o último contato"
    return None


@router.get("/configuration")
def configuration(store_id: str, response: Response, claims=Depends(identity)):
    access = crm_access(claims, store_id)
    private(response)
    with tenant_session(access) as db:
        store = db.get(Store, access.store_id)
        _, grants = store_access(claims, store_id)
        from .crm_models import EnrichmentAccount
        from .crm_providers import model_missing
        from .integrations.bigdatacorp import platform_ready

        model_ready = not model_missing()
        enrichment_allowed = "crm:enrich" in grants
        account = (
            db.get(EnrichmentAccount, access.tenant_id) if enrichment_allowed else None
        )

        return {
            "subject": access.subject,
            "manage": not access.own_only,
            "team": team(db, access) if not access.own_only else {},
            "policy": policy_for(store),
            "timezone": store.timezone,
            "enrichment": enrichment_allowed,
            "enrichment_available": bool(
                platform_ready() and account and account.enabled and account.credentials
            ),
            "draft_configured": bool(store.settings.get("crm_drafts_enabled")),
            "draft_available": model_ready,
            "draft_enabled": model_ready
            and store.settings.get("crm_drafts_enabled") is True,
        }


@router.put("/policy")
def update_policy(store_id: str, value: Policy, claims=Depends(identity)):
    access = crm_access(claims, store_id, manage=True)
    with tenant_session(access, write=True) as db:
        store = lock_store(db, access)
        store.settings = {
            **store.settings,
            "crm_contact_policy": value.model_dump(mode="json"),
        }
        audit(db, access, "crm.policy_changed", value.model_dump(mode="json"))
    return {"ok": True}


def capacity(historical, future, completed, local, policy):
    today = local.date()
    monday = today - timedelta(days=today.weekday())
    observed = sum(completed.get(day, 0) for day in historical)
    estimate = (
        ceil(observed / len(historical))
        if observed >= 3 and historical
        else policy.cold_start
    )
    daily = min(estimate, policy.daily_cap)
    used_week = sum(count for day, count in completed.items() if monday <= day <= today)
    remaining_week = max(0, policy.weekly_cap - used_week)
    available = {}
    for day in sorted(day for day in future if day < monday + timedelta(days=7)):
        free = min(max(0, daily - completed.get(day, 0)), remaining_week)
        available[day] = free
        remaining_week -= free
    return {
        "daily": daily,
        "weekly": policy.weekly_cap,
        "observed": observed,
        "working_days": len(historical),
        "completed_today": completed.get(today, 0),
        "completed_week": used_week,
        "available": available,
    }


def plan_capacities(db, access, subjects, local, policy):
    calendar, completed = work_calendar(db, access, subjects, local)
    today = local.date()
    start = today - timedelta(days=28)
    before = {start + timedelta(days=i) for i in range(28)}
    after = {today + timedelta(days=i) for i in range(7)}
    default_before = {day for day in before if day.weekday() in policy.work_days}
    default_after = {day for day in after if day.weekday() in policy.work_days}
    values = {}
    for subject in subjects:
        schedule = calendar.get(subject, set())
        historical = schedule & before or default_before
        future = (schedule & after or default_after) & default_after
        values[subject] = capacity(
            historical, future, completed.get(subject, {}), local, policy
        )
    return values


def contact_history(db, access, local, policy, phone_keys, customer_ids):
    """Only dates relevant to the batch and up to the largest promotional cap."""
    params = {
        "tenant": access.tenant_id,
        "store": access.store_id,
        "phones": sorted(phone_keys),
        "customers": sorted(customer_ids),
        "since": local - timedelta(days=max(30, policy.minimum_gap_days)),
    }

    def lookup(kind, keys, predicate):
        return f"""
        SELECT target.key, target.kind, attempts.created_at, opted.out
        FROM (
            SELECT unnest(CAST(:{keys} AS text[])) AS key, '{kind}' AS kind
        ) target
        LEFT JOIN LATERAL (
            SELECT DISTINCT m.created_at
            FROM crm_messages m
            WHERE m.tenant_id=:tenant AND m.direction='outbound' AND m.intent='promotion'
              AND m.status NOT IN ('rejected','failed') AND m.created_at>:since
              AND {predicate}
            ORDER BY m.created_at DESC LIMIT 10
        ) attempts ON true
        LEFT JOIN LATERAL (
            SELECT true AS out FROM crm_messages m WHERE m.tenant_id=:tenant
              AND m.direction='inbound' AND m.intent='opt_out'
              AND {predicate}
            LIMIT 1
        ) opted ON true
        """

    query = (
        lookup("phone", "phones", "m.dedupe_key=target.key")
        + " UNION ALL "
        + lookup(
            "customer", "customers", "m.customer_id=target.key AND m.store_id=:store"
        )
    )
    recent, opt_out = defaultdict(set), set()
    for key, kind, at, blocked in db.execute(text(query), params):
        if at:
            recent[kind, key].add(at)
        if blocked:
            opt_out.add((kind, key))
    return recent, opt_out


def plan_items(db, access, source, batch, local, policy, subjects):
    cards = plan_cards(db, access, source, [row.id for row in batch if row.resolved])
    by_id = {
        row.id: phones(cards[row.id].attributes)
        for row in batch
        if row.rank and row.id in cards
    }
    eligible = {
        row.id
        for row in batch
        if by_id.get(row.id)
        and cards[row.id].attributes.get("whatsapp_consent") is True
        and not (
            row.action.get("opt_out")
            or row.state.get("opt_out")
            or row.state.get("invalid")
        )
    }
    numbers = {phone for item_id in eligible for phone in by_id[item_id]}
    counts = phone_owners(db, access, source, numbers)
    recent, opt_out = (
        contact_history(
            db, access, local, policy, {phone_key(phone) for phone in numbers}, eligible
        )
        if eligible
        else ({}, set())
    )
    for row in batch:
        if row.resolved and row.id not in cards:
            continue
        contact_phones = by_id.get(row.id, [])
        blocked = None
        if row.rank:
            recorded = set(recent.get(("customer", row.id), ()))
            opt_out_phones = set()
            for phone in contact_phones:
                key = phone_key(phone)
                recorded.update(recent.get(("phone", key), ()))
                if ("phone", key) in opt_out:
                    opt_out_phones.add(key)
            blocked = promotion_block(
                policy,
                max(local, row.due),
                {"attributes": cards[row.id].attributes},
                row.state,
                row.action,
                recorded,
            )
            if blocked in (None, "Fora do horário de contato da loja"):
                blocked = (
                    promotional_phone_gate(
                        counts,
                        contact_phones,
                        opt_out_phones,
                        ("customer", row.id) in opt_out,
                    )
                    or blocked
                )
            if (
                row.rank == 2
                and blocked
                and blocked != "Fora do horário de contato da loja"
            ):
                continue
        yield (
            row.rank,
            contact_phones,
            {
                "id": row.id,
                "name": cards[row.id].name if row.resolved else row.name,
                "assignee": row.assignee,
                "assignee_name": subjects[row.assignee],
                "reason": row.reason,
                "due": row.due,
                "conversation_id": row.conversation_id,
                "block": blocked,
                "scheduled": row.rank == 1,
                "resolved_customer": row.resolved,
            },
        )


def remaining_work(work, promotional_slots):
    for row in work:
        if row.rank < 2 or promotional_slots[row.assignee]:
            yield row
        elif not any(promotional_slots[subject] for subject in row.promo_staff):
            break


@router.get("/plan")
def action_plan(
    store_id: str,
    response: Response,
    view: Literal["day", "week"] = "day",
    assignee: str = Query("", max_length=200),
    offset: int = Query(0, ge=0, le=100000),
    limit: int = Query(40, ge=1, le=40),
    claims=Depends(identity),
):
    access = crm_access(claims, store_id)
    private(response)
    with tenant_session(access, repeatable_read=True) as db:
        db.execute(text("SET LOCAL jit=off"))
        db.execute(text("SET LOCAL cursor_tuple_fraction=1"))
        store, source = source_context(db, access)
        local = now().astimezone(ZoneInfo(store.timezone))
        today = local.date()
        last = today if view == "day" else today + timedelta(days=6 - today.weekday())
        horizon = datetime.combine(last, time.max, local.tzinfo)
        subjects = team(db, access)
        assignee = access.subject if access.own_only else assignee
        if assignee and assignee not in subjects:
            raise HTTPException(404, "Responsável fora desta loja")
        if assignee:
            subjects = {assignee: subjects[assignee]}
        policy = policy_for(store)
        capacities = plan_capacities(db, access, subjects, local, policy)
        selected, overflow, planned_phones = [], [], set()
        selected_count = overflow_count = 0
        end = offset + limit
        promo_slots = {
            subject: sum(
                free
                for day, free in data["available"].items()
                if day <= last and (day != today or local.hour < policy.end_hour)
            )
            for subject, data in capacities.items()
        }
        slots = {
            subject: dict(data["available"]) for subject, data in capacities.items()
        }
        remaining = sum(
            free
            for calendar in slots.values()
            for day, free in calendar.items()
            if day <= last
        )
        enabled = {
            subject
            for subject, free in promo_slots.items()
            if free and policy.promotional_30_days
        }
        with candidates(
            db, access, source, subjects, assignee, local, horizon, enabled
        ) as work:
            for batch in batched(remaining_work(work, promo_slots), PLAN_BATCH):
                for rank, contact_phones, item in plan_items(
                    db,
                    access,
                    source,
                    batch,
                    local,
                    policy,
                    subjects,
                ):
                    subject_slots = slots[item["assignee"]]
                    first_day = max(today, item["due"].astimezone(local.tzinfo).date())
                    next_day = next(
                        (
                            day
                            for day, free in subject_slots.items()
                            if free
                            and first_day <= day <= last
                            and (
                                rank != 2
                                or day != today
                                or local.hour < policy.end_hour
                            )
                        ),
                        None,
                    )
                    conflict = rank > 0 and any(
                        phone in planned_phones for phone in contact_phones
                    )
                    if next_day and not conflict:
                        subject_slots[next_day] -= 1
                        remaining -= 1
                        if next_day > today or local.hour < policy.end_hour:
                            promo_slots[item["assignee"]] -= 1
                        if rank > 0:
                            planned_phones.update(contact_phones)
                        if offset <= selected_count < end:
                            selected.append({**item, "day": next_day})
                        selected_count += 1
                    elif rank < 2:
                        if offset <= overflow_count < end:
                            overflow.append(
                                {
                                    **item,
                                    "block": "Outro contato usa este telefone"
                                    if conflict
                                    else item["block"],
                                }
                            )
                        overflow_count += 1
                    if (rank == 2 and selected_count > end) or (
                        overflow_count > end and (selected_count > end or not remaining)
                    ):
                        break
                if (
                    overflow_count > end and (selected_count > end or not remaining)
                ) or (batch[-1].rank == 2 and selected_count > end):
                    break
        return {
            "items": selected,
            "overflow": overflow,
            "more": max(selected_count, overflow_count) > end and end <= 100000,
            "capacities": capacities,
            "today": today,
            "through": last,
            "quiet": not open_hours(policy, local),
        }


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["complete", "defer", "schedule"]
    outcome: Literal["contacted", "resolved", "not_now", "opt_out"] | None = None
    at: datetime | None = None


@router.post("/plan/{item_id}")
def act(
    store_id: str,
    item_id: str,
    value: Action,
    claims=Depends(identity),
    idempotency_key: str = Header(min_length=8, max_length=100),
):
    access = crm_access(claims, store_id)
    with tenant_session(access, write=True) as db:
        store = lock_store(db, access)
        local = now().astimezone(ZoneInfo(store.timezone))
        existing = db.scalar(
            select(Event).where(
                Event.tenant_id == access.tenant_id,
                Event.idempotency_key == idempotency_key,
            )
        )
        payload = value.model_dump(mode="json")
        if existing:
            if (
                existing.store_id == store_id
                and existing.data.get("actor") == access.subject
                and (existing.data.get("customer_id"), existing.data.get("action"))
                == (item_id, payload)
            ):
                return {"ok": True}
            raise HTTPException(409, "Operação já utilizada")
        conversation = db.scalar(
            select(Conversation).where(
                Conversation.tenant_id == access.tenant_id,
                Conversation.store_id == store_id,
                Conversation.id == item_id,
                Conversation.customer_id.is_(None),
            )
        )
        if conversation:
            if access.own_only and conversation.assignee != access.subject:
                raise HTTPException(404, "Conversa fora da carteira autorizada")
            subject = conversation.assignee or access.subject
        else:
            _, source = source_context(db, access)
            row = customer(db, access, source, item_id, local.date())
            subject = row["assignee"] or access.subject
        previous = record(db, access, "crm_action", item_id)
        state = dict(previous.data) if previous else {}
        if value.mode == "complete":
            if value.outcome is None:
                raise HTTPException(422, "Registre o resultado")
            state.update(
                completed_at=local.isoformat(),
                outcome=value.outcome,
                deferred_until=None,
            )
            if (
                state.get("follow_up")
                and datetime.fromisoformat(state["follow_up"]) <= local
            ):
                state["follow_up"] = None
            if value.outcome == "opt_out":
                state["opt_out"] = True
        else:
            if (
                not value.at
                or value.at.tzinfo is None
                or not local < value.at <= local + timedelta(days=365)
            ):
                raise HTTPException(422, "Informe uma data futura com fuso horário")
            state["deferred_until" if value.mode == "defer" else "follow_up"] = (
                value.at.isoformat()
            )
        save_record(db, access, "crm_action", item_id, state)
        audit(
            db,
            access,
            "crm.action_completed"
            if value.mode == "complete"
            else "crm.action_scheduled",
            {"customer_id": item_id, "action": payload},
            key=idempotency_key,
            subject=subject,
        )
    return {"ok": True}
