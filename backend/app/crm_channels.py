"""Manager-controlled WhatsApp enrollment and templates."""

from datetime import datetime, timedelta
import os
import re
import secrets
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from .auth import identity
from .bi.api import private
from .crm_customers import STORE_PATH, crm_access, phone_number, record, save_record
from .crm_models import Channel
from .crm_providers import (
    LANGUAGE,
    TEMPLATE_NAME,
    ProviderError,
    configured,
    credentials,
    graph,
    meta_binding,
    meta_exchange,
    https_origin,
    provider_ready,
    template_shape,
    template_page,
    waha,
)
from .db import now, tenant_session, uid
from .integrations.client import encrypt_credentials
from .operations import audit, lock_store

router = APIRouter(prefix=STORE_PATH)
Provider = Literal["meta", "waha"]


def channel_query(access):
    return select(Channel).where(
        Channel.tenant_id == access.tenant_id, Channel.store_id == access.store_id
    )


def get_channel(db, access, provider):
    return db.scalar(channel_query(access).where(Channel.provider == provider))


def channel_status(channel):
    if not channel:
        return "disconnected"
    expiry = channel.settings.get("expires_at")
    if (
        channel.status == "connected"
        and expiry
        and datetime.fromisoformat(expiry) <= now()
    ):
        return "expired"
    return channel.status


def public_channel(provider, channel):
    return {
        "provider": provider,
        "id": channel.id if channel else None,
        "status": channel_status(channel),
        "synthetic": bool(channel and channel.settings.get("synthetic")),
        "number": channel.settings.get("display_phone") if channel else None,
        "expires_at": channel.settings.get("expires_at") if channel else None,
        "pair_until": channel.settings.get("pair_until") if channel else None,
        "available": provider_ready(provider),
        "capabilities": {
            "templates": provider == "meta",
            "service_window": provider == "meta",
            "text": True,
            "media": False,
            "official": provider == "meta",
        },
    }


def provider_failure(exc):
    return HTTPException(
        503 if exc.uncertain else 409,
        "Credencial recusada; reconecte o canal"
        if exc.invalid_auth
        else "O provedor não confirmou a operação",
    )


@router.get("/channels")
def channels(store_id: str, response: Response, claims=Depends(identity)):
    access = crm_access(claims, store_id)
    private(response)
    with tenant_session(access) as db:
        from .crm_usage import is_tenant_owner

        return [
            public_channel(provider, get_channel(db, access, provider))
            | {
                "billing_manage": provider == "meta"
                and not access.own_only
                and is_tenant_owner(db, access.tenant_id, access.subject)
            }
            for provider in ("meta", "waha")
        ]


@router.post("/channels/meta/signup")
def start_meta(store_id: str, claims=Depends(identity)):
    access = crm_access(claims, store_id, manage=True)
    configured("meta")
    nonce = secrets.token_urlsafe(32)
    with tenant_session(access, write=True) as db:
        lock_store(db, access)
        save_record(
            db,
            access,
            "crm_meta_signup",
            access.subject,
            {"nonce": nonce, "expires_at": (now() + timedelta(minutes=20)).isoformat()},
        )
    return {
        "nonce": nonce,
        "app_id": os.environ["CRM_META_APP_ID"],
        "config_id": os.environ["CRM_META_CONFIG_ID"],
        "version": os.environ["CRM_META_GRAPH_VERSION"],
    }


class MetaFinish(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nonce: str = Field(min_length=30, max_length=100)
    code: SecretStr = Field(min_length=1, max_length=4096)
    account_id: str = Field(pattern=r"^\d{4,30}$")
    phone_id: str = Field(pattern=r"^\d{4,30}$")
    pin: SecretStr | None = None

    @field_validator("pin")
    @classmethod
    def check_pin(cls, value):
        if value and not re.fullmatch(r"[0-9]{6}", value.get_secret_value()):
            raise ValueError("PIN inválido")
        return value


@router.post("/channels/meta/finish")
def finish_meta(store_id: str, value: MetaFinish, claims=Depends(identity)):
    access = crm_access(claims, store_id, manage=True)
    configured("meta")
    try:
        with tenant_session(access, write=True) as db:
            lock_store(db, access)
            state = record(db, access, "crm_meta_signup", access.subject)
            if (
                not state
                or state.data.get("nonce") != value.nonce
                or datetime.fromisoformat(state.data["expires_at"]) <= now()
            ):
                raise HTTPException(409, "Inicie uma nova conexão com a Meta")
            channel = get_channel(db, access, "meta")
            if channel and (channel.remote_id, channel.account_id) != (
                value.phone_id,
                value.account_id,
            ):
                raise HTTPException(
                    409, "Reconecte o mesmo número e a mesma conta da loja"
                )
            token, expiry = meta_exchange(value.code.get_secret_value())
            phone = meta_binding(value.account_id, value.phone_id, token)
            if not channel:
                channel = Channel(
                    id=uid(),
                    tenant_id=access.tenant_id,
                    store_id=store_id,
                    provider="meta",
                    remote_id=value.phone_id,
                    account_id=value.account_id,
                    status="setup",
                    credentials="",
                    settings={},
                )
                db.add(channel)
                # Reserve the routing identity before changing provider state.
                db.flush()
            if phone.get("status") != "CONNECTED":
                if not value.pin:
                    raise HTTPException(
                        422, "Informe o PIN de seis dígitos para registrar o número"
                    )
                graph(
                    "POST",
                    f"{value.phone_id}/register",
                    token,
                    data={
                        "messaging_product": "whatsapp",
                        "pin": value.pin.get_secret_value(),
                    },
                )
            graph("POST", f"{value.account_id}/subscribed_apps", token)
            channel.credentials = encrypt_credentials({"token": token})
            channel.status = "connected"
            channel.settings = {
                **channel.settings,
                "display_phone": phone.get("display_phone_number"),
                "expires_at": expiry.isoformat() if expiry else None,
                "bound_at": now().isoformat(),
            }
            db.delete(state)
            audit(
                db,
                access,
                "crm.channel_connected",
                {"channel_id": channel.id, "provider": "meta"},
            )
            return public_channel("meta", channel)
    except IntegrityError:
        raise HTTPException(409, "Este canal já está vinculado") from None
    except ProviderError as exc:
        raise provider_failure(exc) from None


def waha_status(payload, expected_phone):
    state = {
        "WORKING": "connected",
        "SCAN_QR_CODE": "pairing",
        "STARTING": "starting",
        "FAILED": "reconnect",
        "STOPPED": "reconnect",
    }.get(payload.get("status"), "unknown")
    me = payload.get("me") or {}
    actual = phone_number(str(me.get("id") or "").split("@")[0])
    if state == "connected" and (
        not actual or (expected_phone and actual != expected_phone)
    ):
        state = "reconnect"
    return state, actual


@router.post("/channels/waha/pair")
def pair_waha(store_id: str, claims=Depends(identity)):
    access = crm_access(claims, store_id, manage=True)
    configured("waha")
    base = https_origin(os.environ["CRM_WEBHOOK_BASE_URL"])
    # Commit the local routing record before asking WAHA to emit events.
    with tenant_session(access, write=True) as db:
        lock_store(db, access)
        channel = get_channel(db, access, "waha")
        if not channel:
            channel_id = uid()
            channel = Channel(
                id=channel_id,
                tenant_id=access.tenant_id,
                store_id=store_id,
                provider="waha",
                remote_id="fq_" + channel_id.replace("-", ""),
                account_id="waha",
                status="pairing",
                credentials=encrypt_credentials({"secret": secrets.token_hex(32)}),
                settings={},
            )
            db.add(channel)
        channel.status = "pairing"
        channel.settings = {
            **channel.settings,
            "pair_until": (now() + timedelta(minutes=5)).isoformat(),
        }
        audit(
            db,
            access,
            "crm.channel_pairing",
            {"channel_id": channel.id, "provider": "waha"},
        )
    try:
        with tenant_session(access, write=True) as db:
            lock_store(db, access)
            channel = get_channel(db, access, "waha")
            session = channel.remote_id
            try:
                remote = waha("GET", f"sessions/{session}")
            except ProviderError as exc:
                if not exc.not_found:
                    raise
                remote = waha(
                    "POST",
                    "sessions",
                    {
                        "name": session,
                        "config": {
                            "webhooks": [
                                {
                                    "url": f"{base}/api/v1/crm/webhooks/waha/{session}",
                                    "events": [
                                        "message",
                                        "message.ack",
                                        "session.status",
                                    ],
                                    "hmac": {"key": credentials(channel)["secret"]},
                                }
                            ]
                        },
                    },
                )
            if remote.get("status") in ("STOPPED", "FAILED"):
                remote = waha("POST", f"sessions/{session}/start")
            update_waha(channel, remote)
            return public_channel("waha", channel)
    except ProviderError as exc:
        raise provider_failure(exc) from None


def update_waha(channel, payload):
    previous = channel.settings.get("display_phone")
    state, actual = waha_status(payload, previous)
    channel.status = state
    if state == "connected":
        channel.settings = {**channel.settings, "display_phone": actual}


@router.get("/channels/waha/qr")
def qr(store_id: str, response: Response, claims=Depends(identity)):
    access = crm_access(claims, store_id, manage=True)
    configured("waha")
    private(response)
    try:
        with tenant_session(access) as db:
            channel = get_channel(db, access, "waha")
            if not channel or channel.status not in ("pairing", "starting"):
                raise HTTPException(409, "Inicie o pareamento do gateway")
            until = channel.settings.get("pair_until")
            if not until or datetime.fromisoformat(until) <= now():
                raise HTTPException(409, "Pareamento expirado. Solicite um novo QR.")
            return {
                "image": waha("GET", f"{channel.remote_id}/auth/qr", raw=True),
                "valid_until": until,
            }
    except ProviderError as exc:
        raise provider_failure(exc) from None


@router.post("/channels/{provider}/status")
def refresh_channel(store_id: str, provider: Provider, claims=Depends(identity)):
    access = crm_access(claims, store_id, manage=True)
    configured(provider)
    with tenant_session(access, write=True) as db:
        lock_store(db, access)
        channel = get_channel(db, access, provider)
        if not channel or channel.status == "disconnected":
            return public_channel(provider, channel)
        try:
            if provider == "meta":
                phone = meta_binding(
                    channel.account_id, channel.remote_id, credentials(channel)["token"]
                )
                channel.status = (
                    "connected" if phone.get("status") == "CONNECTED" else "reconnect"
                )
            else:
                update_waha(channel, waha("GET", f"sessions/{channel.remote_id}"))
        except ProviderError as exc:
            if exc.invalid_auth or exc.not_found:
                channel.status = "reconnect"
            else:
                raise provider_failure(exc) from None
        return public_channel(provider, channel)


@router.post("/channels/{provider}/disconnect")
def disconnect(store_id: str, provider: Provider, claims=Depends(identity)):
    access = crm_access(claims, store_id, manage=True)
    with tenant_session(access, write=True) as db:
        lock_store(db, access)
        channel = get_channel(db, access, provider)
        if channel and channel.status != "disconnected":
            try:
                if provider_ready(provider):
                    if provider == "meta":
                        graph(
                            "DELETE",
                            f"{channel.account_id}/subscribed_apps",
                            credentials(channel)["token"],
                        )
                    else:
                        waha("POST", f"sessions/{channel.remote_id}/logout")
                        waha("POST", f"sessions/{channel.remote_id}/stop")
            except ProviderError as exc:
                if not (exc.invalid_auth or exc.not_found):
                    raise provider_failure(exc) from None
            channel.status = "disconnected"
            if provider == "meta":
                channel.credentials = ""
            audit(db, access, "crm.channel_disconnected", {"channel_id": channel.id})
        return {"ok": True}


@router.get("/templates")
def list_templates(
    store_id: str,
    response: Response,
    after: str | None = Query(None, min_length=1, max_length=1024),
    search: str = Query("", max_length=100),
    category: Literal["MARKETING", "UTILITY"] | None = None,
    approved: bool = False,
    limit: int = Query(25, ge=1, le=25),
    claims=Depends(identity),
):
    access = crm_access(claims, store_id)
    private(response)
    with tenant_session(access) as db:
        channel = get_channel(db, access, "meta")
        if channel_status(channel) != "connected" or not provider_ready("meta"):
            return {"items": [], "next_cursor": None}
        try:
            approved = approved or access.own_only
            result = template_page(
                channel,
                limit=limit,
                after=after,
                search=search.strip(),
                category=category,
                approved=approved,
            )
            result["items"] = [
                item
                for item in result["items"]
                if not approved or item["status"] == "APPROVED"
            ]
            return result
        except ProviderError as exc:
            raise provider_failure(exc) from None


class TemplateInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(pattern=f"^{TEMPLATE_NAME}$")
    language: str = Field(pattern=f"^{LANGUAGE}$")
    category: Literal["MARKETING", "UTILITY"]
    body: str = Field(min_length=1, max_length=1024)
    examples: list[str] = Field(default_factory=list, max_length=10)


@router.post("/templates")
def create_template(store_id: str, value: TemplateInput, claims=Depends(identity)):
    access = crm_access(claims, store_id, manage=True)
    configured("meta")
    component = {"type": "BODY", "text": value.body}
    body = {
        "name": value.name,
        "language": value.language,
        "category": value.category,
        "parameter_format": "POSITIONAL",
        "components": [component],
    }
    shape = template_shape(body)
    if (
        not shape["supported"]
        or shape["params"] != len(value.examples)
        or any(not sample.strip() or len(sample) > 100 for sample in value.examples)
    ):
        raise HTTPException(
            422,
            "Use variáveis numeradas em sequência e informe um exemplo por variável",
        )
    if value.examples:
        component["example"] = {"body_text": [value.examples]}
    with tenant_session(access, write=True) as db:
        lock_store(db, access)
        channel = get_channel(db, access, "meta")
        if channel_status(channel) != "connected":
            raise HTTPException(409, "Conecte a Meta primeiro")
        try:
            result = graph(
                "POST",
                f"{channel.account_id}/message_templates",
                credentials(channel)["token"],
                data=body,
            )
        except ProviderError as exc:
            raise provider_failure(exc) from None
        audit(
            db,
            access,
            "crm.template_submitted",
            {"name": value.name, "language": value.language},
        )
        return {"id": result.get("id"), "status": result.get("status")}
