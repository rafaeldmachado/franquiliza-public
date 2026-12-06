"""Bounded HTTP transport, shared egress throttling and durable token rotation."""

import hashlib
import logging
import os
import re
import time
from datetime import datetime, timedelta
from dataclasses import replace
from uuid import UUID
from email.utils import parsedate_to_datetime

import httpx
import simplejson as json
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select, func
from sqlalchemy.dialects.postgresql import insert
from tenacity import (
    Retrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_random_exponential,
)

from ..db import Connection, Session, now
from ..erp_models import RateLimit
from . import varejonline

log = logging.getLogger(__name__)


class ERPError(Exception):
    """Messages are fixed codes; never include URLs, bodies, tokens or PII."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


class ReconnectRequired(ERPError):
    pass


class StreamUnavailable(ERPError):
    pass


class TransientERPError(ERPError):
    pass


class RetryLater(ERPError):
    def __init__(self, seconds, code="rate_limited"):
        super().__init__(code)
        self.seconds = max(1, seconds)


def connection_lock_key(connection_id):
    return int.from_bytes(
        hashlib.blake2b(("erp:" + connection_id).encode(), digest_size=8).digest(),
        "big",
        signed=True,
    )


def encrypt_credentials(credentials):
    return (
        Fernet(os.environ["CREDENTIAL_KEY"].encode())
        .encrypt(json.dumps(credentials).encode())
        .decode()
    )


def decrypt_credentials(value):
    return json.loads(Fernet(os.environ["CREDENTIAL_KEY"].encode()).decrypt(value.encode()))


def validate_token(token, previous=None):
    if (
        not isinstance(token, dict)
        or not isinstance(token.get("access_token"), str)
        or not token["access_token"]
    ):
        raise ERPError("invalid_token_response")
    if (
        previous
        and previous.get("cnpj_empresa")
        and token.get("cnpj_empresa")
        and previous["cnpj_empresa"] != token["cnpj_empresa"]
    ):
        raise ReconnectRequired("erp_company_changed")
    merged = {**(previous or {}), **token}
    if not merged.get("refresh_token"):
        raise ERPError("missing_refresh_token")
    lifetime = int(token.get("expires_in", 1800))
    if lifetime <= 0:
        raise ERPError("invalid_token_expiry")
    merged["expires_at"] = (now() + timedelta(seconds=lifetime)).isoformat()
    return merged


def rate_key():
    # All replicas behind one IP must use the same key, even across ERP accounts.
    return "varejonline:" + os.getenv("ERP_EGRESS_GROUP", "default")


def acquire_rate_slot():
    interval = max(0.2, float(os.getenv("ERP_REQUEST_INTERVAL_SECONDS", "0.25")))
    with Session.begin() as db:
        db.execute(
            insert(RateLimit)
            .values(id=rate_key(), next_request_at=now())
            .on_conflict_do_nothing()
        )
        gate = db.scalar(
            select(RateLimit).where(RateLimit.id == rate_key()).with_for_update()
        )
        clock = db.scalar(select(func.clock_timestamp()))
        if gate.blocked_until and gate.blocked_until > clock:
            raise RetryLater((gate.blocked_until - clock).total_seconds())
        slot = max(clock, gate.next_request_at)
        delay = (slot - clock).total_seconds()
        if delay > 2:
            raise RetryLater(delay, "throttle_busy")
        gate.next_request_at = slot + timedelta(seconds=interval)
    if delay > 0:
        time.sleep(delay)


def block_rate_limit(seconds):
    with Session.begin() as db:
        db.execute(
            insert(RateLimit)
            .values(id=rate_key(), next_request_at=now())
            .on_conflict_do_nothing()
        )
        gate = db.scalar(
            select(RateLimit).where(RateLimit.id == rate_key()).with_for_update()
        )
        until = db.scalar(select(func.clock_timestamp())) + timedelta(seconds=seconds)
        gate.blocked_until = (
            max(gate.blocked_until, until) if gate.blocked_until else until
        )


def retry_after(value, default=180):
    try:
        seconds = float(value)
    except (ValueError, TypeError):
        try:
            seconds = (parsedate_to_datetime(value) - now()).total_seconds()
        except (ValueError, TypeError, OverflowError):
            seconds = default
    return min(86400, max(default, seconds))


class VarejonlineClient:
    def __init__(self, connection_id, *, transport=None, limiter=acquire_rate_slot):
        self.connection_id = connection_id
        self.limiter = limiter
        self.http = httpx.Client(
            base_url=varejonline.BASE_URL,
            timeout=httpx.Timeout(60, connect=10, pool=10),
            limits=httpx.Limits(max_connections=2, max_keepalive_connections=2),
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        )
        self.credentials = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.http.close()

    def ensure_token(self, force=False):
        # The caller must own the connection advisory lock until this client closes.
        if self.credentials is None:
            with Session() as db:
                connection = db.get(Connection, self.connection_id)
                try:
                    self.credentials = json.loads(
                        Fernet(os.environ["CREDENTIAL_KEY"].encode()).decrypt(
                            connection.credentials.encode()
                        )
                    )
                except (InvalidToken, ValueError, KeyError, TypeError):
                    raise ReconnectRequired("invalid_credentials") from None
        try:
            expiry = datetime.fromisoformat(self.credentials["expires_at"])
            if expiry.tzinfo is None:
                raise ValueError()
        except (KeyError, ValueError, TypeError):
            raise ReconnectRequired("invalid_credentials") from None
        if not force and expiry > now() + timedelta(minutes=2):
            return
        self.limiter()
        try:
            response = self.http.post(
                varejonline.TOKEN_URL,
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": self.credentials["refresh_token"],
                    "client_id": os.environ["VAREJONLINE_CLIENT_ID"],
                    "client_secret": os.environ["VAREJONLINE_CLIENT_SECRET"],
                },
            )
        except httpx.TransportError:
            raise TransientERPError("token_transport_error") from None
        if response.status_code in (400, 401):
            raise ReconnectRequired("refresh_rejected")
        self._check_response(response)
        try:
            credentials = validate_token(response.json(), self.credentials)
        except (ValueError, TypeError):
            raise ERPError("invalid_token_response") from None
        # Commit immediately: page failures cannot roll back a rotated refresh token.
        with Session.begin() as db:
            db.get(Connection, self.connection_id).credentials = encrypt_credentials(
                credentials
            )
        self.credentials = credentials

    def _check_response(self, response):
        status = response.status_code
        if status == 429:
            delay = retry_after(response.headers.get("Retry-After"))
            block_rate_limit(delay)
            raise RetryLater(delay)
        if status in (403, 404):
            raise StreamUnavailable(f"http_{status}")
        if status in (408, 425) or 500 <= status < 600:
            raise TransientERPError(f"http_{status}")
        if status != 200:
            raise ERPError(f"http_{status}")

    def _confirmed_empty(self, response, resource):
        accounting_list = resource.name == "accounting_accounts" and resource.paginated
        if not (accounting_list or resource.singleton):
            return False
        media_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip()
        if media_type.lower() != "application/json":
            return False
        limit = min(
            4096, int(os.getenv("ERP_MAX_RESPONSE_BYTES", str(32 * 1024 * 1024)))
        )
        body = bytearray()
        for chunk in response.iter_bytes():
            if len(body) + len(chunk) > limit:
                return False
            body.extend(chunk)
        try:
            payload = json.loads(bytes(body))
        except (ValueError, UnicodeError):
            return False
        if not isinstance(payload, dict):
            return False
        message = payload.get("mensagem")
        if accounting_list:
            # This endpoint rejects even offset zero when the date filter matches no rows.
            return message == "Não foram encontrados registros."
        kind = resource.name.partition(":")[0]
        if (
            kind == "invoice_cancel_xml"
            and message == "nota.fiscal.erro.mensageria.cancelamento.sem.xml"
        ):
            return True
        return (
            kind == "invoice_xml"
            and isinstance(message, str)
            and re.fullmatch(
                r"Nota fiscal não encontrada no DFe\. Chave=[0-9]{44}", message
            )
            is not None
        )

    def _get(self, resource, params):
        self.ensure_token()
        for authorization_attempt in range(2):
            self.limiter()
            try:
                with self.http.stream(
                    "GET",
                    resource.path,
                    params=params,
                    headers={
                        "Authorization": "Bearer " + self.credentials["access_token"],
                        "Accept": "application/json",
                    },
                ) as response:
                    if response.status_code == 401:
                        if authorization_attempt:
                            raise ReconnectRequired("access_rejected")
                    else:
                        if response.status_code == 400 and self._confirmed_empty(
                            response, resource
                        ):
                            return []
                        self._check_response(response)
                        size = 0
                        chunks = []
                        maximum = int(
                            os.getenv("ERP_MAX_RESPONSE_BYTES", str(32 * 1024 * 1024))
                        )
                        for chunk in response.iter_bytes():
                            size += len(chunk)
                            if size > maximum:
                                raise ERPError("response_too_large")
                            chunks.append(chunk)
                        # Some Varejonline lists send HTTP 200 with no body for an empty page.
                        if (
                            resource.allow_empty_page_body
                            and resource.paginated
                            and size == 0
                        ):
                            content_type = response.headers.get("Content-Type", "")
                            media_type = content_type.split(";", 1)[0].strip().lower()
                            if media_type == "application/json":
                                return []
                        try:
                            payload = json.loads(b"".join(chunks), use_decimal=True)
                        except (ValueError, UnicodeError):
                            raise ERPError("invalid_json") from None
                        if resource.object_response:
                            if not isinstance(payload, dict):
                                raise ERPError("invalid_object_response")
                            return [payload]
                        if resource.singleton:
                            if not isinstance(payload, dict) or not isinstance(
                                payload.get("xml"), str
                            ):
                                raise ERPError("invalid_artifact_response")
                            return [payload]
                        if not isinstance(payload, list) or any(
                            not isinstance(item, dict) for item in payload
                        ):
                            raise ERPError("invalid_list_response")
                        return payload
            except httpx.TransportError:
                raise TransientERPError("transport_error") from None
            self.ensure_token(force=True)
        raise ReconnectRequired("access_rejected")

    def fetch(self, resource, params):
        for attempt in Retrying(
            stop=stop_after_attempt(3),
            wait=wait_random_exponential(multiplier=0.5, max=4),
            retry=retry_if_exception_type(TransientERPError),
            reraise=True,
        ):
            with attempt:
                return self._get(resource, params)

    def fetch_one(self, resource, external_id):
        if not str(external_id).isdecimal():
            raise ERPError("invalid_external_id")
        detail = replace(
            resource,
            path=resource.path + "/" + str(external_id),
            object_response=True,
            paginated=False,
        )
        return self.fetch(detail, {})[0]

    def manage_webhook(self, method, path, payload=None):
        if method not in ("POST", "DELETE", "GET") or not (
            path == "webhook" or path.startswith("webhook/")
        ):
            raise ERPError("invalid_webhook_operation")
        self.ensure_token()
        for attempt in range(2):
            self.limiter()
            try:
                response = self.http.request(
                    method,
                    path,
                    json=payload,
                    headers={
                        "Authorization": "Bearer " + self.credentials["access_token"]
                    },
                )
            except httpx.TransportError:
                raise TransientERPError("webhook_transport_error") from None
            if response.status_code == 401 and attempt == 0:
                self.ensure_token(force=True)
                continue
            if method == "GET" and response.status_code == 200:
                try:
                    body = response.json()
                    if not isinstance(body, dict):
                        raise ValueError()
                    return body
                except ValueError:
                    raise ERPError("invalid_webhook_response") from None
            if method == "DELETE" and response.status_code in (200, 204, 404):
                return None
            if response.status_code not in (200, 201):
                self._check_response(response)
            try:
                result = response.json()
                if str(result.get("codigoMensagem", "0")) != "0":
                    raise ValueError()
                return str(UUID(result["idRecurso"]))
            except (ValueError, KeyError, TypeError):
                raise ERPError("invalid_webhook_registration") from None
        raise ReconnectRequired("access_rejected")
