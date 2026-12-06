"""Scoped inbox, dispatch reservations and authenticated delivery receipts."""

from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
import re
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import and_, or_, select, text
from starlette.concurrency import run_in_threadpool

from .auth import Access, identity
from .bi.api import private
from .crm_channels import (
    channel_query,
    channel_status,
    get_channel,
    provider_failure,
    update_waha,
)
from .crm_customers import (
    DIRECTORY_SCOPE,
    STORE_PATH,
    crm_access,
    customer,
    legacy_state,
    phone_number,
    phone_owners,
    phones,
    record,
    source_context,
    team,
)
from .crm_models import Channel, Conversation, Delivery, Message
from .crm_plan import (
    opt_out_query,
    phone_key,
    policy_for,
    promotion_block,
    recent_promotions,
)
from .crm_providers import (
    LANGUAGE,
    TEMPLATE_NAME,
    ProviderError,
    configured,
    credentials,
    provider_send,
    rate_card,
    template_page,
)
from .db import Session, Store, Tenant, now, tenant_session, uid
from .operations import audit, lock_store

router = APIRouter(prefix=STORE_PATH)
webhooks = APIRouter(prefix="/api/v1/crm/webhooks")
DELIVERY_ORDER = {
    "sending": 0,
    "uncertain": 0,
    "rejected": 0,
    "accepted": 1,
    "sent": 2,
    "failed": 3,
    "delivered": 4,
    "read": 5,
}
OPT_OUT = {
    "pare",
    "parar",
    "stop",
    "sair",
    "cancelar inscrição",
    "não quero receber mensagens",
    "não quero receber promoções",
    "não quero mais receber mensagens",
    "não quero mais receber promoções",
    "remova meu número",
}


def conversation_query(access):
    query = select(Conversation).where(
        Conversation.tenant_id == access.tenant_id,
        Conversation.store_id == access.store_id,
    )
    if access.own_only:
        query = query.where(Conversation.assignee == access.subject)
    return query


def get_conversation(db, access, conversation_id):
    row = db.scalar(
        conversation_query(access).where(Conversation.id == conversation_id)
    )
    if not row:
        raise HTTPException(404, "Conversa fora da carteira autorizada")
    if access.own_only and row.customer_id:
        store, source = source_context(db, access)
        customer(
            db,
            access,
            source,
            row.customer_id,
            now().astimezone(ZoneInfo(store.timezone)).date(),
        )
    return row


def belongs(access, model):
    return (model.tenant_id == access.tenant_id, model.store_id == access.store_id)


def wire_message(row):
    return {
        "id": row.id,
        "direction": row.direction,
        "body": row.body,
        "at": row.created_at,
        "status": row.status
        if row.status != "sending" or now() - row.created_at < timedelta(seconds=40)
        else "uncertain",
        "details": {
            key: value for key, value in row.details.items() if key != "fingerprint"
        },
    }


def wire_conversation(row, channel, customer_name=None):
    return {
        "id": row.id,
        "provider": channel.provider,
        "synthetic": bool(channel.settings.get("synthetic")),
        "status": channel_status(channel),
        "customer_id": row.customer_id,
        "title": customer_name
        or (f"+{row.phone}" if row.phone else "Contato do WhatsApp"),
        "phone": row.phone,
        "assignee": row.assignee,
        "last_at": row.last_at,
        "last_inbound": row.last_inbound,
        "last_reply": row.last_reply,
        "service_until": row.last_inbound + timedelta(hours=24)
        if row.last_inbound
        else None,
    }


INBOX_PAGE_SIZE = 50
THREAD_PAGE_SIZE = 40

INBOX_SQL = (
    """
    SELECT c.*, p.name AS customer_name
    FROM crm_conversations c
    LEFT JOIN LATERAL (
        SELECT id, name, external_id FROM crm_visible_customers
        WHERE id=c.customer_id AND """
    + DIRECTORY_SCOPE
    + """
        LIMIT 1
    ) p ON c.customer_id IS NOT NULL
    LEFT JOIN LATERAL (
        SELECT d.references->'seller'->>'external_id' AS seller
        FROM erp_documents d JOIN erp_source_records s ON s.id=d.id AND s.mapping_error IS NULL
          AND s.tenant_id=:tenant AND s.store_id=:store AND s.connection_id=:source AND s.resource='sales_orders'
        WHERE d.tenant_id=:tenant AND d.store_id=:store AND d.connection_id=:source
          AND d.party_external_id=p.external_id AND d.kind='sales_order' AND d.status<>'canceled'
          AND d.total>0 AND d.currency='BRL' AND d.business_date<=:today
        ORDER BY d.business_date DESC,d.id DESC LIMIT 1
    ) latest ON :own AND p.id IS NOT NULL
    LEFT JOIN records owner ON :own AND owner.tenant_id=:tenant AND owner.store_id=:store
        AND owner.kind='crm_assignment' AND owner.source_id=:source||':'||p.external_id
    LEFT JOIN records link ON :own AND owner.id IS NULL AND link.tenant_id=:tenant AND link.store_id=:store
        AND link.kind='erp_identity_link' AND link.source_id=:source||':sellers:'||latest.seller
        AND link.data->>'resource'='sellers' AND link.data->>'connection_id'=:source
        AND link.data->>'external_id'=latest.seller
    WHERE c.tenant_id=:tenant AND c.store_id=:store
      AND (:assignee='' OR c.assignee=:assignee OR (:assignee='unassigned' AND c.assignee IS NULL))
      AND (NOT :own OR c.customer_id IS NULL
           OR (p.id IS NOT NULL AND (CASE WHEN owner.id IS NOT NULL THEN owner.data->>'subject'
                                         ELSE link.data->>'subject' END)=:assignee))
      AND (:search='' OR strpos(lower(coalesce(p.name,'')),lower(:search))>0
                      OR strpos(coalesce(c.phone,''),:search)>0)
"""
)


@router.get("/conversations")
def inbox(
    store_id: str,
    response: Response,
    assignee: str = Query("", max_length=200),
    search: str = Query("", max_length=100),
    offset: int = Query(0, ge=0, le=100000),
    limit: int = Query(INBOX_PAGE_SIZE, ge=1, le=INBOX_PAGE_SIZE),
    before: datetime | None = None,
    before_id: str | None = Query(None, max_length=200),
    claims=Depends(identity),
):
    access = crm_access(claims, store_id)
    private(response)
    validate_history_cursor(before, before_id)
    with tenant_session(access) as db:
        db.execute(text("SET LOCAL jit=off"))
        channels = {row.id: row for row in db.scalars(channel_query(access))}
        try:
            store, source = source_context(db, access)
        except HTTPException as exc:
            if exc.status_code != 409:
                raise
            store, source = db.get(Store, store_id), None
        today = now().astimezone(ZoneInfo(store.timezone)).date()
        cursor = (
            " AND (c.last_at<:before OR (c.last_at=:before AND c.id>:before_id))"
            if before
            else ""
        )
        query = text(
            INBOX_SQL
            + cursor
            + " ORDER BY c.last_at DESC,c.id LIMIT :limit OFFSET :offset"
        )
        rows = db.execute(
            query,
            {
                "tenant": access.tenant_id,
                "store": store_id,
                "source": source.id if source else "",
                "today": today,
                "own": access.own_only,
                "assignee": access.subject if access.own_only else assignee,
                "search": search.strip(),
                "limit": limit + 1,
                "offset": offset,
                "before": before,
                "before_id": before_id,
            },
        ).all()
        return {
            "items": [
                wire_conversation(row, channels[row.channel_id], row.customer_name)
                for row in rows[:limit]
            ],
            "more": len(rows) > limit,
        }


def validate_history_cursor(before, before_id):
    if bool(before) != bool(before_id) or (before and not before.tzinfo):
        raise HTTPException(422, "Página inválida")


@router.get("/conversations/{conversation_id}")
def history(
    store_id: str,
    conversation_id: str,
    response: Response,
    before: datetime | None = None,
    before_id: str | None = Query(None, max_length=200),
    limit: int = Query(THREAD_PAGE_SIZE, ge=1, le=THREAD_PAGE_SIZE),
    claims=Depends(identity),
):
    access = crm_access(claims, store_id)
    private(response)
    validate_history_cursor(before, before_id)
    with tenant_session(access) as db:
        row = get_conversation(db, access, conversation_id)
        channel = db.get(Channel, row.channel_id)
        query = select(Message).where(
            *belongs(access, Message), Message.conversation_id == row.id
        )
        if before:
            query = query.where(
                or_(
                    Message.created_at < before,
                    (Message.created_at == before) & (Message.id < before_id),
                )
            )
        messages = db.scalars(
            query.order_by(Message.created_at.desc(), Message.id.desc()).limit(
                limit + 1
            )
        ).all()
        return wire_conversation(row, channel) | {
            "messages": [wire_message(item) for item in reversed(messages[:limit])],
            "more": len(messages) > limit,
        }


class StartConversation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_id: str = Field(max_length=200)
    provider: Literal["meta", "waha"]
    phone: str = Field(pattern=r"^[1-9]\d{7,14}$")


@router.post("/conversations")
def start_conversation(
    store_id: str, value: StartConversation, claims=Depends(identity)
):
    access = crm_access(claims, store_id)
    configured(value.provider)
    with tenant_session(access, write=True) as db:
        store = lock_store(db, access)
        _, source = source_context(db, access)
        row = customer(
            db,
            access,
            source,
            value.customer_id,
            now().astimezone(ZoneInfo(store.timezone)).date(),
        )
        if value.phone not in phones(row["attributes"]):
            raise HTTPException(422, "Escolha um telefone cadastrado neste cliente")
        channel = get_channel(db, access, value.provider)
        if channel_status(channel) != "connected":
            raise HTTPException(409, "Conecte o canal primeiro")
        recipient = value.phone if value.provider == "meta" else value.phone + "@c.us"
        matches_owner = and_(
            Conversation.customer_id.is_not_distinct_from(row["id"]),
            Conversation.assignee.is_not_distinct_from(row["assignee"]),
        )
        existing = db.execute(
            select(Conversation.id, matches_owner)
            .where(
                *belongs(access, Conversation),
                Conversation.channel_id == channel.id,
                or_(
                    Conversation.phone == value.phone,
                    Conversation.recipient == recipient,
                ),
            )
            .order_by(matches_owner.desc(), Conversation.id)
            .limit(1)
        ).first()
        if existing:
            if existing[1]:
                return {"id": existing.id}
            raise HTTPException(
                409,
                "Já existe uma conversa para este telefone. Revise o vínculo na caixa de entrada.",
            )
        conversation = Conversation(
            id=uid(),
            tenant_id=access.tenant_id,
            store_id=store_id,
            channel_id=channel.id,
            recipient=recipient,
            phone=value.phone,
            customer_id=row["id"],
            assignee=row["assignee"],
        )
        db.add(conversation)
        audit(
            db,
            access,
            "crm.conversation_opened",
            {"id": conversation.id, "customer_id": row["id"]},
        )
        return {"id": conversation.id}


class ConversationAssignment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    assignee: str | None = Field(default=None, max_length=200)
    customer_id: str | None = Field(default=None, max_length=200)


@router.put("/conversations/{conversation_id}/assignment")
def assign(
    store_id: str,
    conversation_id: str,
    value: ConversationAssignment,
    claims=Depends(identity),
):
    access = crm_access(claims, store_id, manage=True)
    with tenant_session(access, write=True) as db:
        store = lock_store(db, access)
        row = get_conversation(db, access, conversation_id)
        if value.assignee is not None and value.assignee not in team(db, access):
            raise HTTPException(422, "Responsável sem acesso ao CRM desta loja")
        if row.customer_id and value.customer_id != row.customer_id:
            raise HTTPException(409, "A conversa já está vinculada a um cliente")
        if value.customer_id:
            _, source = source_context(db, access)
            contact = customer(
                db,
                access,
                source,
                value.customer_id,
                now().astimezone(ZoneInfo(store.timezone)).date(),
            )
            if (
                row.phone not in phones(contact["attributes"])
                or contact["assignee"] != value.assignee
            ):
                raise HTTPException(
                    422, "Confirme o telefone e use o responsável da carteira"
                )
            row.customer_id = value.customer_id
        row.assignee = value.assignee
        audit(
            db,
            access,
            "crm.conversation_assigned",
            {"id": row.id, **value.model_dump()},
        )
    return {"ok": True}


class Send(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    intent: Literal["reply", "promotion"]
    body: str = Field(default="", max_length=4096)
    template_name: str | None = Field(default=None, pattern=f"^{TEMPLATE_NAME}$")
    language: str | None = Field(default=None, pattern=f"^{LANGUAGE}$")
    params: list[str] = Field(default_factory=list, max_length=10)
    draft_id: str | None = Field(default=None, max_length=200)


def open_window(conversation, instant):
    return bool(
        conversation.last_inbound
        and conversation.last_inbound + timedelta(hours=24) > instant
    )


@router.get("/conversations/{conversation_id}/estimate")
def estimate_message(
    store_id: str,
    conversation_id: str,
    response: Response,
    category: Literal["service", "utility", "marketing"],
    claims=Depends(identity),
):
    access = crm_access(claims, store_id)
    private(response)
    with tenant_session(access) as db:
        row = get_conversation(db, access, conversation_id)
        channel = db.get(Channel, row.channel_id)
        zone = channel.settings.get("billing_timezone")
        rate = (
            rate_card(
                channel, row.phone, category, now().astimezone(ZoneInfo(zone)).date()
            )
            if channel.provider == "meta" and zone
            else None
        )
        return {
            "rate": rate,
            "currency": channel.settings.get("billing_currency"),
            "provider_fee": channel.settings.get("provider_fee"),
        }


def prepare_message(channel, conversation, value, instant):
    template = None
    in_window = open_window(conversation, instant)
    if value.template_name:
        if channel.provider != "meta" or value.body or not value.language:
            raise HTTPException(422, "Escolha um modelo oficial e o idioma aprovado")
        template = next(
            (
                item
                for item in template_page(
                    channel,
                    name=value.template_name,
                    language=value.language,
                    approved=True,
                )["items"]
                if item["name"] == value.template_name
                and item["language"] == value.language
            ),
            None,
        )
        if (
            not template
            or template["status"] != "APPROVED"
            or not template["supported"]
        ):
            raise HTTPException(409, "Modelo indisponível para envio")
        if template["params"] != len(value.params) or any(
            not item.strip() or len(item) > 300 or re.search(r"[\r\n\t]| {5}", item)
            for item in value.params
        ):
            raise HTTPException(
                422, "Preencha todas as variáveis do modelo em uma única linha"
            )
        if template["category"] not in ("marketing", "utility"):
            raise HTTPException(
                422, "Categoria de modelo fora das capacidades deste canal"
            )
        if (template["category"] == "marketing") != (value.intent == "promotion"):
            raise HTTPException(
                422, "A finalidade deve corresponder à categoria do modelo"
            )
        body = re.sub(
            r"\{\{(\d+)\}\}",
            lambda match: value.params[int(match[1]) - 1],
            template["body"],
        )
    else:
        if not value.body or value.language or value.params:
            raise HTTPException(422, "Escreva uma mensagem")
        if channel.provider == "meta" and (
            not in_window or value.intent == "promotion"
        ):
            raise HTTPException(
                409, "Selecione um modelo oficial aprovado para este envio"
            )
        body = value.body
    if value.intent == "reply" and not in_window:
        # A utility template can answer an older genuine request. An inbound
        # message is required and must still be unanswered.
        if (
            not template
            or not conversation.last_inbound
            or (
                conversation.last_reply
                and conversation.last_reply >= conversation.last_inbound
            )
        ):
            raise HTTPException(
                409, "Não há solicitação recebida elegível para resposta"
            )
    return body, template


def advisory_recipient(db, access, row):
    key = row.phone or row.customer_id or f"{row.channel_id}:{row.recipient}"
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"crm:{access.tenant_id}:{key}"},
    )


def check_dispatch(db, access, store, channel, row, intent, instant, skip_id=None):
    if channel_status(channel) != "connected":
        raise HTTPException(409, "Canal desconectado ou credencial expirada")
    key = phone_key(row.phone)
    other = select(Message.id).where(
        Message.tenant_id == access.tenant_id,
        Message.direction == "outbound",
        or_(
            Message.conversation_id == row.id,
            (Message.dedupe_key == key) if key else False,
        ),
        Message.status == "sending",
        Message.created_at > instant - timedelta(minutes=2),
    )
    if skip_id:
        other = other.where(Message.id != skip_id)
    if db.scalar(other.limit(1)):
        raise HTTPException(409, "Já há um envio em processamento para este contato")
    if intent == "reply":
        return
    if not row.customer_id or not row.phone:
        raise HTTPException(
            409, "Promoções exigem um cliente vinculado e telefone cadastrado"
        )
    _, source = source_context(db, access)
    contact = customer(
        db,
        access,
        source,
        row.customer_id,
        instant.astimezone(ZoneInfo(store.timezone)).date(),
    )
    active_phones = phones(contact["attributes"])
    if row.phone not in active_phones:
        raise HTTPException(409, "Telefone do cliente foi alterado")
    if phone_owners(db, access, source, {row.phone}).get(row.phone) != 1:
        raise HTTPException(409, "Este telefone aparece em mais de um cadastro no ERP")
    action = record(db, access, "crm_action", contact["id"])
    local = instant.astimezone(ZoneInfo(store.timezone))
    policy = policy_for(store)
    previous = recent_promotions(
        db,
        access,
        instant,
        policy.minimum_gap_days,
        keys=[phone_key(phone) for phone in active_phones],
        customer_id=row.customer_id,
        skip_id=skip_id,
    )
    blocked = promotion_block(
        policy,
        local,
        contact,
        legacy_state(db, access, source, contact),
        action.data if action else {},
        [at for _, _, _, at in previous],
    )
    if blocked:
        raise HTTPException(409, blocked)
    inbound_opt_out = db.execute(
        opt_out_query(access)
        .where(
            or_(
                Message.dedupe_key.in_([phone_key(phone) for phone in active_phones]),
                (Message.store_id == access.store_id)
                & (Message.customer_id == row.customer_id),
            )
        )
        .limit(1)
    ).first()
    if inbound_opt_out:
        raise HTTPException(
            409, "O destinatário pediu para interromper promoções no WhatsApp"
        )


@router.post("/conversations/{conversation_id}/messages")
def send(
    store_id: str,
    conversation_id: str,
    value: Send,
    claims=Depends(identity),
    idempotency_key: str = Header(min_length=8, max_length=100),
):
    access = crm_access(claims, store_id)
    fingerprint = hashlib.sha256(value.model_dump_json().encode()).hexdigest()
    with tenant_session(access, write=True) as db:
        store = lock_store(db, access)
        row = get_conversation(db, access, conversation_id)
        existing = db.scalar(
            select(Message).where(
                *belongs(access, Message), Message.operation_id == idempotency_key
            )
        )
        if existing:
            if (
                existing.conversation_id != row.id
                or existing.actor != access.subject
                or existing.details["fingerprint"] != fingerprint
            ):
                raise HTTPException(409, "Chave de envio já utilizada")
            return wire_message(existing)
        channel = db.get(Channel, row.channel_id)
        configured(channel.provider)
        instant = now()
        advisory_recipient(db, access, row)
        check_dispatch(db, access, store, channel, row, value.intent, instant)
        try:
            body, template = prepare_message(channel, row, value, instant)
        except ProviderError as exc:
            raise provider_failure(exc) from None
        message_id = uid()
        billing_day = instant.astimezone(
            ZoneInfo(channel.settings.get("billing_timezone", "UTC"))
        ).date()
        category = template["category"] if template else "service"
        estimate = (
            rate_card(channel, row.phone, category, billing_day)
            if channel.provider == "meta"
            else None
        )
        db.add(
            Message(
                id=message_id,
                tenant_id=access.tenant_id,
                store_id=store_id,
                channel_id=channel.id,
                conversation_id=row.id,
                direction="outbound",
                operation_id=idempotency_key,
                actor=access.subject,
                intent=value.intent,
                body=body,
                status="sending",
                dedupe_key=phone_key(row.phone),
                customer_id=row.customer_id,
                details={
                    "fingerprint": fingerprint,
                    "template": template["name"] if template else None,
                    "language": template["language"] if template else None,
                    "category": category if channel.provider == "meta" else None,
                    "estimate": estimate,
                    "provider_fee": channel.settings.get("provider_fee"),
                    "billing_owner": channel.settings.get("billing_owner", "unknown"),
                    "billing_timezone": channel.settings.get("billing_timezone"),
                    "billing_currency": channel.settings.get("billing_currency"),
                    "billing_rate_tier": channel.settings.get("rate_tier", {}),
                    "provider": channel.provider,
                    "provider_account": channel.account_id,
                    "provider_phone": channel.remote_id,
                    "recipient_market": estimate["market"] if estimate else None,
                },
            )
        )
    with tenant_session(access, write=True) as db:
        store = lock_store(db, access)
        message = db.get(Message, message_id)
        row = db.get(Conversation, message.conversation_id)
        channel = db.get(Channel, message.channel_id)
        advisory_recipient(db, access, row)
        try:
            get_conversation(db, access, conversation_id)
            instant = now()
            check_dispatch(
                db,
                access,
                store,
                channel,
                row,
                value.intent,
                instant,
                skip_id=message_id,
            )
            if (
                not template
                and channel.provider == "meta"
                and not open_window(row, instant)
            ):
                raise HTTPException(409, "A janela de atendimento expirou")
            if (
                value.intent == "reply"
                and not template
                and not open_window(row, instant)
            ):
                raise HTTPException(409, "A solicitação recebida expirou")
        except HTTPException as exc:
            message.status = "rejected"
            message.details = {
                **message.details,
                "error": exc.detail,
                "provider_attempt": False,
            }
            return wire_message(message)
        message.details = {**message.details, "provider_attempt": True}
        try:
            message.remote_id = provider_send(
                channel, row, message_id, body, template, value.params
            )
            message.status = "accepted"
            row.last_at = max(row.last_at, instant)
            if value.intent == "reply":
                row.last_reply = instant
            if value.draft_id and not template:
                from .crm_drafts import learn_from_send

                learn_from_send(db, access, row, value.draft_id, body)
            apply_deliveries(db, channel, message)
        except ProviderError as exc:
            message.status = "uncertain" if exc.uncertain else "rejected"
            if exc.invalid_auth:
                channel.status = "reconnect"
        audit(
            db,
            access,
            "crm.message_dispatch",
            {"message_id": message.id, "status": message.status},
        )
        return wire_message(message)


async def body_bytes(request):
    parts = bytearray()
    async for chunk in request.stream():
        parts.extend(chunk)
        if len(parts) > 1024 * 1024:
            raise HTTPException(413, "Webhook acima do tamanho permitido")
    return bytes(parts)


def verified_body(body, supplied, secret, algorithm, prefix=""):
    expected = (
        prefix + hmac.new(secret.encode(), body, algorithm).hexdigest()
        if secret
        else ""
    )
    if not expected or not hmac.compare_digest(expected, supplied):
        raise HTTPException(401, "Assinatura inválida")
    try:
        value = json.loads(body)
    except ValueError:
        raise HTTPException(422, "Evento inválido") from None
    if not isinstance(value, dict):
        raise HTTPException(422, "Evento inválido")
    return value


def route_channel(provider, account, remote):
    with Session() as db:
        return db.execute(
            text("SELECT * FROM crm_webhook_route(:provider,:account,:remote)"),
            {"provider": provider, "account": account, "remote": remote},
        ).first()


def provider_at(value):
    try:
        result = datetime.fromtimestamp(int(value), timezone.utc)
        if (
            datetime(2020, 1, 1, tzinfo=timezone.utc)
            <= result
            <= now() + timedelta(minutes=2)
        ):
            return min(now(), result)
    except (ValueError, TypeError, OverflowError, OSError):
        pass
    return None


def receive(db, channel, recipient, phone, remote_id, at, body, kind):
    if not remote_id or not recipient or not at or channel.status != "connected":
        return
    existing = db.scalar(
        select(Message.id).where(
            Message.channel_id == channel.id, Message.remote_id == remote_id
        )
    )
    if existing:
        return
    conversation = db.scalar(
        select(Conversation).where(
            Conversation.channel_id == channel.id,
            Conversation.recipient == recipient,
        )
    )
    if not conversation and channel.provider == "meta" and phone and recipient != phone:
        # Meta asserted both identifiers in this event. Reuse the number-only
        # conversation once, without joining different business-scoped identities.
        conversation = db.scalar(
            select(Conversation).where(
                Conversation.channel_id == channel.id,
                Conversation.recipient == phone,
            )
        )
        if conversation:
            conversation.recipient = recipient
    if not conversation:
        conversation = Conversation(
            id=uid(),
            tenant_id=channel.tenant_id,
            store_id=channel.store_id,
            channel_id=channel.id,
            recipient=recipient,
            phone=phone,
            last_at=at,
        )
        db.add(conversation)
        db.flush()
    conversation.last_at = max(conversation.last_at, at)
    conversation.last_inbound = max(conversation.last_inbound or at, at)
    normalized = body.strip().casefold().rstrip(".!")
    db.add(
        Message(
            tenant_id=channel.tenant_id,
            store_id=channel.store_id,
            channel_id=channel.id,
            conversation_id=conversation.id,
            remote_id=remote_id,
            created_at=at,
            direction="inbound",
            status="received",
            intent="opt_out" if normalized in OPT_OUT else "inbound",
            body=body[:4096],
            dedupe_key=phone_key(phone or conversation.phone),
            customer_id=conversation.customer_id,
            details={"type": kind},
        )
    )


def apply_deliveries(db, channel, message):
    if not message.remote_id:
        return
    receipts = db.scalars(
        select(Delivery)
        .where(
            Delivery.channel_id == channel.id,
            Delivery.remote_id == message.remote_id,
        )
        .order_by(Delivery.at, Delivery.fingerprint)
    ).all()
    if not receipts:
        return
    status = max(
        (entry.status for entry in receipts), key=lambda key: DELIVERY_ORDER[key]
    )
    if DELIVERY_ORDER[status] > DELIVERY_ORDER[message.status]:
        message.status = status
    if channel.provider == "meta":
        from .crm_usage import delivered_usage

        usage = delivered_usage(channel, message, receipts)
        if usage:
            message.details = {**message.details, "usage": usage}
    if message.intent == "reply" and message.status in ("sent", "delivered", "read"):
        conversation = db.get(Conversation, message.conversation_id)
        conversation.last_reply = max(
            conversation.last_reply or message.created_at, message.created_at
        )


def delivery(
    db, channel, remote_id, status, at, pricing, local_id=None, market_phone=None
):
    if not remote_id or not at or status not in ("sent", "failed", "delivered", "read"):
        return
    evidence = {
        key: value
        for key, value in pricing.items()
        if key in {"type", "category", "pricing_model", "billable", "subtype"}
        and isinstance(value, (str, bool))
    }
    if market_phone:
        evidence["phone"] = market_phone
    fingerprint = hashlib.sha256(
        json.dumps(
            [remote_id, status, at.isoformat(), evidence], sort_keys=True
        ).encode()
    ).hexdigest()
    if not db.get(Delivery, (channel.id, fingerprint)):
        db.add(
            Delivery(
                channel_id=channel.id,
                fingerprint=fingerprint,
                tenant_id=channel.tenant_id,
                store_id=channel.store_id,
                remote_id=remote_id,
                status=status,
                at=at,
                pricing=evidence,
            )
        )
        db.flush()
    message = db.scalar(
        select(Message).where(
            Message.channel_id == channel.id,
            Message.remote_id == remote_id,
            Message.direction == "outbound",
        )
    )
    if not message and local_id and channel.provider == "meta":
        message = db.scalar(
            select(Message).where(
                Message.channel_id == channel.id,
                Message.id == local_id,
                Message.direction == "outbound",
                Message.remote_id.is_(None),
            )
        )
        if message:
            message.remote_id = remote_id
    if message:
        apply_deliveries(db, channel, message)


def meta_process(event):
    if event.get("object") != "whatsapp_business_account":
        return
    for entry in event.get("entry", []):
        for change in entry.get("changes", []):
            if change.get("field") == "account_update":
                meta_account_update(entry, change.get("value") or {})
                continue
            if change.get("field") != "messages":
                continue
            value = change.get("value") or {}
            remote = (value.get("metadata") or {}).get("phone_number_id")
            if not isinstance(remote, str) or not remote.isdigit():
                continue
            route = route_channel("meta", entry.get("id"), remote)
            if not route:
                continue
            access = Access(route.tenant_id, route.store_id, "meta", "", False)
            with tenant_session(access, write=True) as db:
                lock_store(db, access)
                channel = db.get(Channel, route.id)
                enabled = "dashboard" in db.get(Tenant, access.tenant_id).modules
                for item in value.get("messages") or []:
                    if not enabled:
                        continue
                    phone = phone_number(item.get("from"))
                    bsuid = item.get("from_user_id")
                    if not isinstance(bsuid, str) or not re.fullmatch(
                        r"[A-Za-z0-9.]{3,100}", bsuid
                    ):
                        bsuid = None
                    kind = item.get("type") or "unknown"
                    body = (item.get("text") or {}).get("body")
                    receive(
                        db,
                        channel,
                        bsuid or phone,
                        phone,
                        item.get("id"),
                        provider_at(item.get("timestamp")),
                        body
                        if isinstance(body, str)
                        else "Mensagem em formato não disponível",
                        kind,
                    )
                for item in value.get("statuses") or []:
                    delivery(
                        db,
                        channel,
                        item.get("id"),
                        item.get("status"),
                        provider_at(item.get("timestamp")),
                        item.get("pricing") or {},
                        item.get("biz_opaque_callback_data"),
                        phone_number(item.get("recipient_id")),
                    )


def meta_account_update(entry, value):
    kind = value.get("event")
    deauthorized = kind in (
        "ACCOUNT_DELETED",
        "PARTNER_APP_UNINSTALLED",
        "PARTNER_REMOVED",
    )
    restricted = kind == "ACCOUNT_OFFBOARDED" or (
        kind == "DISABLED_UPDATE"
        and (value.get("ban_info") or {}).get("waba_ban_state") == "DISABLE"
    )
    instant = provider_at(entry.get("time"))
    if not instant or not (deauthorized or restricted):
        return
    account = (value.get("waba_info") or {}).get("waba_id") or entry.get("id")
    route = route_channel("meta", account, None)
    if not route:
        return
    access = Access(route.tenant_id, route.store_id, "meta", "", False)
    with tenant_session(access, write=True) as db:
        lock_store(db, access)
        channel = db.get(Channel, route.id)
        history = [channel.settings.get("bound_at"), channel.settings.get("status_at")]
        if any(instant <= datetime.fromisoformat(at) for at in history if at):
            return
        affected_phone = phone_number(value.get("phone_number"))
        if affected_phone and affected_phone != phone_number(
            channel.settings.get("display_phone")
        ):
            return
        channel.settings = {**channel.settings, "status_at": instant.isoformat()}
        if deauthorized:
            channel.status = "disconnected"
            channel.credentials = ""
        elif channel.status != "disconnected":
            channel.status = "reconnect"
        audit(
            db,
            access,
            "crm.meta_account_update",
            {"channel_id": channel.id, "event": kind},
        )


@webhooks.get("/meta")
def verify_meta(request: Request):
    params = request.query_params
    secret = os.getenv("CRM_META_VERIFY_TOKEN", "")
    if (
        secret
        and params.get("hub.mode") == "subscribe"
        and hmac.compare_digest(secret, params.get("hub.verify_token", ""))
        and re.fullmatch(r"[0-9a-zA-Z_-]{1,150}", params.get("hub.challenge", ""))
    ):
        return PlainTextResponse(params["hub.challenge"])
    raise HTTPException(403, "Verificação inválida")


@webhooks.post("/meta")
async def webhook_meta(request: Request):
    body = await body_bytes(request)
    event = verified_body(
        body,
        request.headers.get("x-hub-signature-256", ""),
        os.getenv("CRM_META_APP_SECRET", ""),
        "sha256",
        "sha256=",
    )
    await run_in_threadpool(meta_process, event)
    return {"ok": True}


def waha_process(session, body, signature):
    route = route_channel("waha", "waha", session)
    if not route:
        raise HTTPException(401, "Assinatura inválida")
    access = Access(route.tenant_id, route.store_id, "waha", "", False)
    with tenant_session(access, write=True) as db:
        channel = db.get(Channel, route.id)
        event = verified_body(body, signature, credentials(channel)["secret"], "sha512")
        if event.get("session") != session or event.get("engine") != "GOWS":
            raise HTTPException(403, "Sessão ou motor do gateway incompatível")
        lock_store(db, access)
        db.refresh(channel)
        payload = event.get("payload") or {}
        if event.get("event") == "session.status" and channel.status != "disconnected":
            stamped = waha_event_at(event)
            previous = channel.settings.get("status_at")
            if stamped and (not previous or stamped > datetime.fromisoformat(previous)):
                update_waha(
                    channel, {**payload, "me": event.get("me") or payload.get("me")}
                )
                channel.settings = {
                    **channel.settings,
                    "status_at": stamped.isoformat(),
                }
        if (
            event.get("event") == "message"
            and not payload.get("fromMe")
            and "dashboard" in db.get(Tenant, access.tenant_id).modules
        ):
            recipient = payload.get("from") or ""
            if not re.fullmatch(r"[1-9]\d{7,14}@(?:c\.us|lid)", recipient):
                return
            phone = (
                phone_number(recipient.split("@")[0])
                if recipient.endswith("@c.us")
                else None
            )
            body = payload.get("body")
            receive(
                db,
                channel,
                recipient,
                phone,
                payload.get("id"),
                provider_at(payload.get("timestamp")),
                body if isinstance(body, str) else "Mensagem em formato não disponível",
                "media" if payload.get("hasMedia") else "text",
            )
        if event.get("event") == "message.ack":
            status = {
                "SERVER": "sent",
                "DEVICE": "delivered",
                "READ": "read",
                "PLAYED": "read",
                "ERROR": "failed",
            }.get(payload.get("ackName"))
            delivery(
                db,
                channel,
                payload.get("id"),
                status,
                provider_at(payload.get("timestamp")) or waha_event_at(event),
                {},
            )


@webhooks.post("/waha/{session}")
async def webhook_waha(session: str, request: Request):
    if request.headers.get("x-webhook-hmac-algorithm") != "sha512" or not re.fullmatch(
        r"fq_[a-f0-9]{32}", session
    ):
        raise HTTPException(401, "Assinatura inválida")
    body = await body_bytes(request)
    await run_in_threadpool(
        waha_process, session, body, request.headers.get("x-webhook-hmac", "")
    )
    return {"ok": True}


def waha_event_at(event):
    try:
        return provider_at(int(event.get("timestamp") or 0) // 1000)
    except (TypeError, ValueError):
        return None
