"""One-use OAuth state, company binding and branch verification."""

import os
from datetime import timedelta

import httpx
import simplejson as json
from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException
from sqlalchemy import select, text

from ..db import Connection, OAuthState, Session, engine, now
from ..erp_models import SyncStream
from . import varejonline
from .client import (
    ERPError,
    RetryLater,
    acquire_rate_slot,
    connection_lock_key,
    encrypt_credentials,
    validate_token,
)


def authorization_context(state):
    with Session() as db:
        pending = db.get(OAuthState, state)
        if not pending or now() - pending.created_at > timedelta(minutes=10):
            raise HTTPException(400, "Autorização expirada")
        connection = db.get(Connection, pending.connection_id)
        return {"store_id": connection.store_id, "connection_id": connection.id}


def complete_authorization(code, state):
    with Session() as db:
        pending = db.get(OAuthState, state)
        if not pending or now() - pending.created_at > timedelta(minutes=10):
            raise HTTPException(400, "Autorização expirada")
        connection_id = pending.connection_id
    key = connection_lock_key(connection_id)
    with engine.connect() as guard:
        if not guard.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": key}):
            raise HTTPException(
                409, "Sincronização em andamento; tente autorizar novamente"
            )
        guard.commit()
        try:
            with Session.begin() as db:
                pending = db.scalar(
                    select(OAuthState).where(OAuthState.id == state).with_for_update()
                )
                if not pending or now() - pending.created_at > timedelta(minutes=10):
                    raise HTTPException(400, "Autorização expirada")
                connection = db.get(Connection, pending.connection_id)
                previous_company = None
                if connection.credentials:
                    try:
                        previous = json.loads(
                            Fernet(os.environ["CREDENTIAL_KEY"].encode()).decrypt(
                                connection.credentials.encode()
                            )
                        )
                        previous_company = previous.get("cnpj_empresa")
                    except (InvalidToken, ValueError):
                        raise HTTPException(
                            409,
                            "Credencial anterior ilegível; restaure a chave de criptografia",
                        ) from None
                branch_id = connection.branch_id
                branch_label = None
                db.delete(
                    pending
                )  # consumed before network I/O, including failed exchanges
            try:
                acquire_rate_slot()
                with httpx.Client(
                    timeout=httpx.Timeout(20, connect=10),
                    follow_redirects=False,
                    trust_env=False,
                ) as client:
                    response = client.post(
                        varejonline.TOKEN_URL,
                        data={
                            "grant_type": "authorization_code",
                            "code": code,
                            "client_id": os.environ["VAREJONLINE_CLIENT_ID"],
                            "client_secret": os.environ["VAREJONLINE_CLIENT_SECRET"],
                            "redirect_uri": os.environ["VAREJONLINE_REDIRECT_URI"],
                        },
                    )
                    if response.status_code != 200:
                        raise HTTPException(502, "Falha na autorização do ERP")
                    token = validate_token(response.json())
                    company = token.get("cnpj_empresa")
                    if not company or (
                        previous_company and company != previous_company
                    ):
                        raise HTTPException(
                            409,
                            "A empresa do ERP não corresponde à conexão; crie outra conexão",
                        )
                    if branch_id:
                        acquire_rate_slot()
                        response = client.get(
                            varejonline.BASE_URL + "entidades/" + branch_id,
                            headers={
                                "Authorization": "Bearer " + token["access_token"]
                            },
                        )
                        if response.status_code != 200:
                            raise HTTPException(
                                502, "Não foi possível validar a filial do ERP"
                            )
                        branch = response.json()
                        if (
                            not isinstance(branch, dict)
                            or str(branch.get("id")) != branch_id
                        ):
                            raise HTTPException(409, "Filial do ERP inválida")
                        if (
                            isinstance(branch.get("nome"), str)
                            and branch["nome"].strip()
                        ):
                            branch_label = branch["nome"]
            except RetryLater as error:
                raise HTTPException(
                    503,
                    "Limite do ERP; autorize novamente mais tarde",
                    headers={"Retry-After": str(int(error.seconds))},
                ) from None
            except (httpx.TransportError, ValueError, ERPError):
                raise HTTPException(
                    502, "Resposta inválida na autorização do ERP"
                ) from None
            with Session.begin() as db:
                connection = db.get(Connection, connection_id)
                from .datasets import upstream_namespace

                connection.credentials = encrypt_credentials(token)
                connection.upstream_namespace = upstream_namespace(company)
                if branch_label:
                    connection.config = {
                        **connection.config,
                        "source": {
                            **connection.config.get("source", {}),
                            "branch_name": branch_label,
                        },
                    }
                connection.status = (
                    "connected" if branch_id else "branch_selection_required"
                )
                for stream in db.scalars(
                    select(SyncStream).where(
                        SyncStream.connection_id == connection_id,
                        SyncStream.status == "failed",
                    )
                ):
                    stream.status = "pending"
                    stream.next_poll_at = now()
                    stream.error = None
                result = {
                    "store_id": connection.store_id,
                    "connection_id": connection.id,
                }
            return result
        finally:
            guard.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
            guard.commit()


def reject_authorization(state):
    """Cancellation consumes only a valid ERP nonce, preserving any existing connection."""
    with Session.begin() as db:
        pending = db.scalar(
            select(OAuthState).where(OAuthState.id == state).with_for_update()
        )
        if not pending or now() - pending.created_at > timedelta(minutes=10):
            raise HTTPException(400, "Autorização expirada")
        connection = db.get(Connection, pending.connection_id)
        result = {"store_id": connection.store_id, "connection_id": connection.id}
        if connection.status == "awaiting_authorization":
            connection.status = "disconnected"
        db.delete(pending)
        return result
