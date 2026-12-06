"""Store-scoped bank enrollment, with write-only Inter credentials."""

import hmac
import os
import re
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert

from ..auth import identity, store_access
from ..bank_models import BankBalanceFeed
from ..bi.api import private
from ..bi.bank_balances import balance_status
from ..db import Event, now, tenant_session
from ..operations import audit, lock_store
from .bank_transport import BankProviderError
from .client import encrypt_credentials
from .inter import account_suffix, validate_certificate

router = APIRouter(prefix="/api/v1/stores/{store_id}/bank-integrations")


def bank_access(store_id: str, claims=Depends(identity)):
    access, grants = store_access(claims, store_id)
    if not {"connections:write", "bi_cash:read"} <= grants:
        raise HTTPException(403, "Sem permissão para gerenciar bancos")
    return access


def inter_scope(access):
    return (
        BankBalanceFeed.tenant_id == access.tenant_id,
        BankBalanceFeed.store_id == access.store_id,
        BankBalanceFeed.provider == "inter",
    )


@router.get("")
def linked_banks(response: Response, access=Depends(bank_access)):
    private(response)
    with tenant_session(access) as db:
        rows = db.execute(
            select(
                BankBalanceFeed.id,
                BankBalanceFeed.account_suffix,
                BankBalanceFeed.certificate_expires_at,
                BankBalanceFeed.last_sync_at,
                BankBalanceFeed.next_poll_at,
                BankBalanceFeed.error,
            )
            .where(*inter_scope(access))
            .order_by(BankBalanceFeed.account_suffix, BankBalanceFeed.id)
        )
        return {
            "items": [
                dict(
                    id=row.id,
                    account_suffix=row.account_suffix,
                    certificate_expires_at=row.certificate_expires_at,
                    last_sync_at=row.last_sync_at,
                    status=balance_status(row),
                )
                for row in rows
            ]
        }


class InterCredentials(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    account_number: str = Field(min_length=1, max_length=28, pattern=r"^[0-9. -]+$")
    client_id: SecretStr = Field(min_length=1, max_length=512)
    client_secret: SecretStr = Field(min_length=1, max_length=512)
    certificate: SecretStr = Field(min_length=1, max_length=16384)
    private_key: SecretStr = Field(min_length=1, max_length=16384)
    feed_id: str | None = Field(default=None, max_length=36)


async def inter_payload(request: Request):
    # The default 422 response can echo invalid input, including credential fields.
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 48 * 1024:
            raise HTTPException(
                413, "Os arquivos de credenciais excedem o tamanho permitido"
            )
        body.extend(chunk)
    try:
        return InterCredentials.model_validate_json(bytes(body))
    except ValidationError:
        raise HTTPException(
            422, "Confira o número da conta e as credenciais enviadas"
        ) from None


def previous_action(db, access, key, feed_id, kind):
    event = db.scalar(
        select(Event).where(
            Event.tenant_id == access.tenant_id,
            Event.idempotency_key == key,
        )
    )
    if event and (
        event.store_id != access.store_id
        or event.kind != kind
        or event.data.get("feed_id") != feed_id
    ):
        raise HTTPException(409, "Chave de operação já utilizada")
    return event is not None


@router.post("/inter")
def save_inter(
    response: Response,
    access=Depends(bank_access),
    value=Depends(inter_payload),
    idempotency_key: str = Header(min_length=8, max_length=100),
):
    private(response)
    idempotency_key = f"bank:{access.store_id}:{idempotency_key}"
    account_number = re.sub(r"[^0-9]", "", value.account_number).lstrip("0")
    if not 1 <= len(account_number) <= 20:
        raise HTTPException(422, "Informe o número da conta corrente com o dígito")
    reference = hmac.digest(
        os.environ["CREDENTIAL_KEY"].encode(),
        f"inter:{account_number}".encode(),
        "sha256",
    )
    feed_id = str(UUID(bytes=reference[:16], version=4))
    if value.feed_id and value.feed_id != feed_id:
        raise HTTPException(
            422, "Informe o número da conta selecionada para renovar o certificado"
        )
    credentials = {
        "account_number": account_number,
        "client_id": value.client_id.get_secret_value().strip(),
        "client_secret": value.client_secret.get_secret_value().strip(),
        "certificate": value.certificate.get_secret_value().strip(),
        "private_key": value.private_key.get_secret_value().strip(),
    }
    if not credentials["client_id"] or not credentials["client_secret"]:
        raise HTTPException(422, "Informe o Client ID e o Client Secret")

    kind = "bank_balance.configured"
    with tenant_session(access, write=True) as db:
        lock_store(db, access)
        if previous_action(db, access, idempotency_key, feed_id, kind):
            return {"id": feed_id}
        checked_at = now()
        try:
            expires_at = validate_certificate(
                credentials["certificate"], credentials["private_key"], checked_at
            )
        except BankProviderError as error:
            message = (
                "O certificado venceu"
                if str(error) == "certificate_expired"
                else "Envie o certificado e a chave privada do mesmo par emitido pelo Inter"
            )
            raise HTTPException(422, message) from None
        values = dict(
            credentials=encrypt_credentials(credentials),
            next_poll_at=checked_at,
            certificate_expires_at=expires_at,
        )
        if value.feed_id:
            updated = db.execute(
                update(BankBalanceFeed)
                .where(
                    *inter_scope(access),
                    BankBalanceFeed.id == feed_id,
                )
                .values(**values, error="credentials_pending")
            )
            if not updated.rowcount:
                raise HTTPException(404, "Conta do Inter indisponível nesta loja")
        else:
            created = db.scalar(
                insert(BankBalanceFeed)
                .values(
                    id=feed_id,
                    item_id=feed_id,
                    tenant_id=access.tenant_id,
                    store_id=access.store_id,
                    provider="inter",
                    label="Banco Inter",
                    account_suffix=account_suffix(account_number),
                    **values,
                )
                .on_conflict_do_nothing()
                .returning(BankBalanceFeed.id)
            )
            if created is None:
                raise HTTPException(
                    409,
                    "Conta já vinculada. Se estiver nesta loja, use Renovar certificado.",
                )
        audit(
            db, access, kind, {"feed_id": feed_id, "provider": "inter"}, idempotency_key
        )
    return {"id": feed_id}


@router.post("/inter/{feed_id}/pause")
def pause_inter(
    feed_id: UUID,
    response: Response,
    access=Depends(bank_access),
    idempotency_key: str = Header(min_length=8, max_length=100),
):
    private(response)
    idempotency_key = f"bank:{access.store_id}:{idempotency_key}"
    feed_id = str(feed_id)
    kind = "bank_balance.paused"
    with tenant_session(access, write=True) as db:
        lock_store(db, access)
        if not previous_action(db, access, idempotency_key, feed_id, kind):
            updated = db.execute(
                update(BankBalanceFeed)
                .where(
                    *inter_scope(access),
                    BankBalanceFeed.id == feed_id,
                )
                .values(credentials=None, next_poll_at=None, error=None)
            )
            if not updated.rowcount:
                raise HTTPException(404, "Conta do Inter indisponível nesta loja")
            audit(
                db,
                access,
                kind,
                {"feed_id": feed_id, "provider": "inter"},
                idempotency_key,
            )
    return {"id": feed_id}
