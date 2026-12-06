"""Tenant-configured, encrypted People enrichment and request metering."""

from collections import Counter
from datetime import datetime, time, timedelta, timezone
import hashlib
import hmac
import os
import re
from uuid import UUID

import httpx
from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, SecretStr
from sqlalchemy import case, func, select, text

from ..auth import Access, identity, store_access
from ..bi.api import private
from ..crm_customers import STORE_PATH, crm_access, customer, source_context
from ..crm_models import EnrichmentAccount, EnrichmentAttempt, EnrichmentSnapshot
from ..crm_usage import month_bounds, tenant_owner
from ..db import now, tenant_session, uid
from .client import decrypt_credentials, encrypt_credentials

router = APIRouter()
DATASET = "basic_data"
FIELDS = {
    "Name": "name",
    "BirthDate": "birth_date",
    "TaxIdStatus": "registration_status",
    "LastUpdateDate": "source_updated_at",
}
ENDPOINT = "https://plataforma.bigdatacorp.com.br/pessoas"
LEASE = timedelta(seconds=40)


def normalized_cpf(value):
    if not isinstance(value, str) or not re.fullmatch(r"[\d.\-\s]{11,24}", value):
        return None
    cpf = re.sub(r"[^0-9]", "", value)
    if len(cpf) != 11 or len(set(cpf)) == 1:
        return None
    for length in (9, 10):
        total = sum(
            int(digit) * (length + 1 - index)
            for index, digit in enumerate(cpf[:length])
        )
        if ((total * 10) % 11) % 10 != int(cpf[length]):
            return None
    return cpf


def identity_key(tenant_id, cpf):
    secret = os.environ.get("BDC_IDENTITY_KEY")
    if not secret or len(secret) < 32:
        return None
    return hmac.new(
        secret.encode(), f"{tenant_id}:{cpf}".encode(), hashlib.sha256
    ).hexdigest()


def request_person(cpf, secrets):
    try:
        with httpx.Client(trust_env=False, follow_redirects=False, timeout=8) as client:
            response = client.post(
                ENDPOINT,
                headers={
                    "AccessToken": secrets["access_token"],
                    "TokenId": secrets["token_id"],
                },
                json={
                    "q": f"doc{{{cpf}}}",
                    "Datasets": f"{DATASET}[TaxIdNumber,{','.join(FIELDS)}]",
                    "Limit": 1,
                },
            )
            payload = response.json()
        query_id = payload.get("QueryId")
        try:
            query_id = str(UUID(str(query_id)))
        except (ValueError, TypeError):
            query_id = None
        billable = payload.get("Billable")
        billable = billable if isinstance(billable, bool) else None
        if not response.is_success:
            return "provider_error", query_id, billable, None
        results = payload.get("Result")
        statuses = payload.get("Status", {}).get(DATASET, [])
        codes = {row.get("Code") for row in statuses}
        if not results and codes in ({0}, {1}, {-204}):
            return "not_found", query_id, billable, None
        if codes != {0} or not isinstance(results, list) or len(results) != 1:
            return "provider_error", query_id, billable, None
        data = results[0].get("BasicData", {})
        if normalized_cpf(data.get("TaxIdNumber")) != cpf:
            return "identity_mismatch", query_id, billable, None
        snapshot = {}
        for field, name in FIELDS.items():
            value = data.get(field)
            if not isinstance(value, str) or not value.strip() or len(value) > 240:
                continue
            if name in ("birth_date", "source_updated_at"):
                try:
                    value = datetime.fromisoformat(value).date().isoformat()
                except ValueError:
                    continue
                if value[:4] == "0001":
                    continue
            snapshot[name] = value
        return "success", query_id, billable, snapshot
    except (httpx.HTTPError, ValueError, AttributeError, TypeError):
        return "unknown", None, None, None


def mutex(db, key):
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"), {"key": key}
    )


def latest(db, access, key):
    return db.scalar(
        select(EnrichmentAttempt)
        .where(
            EnrichmentAttempt.tenant_id == access.tenant_id,
            EnrichmentAttempt.identity_key == key,
        )
        .order_by(EnrichmentAttempt.started_at.desc(), EnrichmentAttempt.id.desc())
        .limit(1)
    )


def state(db, access, key, include_fields=True):
    current = latest(db, access, key)
    snapshot = db.get(EnrichmentSnapshot, (access.tenant_id, key))
    status = current.status if current else "ready"
    if status in ("reserved", "pending"):
        status = "unknown" if now() - current.started_at >= LEASE else "pending"
    fields = {}
    if snapshot and include_fields:
        try:
            fields = decrypt_credentials(snapshot.payload)
        except (KeyError, InvalidToken, ValueError):
            status = "unavailable"
    return {
        "status": status,
        "last_success": snapshot.last_success if snapshot else None,
        "fields": fields,
        "eligible_for_first_use": not current and not snapshot,
    }


def resolve_customer(db, access, customer_id):
    from zoneinfo import ZoneInfo

    store, source = source_context(db, access)
    row = customer(
        db,
        access,
        source,
        customer_id,
        now().astimezone(ZoneInfo(store.timezone)).date(),
    )
    return normalized_cpf(row["tax_id"])


def access_with_permission(claims, store_id):
    access = crm_access(claims, store_id)
    _, grants = store_access(claims, store_id)
    if "crm:enrich" not in grants:
        raise HTTPException(403, "Sem permissão para consultar dados complementares")
    return access


def platform_ready():
    return bool(
        os.getenv("CREDENTIAL_KEY") and len(os.getenv("BDC_IDENTITY_KEY", "")) >= 32
    )


def available(db, access, cpf):
    if not cpf:
        return None, None, {"status": "missing_cpf"}
    account = db.get(EnrichmentAccount, access.tenant_id)
    if not account or not account.enabled:
        return None, None, {"status": "disabled"}
    key = identity_key(access.tenant_id, cpf)
    if not key or not account.credentials or not os.environ.get("CREDENTIAL_KEY"):
        return None, None, {"status": "unavailable"}
    return account, key, None


@router.get(STORE_PATH + "/customers/{customer_id}/enrichment")
def read_enrichment(
    store_id: str, customer_id: str, response: Response, claims=Depends(identity)
):
    access = access_with_permission(claims, store_id)
    private(response)
    with tenant_session(access) as db:
        cpf = resolve_customer(db, access, customer_id)
        _, key, problem = available(db, access, cpf)
        info = problem or state(db, access, key)
        return {**info, "cpf": f"***.***.***-{cpf[-2:]}" if cpf else None}


class Lookup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    refresh: bool = False


@router.post(STORE_PATH + "/customers/{customer_id}/enrichment")
def enrich(
    store_id: str,
    customer_id: str,
    value: Lookup,
    claims=Depends(identity),
    idempotency_key: str = Header(min_length=8, max_length=100),
):
    access = access_with_permission(claims, store_id)
    with tenant_session(access, write=True) as db:
        cpf = resolve_customer(db, access, customer_id)
        account, key, problem = available(db, access, cpf)
        if problem:
            return problem
        mutex(db, "bdc:" + access.tenant_id + ":" + key)
        previous = latest(db, access, key)
        operation = hashlib.sha256(
            f"{access.subject}:{idempotency_key}".encode()
        ).hexdigest()
        duplicate = db.scalar(
            select(EnrichmentAttempt).where(
                EnrichmentAttempt.tenant_id == access.tenant_id,
                EnrichmentAttempt.operation_id == operation,
            )
        )
        if duplicate and duplicate.identity_key != key:
            raise HTTPException(409, "Chave de consulta já utilizada")
        if duplicate or (
            previous
            and (
                not value.refresh
                or (
                    previous.status in ("reserved", "pending")
                    and now() - previous.started_at < LEASE
                )
            )
        ):
            return state(db, access, key)
        try:
            secrets = decrypt_credentials(account.credentials)
        except (KeyError, ValueError, InvalidToken):
            return {"status": "unavailable"}
        attempt_id = uid()
        db.add(
            EnrichmentAttempt(
                id=attempt_id,
                tenant_id=access.tenant_id,
                identity_key=key,
                operation_id=operation,
                provider="bigdatacorp",
                dataset=DATASET,
                status="reserved",
            )
        )
    with tenant_session(access, write=True) as db:
        attempt = db.get(EnrichmentAttempt, attempt_id)
        attempt.status = "pending"
        attempt.started_at = now()
    status, query_id, billable, result = request_person(cpf, secrets)
    with tenant_session(access, write=True) as db:
        mutex(db, "bdc:" + access.tenant_id + ":" + key)
        attempt = db.get(EnrichmentAttempt, attempt_id)
        attempt.status, attempt.query_id, attempt.billable = status, query_id, billable
        snapshot = db.get(EnrichmentSnapshot, (access.tenant_id, key))
        stored_at = now()
        if status == "success":
            payload = encrypt_credentials(result)
            if not snapshot:
                db.add(
                    EnrichmentSnapshot(
                        tenant_id=access.tenant_id,
                        identity_key=key,
                        payload=payload,
                        query_id=query_id,
                        last_success=stored_at,
                    )
                )
            elif snapshot.last_success <= attempt.started_at:
                snapshot.payload, snapshot.query_id, snapshot.last_success = (
                    payload,
                    query_id,
                    stored_at,
                )
        db.flush()
        try:
            current_access = access_with_permission(claims, store_id)
            current = resolve_customer(db, current_access, customer_id)
        except HTTPException:
            return {"status": "identity_changed"}
        if current != cpf:
            return {"status": "identity_changed"}
        return state(db, access, key)


class Configuration(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool
    access_token: SecretStr | None = None
    token_id: SecretStr | None = None


@router.get("/api/v1/tenants/{tenant_id}/integrations/bigdatacorp")
def read_config(tenant_id: str, response: Response, claims=Depends(identity)):
    tenant_owner(claims, tenant_id)
    private(response)
    with tenant_session(Access(tenant_id, "", claims["sub"], "owner", False)) as db:
        account = db.get(EnrichmentAccount, tenant_id)
        return {
            "enabled": bool(account and account.enabled),
            "credentials_saved": bool(account and account.credentials),
            "available": platform_ready(),
        }


@router.put("/api/v1/tenants/{tenant_id}/integrations/bigdatacorp")
def save_config(tenant_id: str, value: Configuration, claims=Depends(identity)):
    tenant_owner(claims, tenant_id)
    if not platform_ready():
        raise HTTPException(503, "Integração indisponível no momento")
    with tenant_session(
        Access(tenant_id, "", claims["sub"], "owner", False), write=True
    ) as db:
        mutex(db, "bdc-account:" + tenant_id)
        account = db.get(EnrichmentAccount, tenant_id)
        if not account:
            account = EnrichmentAccount(
                tenant_id=tenant_id, credentials="", enabled=False
            )
            db.add(account)
        if value.access_token or value.token_id:
            if not value.access_token or not value.token_id:
                raise HTTPException(422, "Informe AccessToken e TokenId")
            token, token_id = (
                value.access_token.get_secret_value(),
                value.token_id.get_secret_value(),
            )
            if not 1 <= len(token) <= 8192 or not 1 <= len(token_id) <= 1024:
                raise HTTPException(422, "Credenciais inválidas")
            account.credentials = encrypt_credentials(
                {"access_token": token, "token_id": token_id}
            )
        if value.enabled and not account.credentials:
            raise HTTPException(422, "Informe as credenciais para ativar a integração")
        account.enabled = value.enabled
        return {
            "enabled": account.enabled,
            "credentials_saved": bool(account.credentials),
        }


@router.get("/api/v1/tenants/{tenant_id}/usage/bigdatacorp")
def monthly_usage(
    tenant_id: str,
    response: Response,
    period: str = Query(pattern=r"^20[0-9]{2}-(0[1-9]|1[0-2])$"),
    claims=Depends(identity),
):
    tenant_owner(claims, tenant_id)
    private(response)
    first, end = month_bounds(period)
    with tenant_session(Access(tenant_id, "", claims["sub"], "owner", False)) as db:
        status = case(
            (
                (EnrichmentAttempt.status == "pending")
                & (EnrichmentAttempt.started_at <= now() - LEASE),
                "unknown",
            ),
            else_=EnrichmentAttempt.status,
        )
        data = db.execute(
            select(status, EnrichmentAttempt.billable, func.count())
            .where(
                EnrichmentAttempt.tenant_id == tenant_id,
                EnrichmentAttempt.started_at
                >= datetime.combine(first, time.min, timezone.utc),
                EnrichmentAttempt.started_at
                < datetime.combine(end, time.min, timezone.utc),
            )
            .group_by(status, EnrichmentAttempt.billable)
        ).all()
        outcomes, billability = Counter(), Counter()
        reserved = 0
        for result, billable, count in data:
            if result == "reserved":
                reserved += count
            else:
                outcomes[result] += count
                billability[billable] += count
        return {
            "period": period,
            "timezone": "UTC",
            "provider": "bigdatacorp",
            "dataset": DATASET,
            "requests": sum(outcomes.values()),
            "reserved_without_dispatch": reserved,
            "outcomes": dict(outcomes),
            "billable": billability[True],
            "non_billable": billability[False],
            "billability_unknown": billability[None],
        }
