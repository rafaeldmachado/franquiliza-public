"""OAuth-first setup. Source branch identity is selected only after authorization."""

import os
import json
import secrets
from contextlib import contextmanager
from typing import Literal
from urllib.parse import urlencode

from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import delete, select, text

from ..auth import authorize, identity, store_access
from ..db import Connection, OAuthState, engine, tenant_session
from ..erp_models import SourceRecord
from .api import ERPConfig, connection_for
from .client import (
    ERPError,
    ReconnectRequired,
    RetryLater,
    StreamUnavailable,
    VarejonlineClient,
    connection_lock_key,
)
from . import varejonline as vo

router = APIRouter(prefix="/api/v1/stores/{store_id}")
PROVIDERS = (
    {
        "id": "varejonline",
        "type": "erp",
        "name": "Varejonline",
        "logo_path": "/integration-logos/varejonline.png",
        "description": "Produtos, estoque, vendas e financeiro.",
        "implemented": True,
    },
    {
        "id": "omie",
        "type": "erp",
        "name": "Omie",
        "logo_path": "/integration-logos/omie.png",
        "description": "Gestão comercial e financeira.",
        "implemented": False,
    },
    {
        "id": "bling",
        "type": "erp",
        "name": "Bling",
        "logo_path": "/integration-logos/bling.png",
        "description": "Vendas, estoque e comércio eletrônico.",
        "implemented": False,
    },
    {
        "id": "totvs-protheus",
        "type": "erp",
        "name": "TOTVS Protheus",
        "logo_path": "/integration-logos/totvs-protheus.png",
        "description": "Operações, compras e financeiro.",
        "implemented": False,
    },
    {
        "id": "inter",
        "type": "bank",
        "name": "Banco Inter",
        "logo_path": "/integration-logos/inter.svg",
        "description": "Consulta diária de saldo da conta PJ.",
        "implemented": True,
    },
)


class IntegrationProvider(BaseModel):
    id: str
    type: Literal["erp", "bank"]
    name: str
    logo_path: str
    description: str
    implemented: bool
    configured: bool


class IntegrationCatalog(BaseModel):
    items: list[IntegrationProvider]


def configured():
    return all(
        os.getenv(key)
        for key in (
            "VAREJONLINE_CLIENT_ID",
            "VAREJONLINE_CLIENT_SECRET",
            "VAREJONLINE_REDIRECT_URI",
            "CREDENTIAL_KEY",
        )
    )


def authorization_url(db, connection):
    # Keep the nonce namespace for installations explicitly using /auth/callback.
    # Direct API callbacks validate the same full stored nonce server-side.
    state = "vo." + secrets.token_urlsafe(32)
    db.execute(delete(OAuthState).where(OAuthState.connection_id == connection.id))
    db.add(OAuthState(id=state, connection_id=connection.id))
    return (
        "https://integrador.varejonline.com.br/apps/oauth/authorization?"
        + urlencode(
            {
                "client_id": os.environ["VAREJONLINE_CLIENT_ID"],
                "response_type": "code",
                "redirect_uri": os.environ["VAREJONLINE_REDIRECT_URI"],
                "state": state,
            }
        )
    )


@router.get("/integrations", response_model=IntegrationCatalog)
def providers(store_id: str, c=Depends(identity)):
    _, grants = store_access(c, store_id)
    if "connections:write" not in grants:
        raise HTTPException(403, "Sem permissão para esta ação")
    available = {
        "varejonline": configured(),
        "inter": bool(os.getenv("CREDENTIAL_KEY")),
    }
    return {
        "items": [
            {**p, "configured": available.get(p["id"], False)}
            for p in PROVIDERS
            if p["type"] == "erp" or "bi_cash:read" in grants
        ]
    }


@router.post("/integrations/{provider}/authorize")
def start_authorization(store_id: str, provider: str, c=Depends(identity)):
    access = authorize(c, store_id, "connections:write")
    if provider != "varejonline":
        raise HTTPException(422, "Esta integração ainda não está disponível")
    if not configured():
        raise HTTPException(503, "A integração aguarda configuração da plataforma")
    from ..main import audit, lock_store

    with tenant_session(access, write=True) as db:
        lock_store(db, access)
        connection = db.scalar(
            select(Connection)
            .where(
                Connection.tenant_id == access.tenant_id,
                Connection.store_id == store_id,
                Connection.provider == provider,
                Connection.branch_id == "",
                Connection.status.in_(
                    (
                        "disconnected",
                        "awaiting_authorization",
                        "branch_selection_required",
                    )
                ),
            )
            .order_by(Connection.id)
            .limit(1)
        )
        if connection is None:
            connection = Connection(
                tenant_id=access.tenant_id,
                store_id=store_id,
                provider=provider,
                branch_id="",
                config=ERPConfig().model_dump(mode="json"),
            )
            db.add(connection)
            db.flush()
        # Do not interrupt a token exchange or a source-branch selection.
        if not db.scalar(
            text("SELECT pg_try_advisory_xact_lock(:key)"),
            {"key": connection_lock_key(connection.id)},
        ):
            raise HTTPException(409, "Aguarde a autorização em andamento")
        url = authorization_url(db, connection)
        if connection.status != "branch_selection_required":
            connection.status = "awaiting_authorization"
        audit(
            db,
            access,
            "connection.authorization_started",
            {"connection_id": connection.id, "provider": provider},
        )
        return {"url": url, "connection_id": connection.id}


@contextmanager
def onboarding_client(access, connection_id):
    with engine.connect() as guard:
        key = connection_lock_key(connection_id)
        if not guard.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": key}):
            raise HTTPException(409, "Aguarde a autorização em andamento")
        guard.commit()
        try:
            with tenant_session(access) as db:
                connection = connection_for(db, access, connection_id)
                if (
                    connection.provider != "varejonline"
                    or connection.status != "branch_selection_required"
                ):
                    raise HTTPException(
                        409, "Autorize a integração antes de selecionar a loja"
                    )
            with VarejonlineClient(connection_id) as client:
                yield connection, client
        except ReconnectRequired:
            with tenant_session(access, write=True) as db:
                connection_for(db, access, connection_id).status = "reconnect_required"
            raise HTTPException(409, "Autorize o Varejonline novamente") from None
        except RetryLater as error:
            raise HTTPException(
                503,
                "O ERP está ocupado. Tente novamente em instantes.",
                headers={"Retry-After": str(int(error.seconds))},
            ) from None
        except StreamUnavailable:
            raise HTTPException(
                502,
                "O ERP não permitiu consultar as lojas. Verifique o acesso autorizado.",
            ) from None
        except ERPError:
            raise HTTPException(
                502, "Não foi possível consultar o ERP. Tente novamente."
            ) from None
        finally:
            guard.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
            guard.commit()


def branch_option(item):
    if (
        not isinstance(item, dict)
        or not str(item.get("id", "")).isdecimal()
        or item.get("ativa") is not True
        or item.get("excluida") is True
        or not isinstance(item.get("nome"), str)
        or not item["nome"].strip()
    ):
        return None
    return {"id": str(item["id"]), "name": item["nome"]}


@router.get("/connections/{connection_id}/branches")
def branches(
    store_id: str,
    connection_id: str,
    offset: int = Query(default=0, ge=0, le=1000000),
    c=Depends(identity),
):
    access = authorize(c, store_id, "connections:write")
    with onboarding_client(access, connection_id) as (_, client):
        rows = client.fetch(
            vo.resource_for("branches"),
            {"inicio": offset, "quantidade": 100, "status": "ATIVO"},
        )
        return {
            "items": [option for row in rows if (option := branch_option(row))],
            "next_offset": offset + 100 if rows else None,
        }


class BranchSelection(BaseModel):
    branch_id: str = Field(min_length=1, max_length=100, pattern=r"^[0-9]+$")


def company_identity(connection):
    try:
        return json.loads(
            Fernet(os.environ["CREDENTIAL_KEY"].encode()).decrypt(
                connection.credentials.encode()
            )
        )["cnpj_empresa"]
    except (InvalidToken, ValueError, KeyError, TypeError):
        raise HTTPException(
            409, "Renove o acesso à conexão existente antes de vincular esta loja"
        ) from None


@router.post("/connections/{connection_id}/branch")
def select_branch(
    store_id: str, connection_id: str, value: BranchSelection, c=Depends(identity)
):
    access = authorize(c, store_id, "connections:write")
    with onboarding_client(access, connection_id) as (_, client):
        # Never trust a name/id supplied by the browser: re-read under this OAuth grant.
        option = branch_option(
            client.fetch_one(vo.resource_for("branches"), value.branch_id)
        )
        if option is None or option["id"] != value.branch_id:
            raise HTTPException(422, "Selecione uma loja ativa autorizada no ERP")
        with tenant_session(access, write=True) as db:
            connection = connection_for(db, access, connection_id)
            if connection.branch_id or db.scalar(
                select(SourceRecord.id)
                .where(SourceRecord.connection_id == connection_id)
                .limit(1)
            ):
                raise HTTPException(409, "A loja desta conexão já foi vinculada")
            from ..main import lock_store

            lock_store(db, access)
            company = company_identity(connection)
            duplicates = db.scalars(
                select(Connection).where(
                    Connection.tenant_id == access.tenant_id,
                    Connection.store_id == store_id,
                    Connection.provider == connection.provider,
                    Connection.branch_id == option["id"],
                    Connection.id != connection.id,
                    Connection.credentials != "",
                )
            ).all()
            if any(company_identity(other) == company for other in duplicates):
                raise HTTPException(
                    409,
                    "Esta loja já está vinculada. Renove o acesso à conexão existente.",
                )
            connection.branch_id = option["id"]
            connection.config = {
                **connection.config,
                "source": {"branch_name": option["name"]},
            }
            connection.status = "connected"
            from ..main import audit

            audit(
                db,
                access,
                "connection.branch_selected",
                {"connection_id": connection_id, "branch_id": option["id"]},
            )
        return {"id": connection_id, "status": "connected"}


@router.delete("/connections/{connection_id}/onboarding")
def cancel_onboarding(store_id: str, connection_id: str, c=Depends(identity)):
    access = authorize(c, store_id, "connections:write")
    with tenant_session(access, write=True) as db:
        connection = connection_for(db, access, connection_id, lock=True)
        if (
            connection.branch_id
            or connection.status == "connected"
            or db.scalar(
                select(SourceRecord.id)
                .where(SourceRecord.connection_id == connection_id)
                .limit(1)
            )
        ):
            raise HTTPException(
                409, "Uma conexão vinculada não pode ser descartada por esta ação"
            )
        db.execute(delete(OAuthState).where(OAuthState.connection_id == connection_id))
        connection.credentials = ""
        connection.status = "disconnected"
        from ..main import audit

        audit(
            db,
            access,
            "connection.onboarding_canceled",
            {"connection_id": connection_id},
        )
    return {"ok": True}
