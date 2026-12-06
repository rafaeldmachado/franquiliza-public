"""Server-only transport contracts for Meta Cloud API and WAHA GOWS."""

import base64
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import hashlib
import hmac
import json
import os
import re
from urllib.parse import urlsplit

import httpx
from cryptography.fernet import InvalidToken
from fastapi import HTTPException

from .db import now
from .integrations.client import decrypt_credentials

META_ENV = (
    "CRM_META_APP_ID",
    "CRM_META_APP_SECRET",
    "CRM_META_CONFIG_ID",
    "CRM_META_GRAPH_VERSION",
    "CRM_META_VERIFY_TOKEN",
    "CREDENTIAL_KEY",
)
WAHA_ENV = ("CRM_WAHA_URL", "CRM_WAHA_KEY", "CRM_WEBHOOK_BASE_URL", "CREDENTIAL_KEY")
META_PRICING = (
    "https://developers.facebook.com/documentation/business-messaging/whatsapp/pricing/"
)
LANGUAGE = r"[a-z]{2,3}(?:_[A-Z]{2})?"
TEMPLATE_NAME = r"[a-z0-9_]{1,512}"


class ProviderError(Exception):
    def __init__(self, uncertain=False, invalid_auth=False, not_found=False):
        self.uncertain = uncertain
        self.invalid_auth = invalid_auth
        self.not_found = not_found


def missing(keys):
    return [key for key in keys if not os.getenv(key)]


def model_missing():
    return missing(("CRM_LLM_MODEL", "CRM_LLM_API_KEY"))


def https_origin(value):
    try:
        parsed = urlsplit(value.rstrip("/"))
        if (
            parsed.scheme == "https"
            and parsed.hostname
            and not (
                parsed.username
                or parsed.password
                or parsed.query
                or parsed.fragment
                or parsed.path
            )
        ):
            return parsed.geturl()
    except ValueError:
        pass
    return None


def provider_ready(provider):
    if missing(META_ENV if provider == "meta" else WAHA_ENV):
        return False
    if provider == "meta":
        return bool(re.fullmatch(r"v\d+\.\d+", os.environ["CRM_META_GRAPH_VERSION"]))
    return all(
        https_origin(os.environ[key])
        for key in ("CRM_WAHA_URL", "CRM_WEBHOOK_BASE_URL")
    )


def configured(provider):
    if not provider_ready(provider):
        raise HTTPException(503, "Integração indisponível no momento")


def credentials(channel):
    try:
        return decrypt_credentials(channel.credentials)
    except (InvalidToken, KeyError, ValueError):
        raise ProviderError(invalid_auth=True) from None


def request(method, url, **kwargs):
    try:
        with httpx.Client(trust_env=False, follow_redirects=False, timeout=8) as client:
            response = client.request(method, url, **kwargs)
        if response.is_error or response.is_redirect:
            invalid_auth = response.status_code in (401, 403)
            if response.status_code == 400:
                try:
                    invalid_auth = response.json().get("error", {}).get("code") == 190
                except (ValueError, AttributeError):
                    pass
            raise ProviderError(
                uncertain=response.status_code >= 500,
                invalid_auth=invalid_auth,
                not_found=response.status_code == 404,
            )
        return response
    except httpx.HTTPError:
        raise ProviderError(uncertain=True) from None


def json_payload(response):
    try:
        value = response.json(parse_float=Decimal)
    except ValueError:
        raise ProviderError(uncertain=True) from None
    if not isinstance(value, dict):
        raise ProviderError(uncertain=True)
    return value


def graph(method, path, token=None, params=None, data=None):
    version = os.environ["CRM_META_GRAPH_VERSION"]
    if not re.fullmatch(r"v\d+\.\d+", version) or not re.fullmatch(
        r"[A-Za-z0-9_/]+", path
    ):
        raise ProviderError()
    query = dict(params or {})
    if token:
        query["appsecret_proof"] = hmac.new(
            os.environ["CRM_META_APP_SECRET"].encode(), token.encode(), hashlib.sha256
        ).hexdigest()
    return json_payload(
        request(
            method,
            f"https://graph.facebook.com/{version}/{path}",
            headers={"Authorization": f"Bearer {token}"} if token else {},
            params=query,
            json=data,
        )
    )


def meta_binding(account_id, phone_id, token):
    phone = graph("GET", phone_id, token, {"fields": "id,display_phone_number,status"})
    after = None
    for _ in range(20):
        page = graph(
            "GET",
            f"{account_id}/phone_numbers",
            token,
            {"fields": "id", "limit": 100, **({"after": after} if after else {})},
        )
        if phone.get("id") == phone_id and any(
            row.get("id") == phone_id for row in page.get("data", [])
        ):
            return phone
        after = (
            page.get("paging", {}).get("cursors", {}).get("after")
            if page.get("paging", {}).get("next")
            else None
        )
        if not after:
            break
    raise HTTPException(
        422, "O telefone selecionado não pertence à conta WhatsApp informada"
    )


def meta_exchange(code):
    result = graph(
        "GET",
        "oauth/access_token",
        params={
            "client_id": os.environ["CRM_META_APP_ID"],
            "client_secret": os.environ["CRM_META_APP_SECRET"],
            "code": code,
        },
    )
    token = result.get("access_token")
    if not isinstance(token, str) or not token:
        raise ProviderError()
    expires = result.get("expires_in")
    expiry = (
        now() + timedelta(seconds=expires)
        if isinstance(expires, int) and expires > 0
        else None
    )
    return token, expiry


def waha(method, path, data=None, raw=False):
    configured("waha")
    base = https_origin(os.environ["CRM_WAHA_URL"])
    response = request(
        method,
        f"{base}/api/{path}",
        json=data,
        headers={
            "X-Api-Key": os.environ["CRM_WAHA_KEY"],
            "Accept": "image/png" if raw else "application/json",
        },
    )
    if raw:
        if (
            not response.content.startswith(b"\x89PNG\r\n\x1a\n")
            or len(response.content) > 256000
        ):
            raise ProviderError()
        return base64.b64encode(response.content).decode()
    return json_payload(response) if response.content else {}


def template_shape(template):
    components = template.get("components", [])
    bodies = [part for part in components if part.get("type") == "BODY"]
    supported = (
        len(bodies) == 1
        and template.get("parameter_format", "POSITIONAL") == "POSITIONAL"
        and all(part.get("type") in ("BODY", "FOOTER") for part in components)
    )
    body = bodies[0].get("text", "") if bodies else ""
    placeholders = re.findall(r"\{\{(.*?)\}\}", body)
    params = set(placeholders)
    if params != {str(i + 1) for i in range(len(params))} or len(params) > 10:
        supported = False
    footers = [part.get("text") for part in components if part.get("type") == "FOOTER"]
    return {
        "name": template.get("name"),
        "language": template.get("language"),
        "category": str(template.get("category", "")).lower(),
        "status": template.get("status"),
        "body": "\n".join([body, *(part for part in footers if isinstance(part, str))]),
        "params": len(params),
        "supported": supported,
    }


def template_page(
    channel,
    *,
    limit=25,
    after=None,
    search=None,
    name=None,
    language=None,
    category=None,
    approved=False,
):
    token = credentials(channel)["token"]
    query = {
        "fields": "name,language,category,status,components,parameter_format",
        "limit": limit,
    }
    for key, value in (
        ("name", name),
        ("name_or_content", search),
        ("after", after),
        ("language", language),
        ("category", category),
        ("status", "APPROVED" if approved else None),
    ):
        if value:
            query[key] = value
    page = graph("GET", f"{channel.account_id}/message_templates", token, query)
    data = page.get("data", [])
    paging = page.get("paging", {})
    cursor = paging.get("cursors", {}).get("after") if paging.get("next") else None
    if not isinstance(data, list) or len(data) > limit:
        raise ProviderError(uncertain=True)
    return {
        "items": [template_shape(item) for item in data if isinstance(item, dict)],
        "next_cursor": cursor
        if isinstance(cursor, str) and 0 < len(cursor) <= 1024
        else None,
    }


def provider_send(channel, conversation, message_id, body, template, params):
    if channel.provider == "meta":
        recipient = conversation.recipient
        destination = (
            {"recipient": recipient} if not recipient.isdigit() else {"to": recipient}
        )
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            **destination,
            "biz_opaque_callback_data": message_id,
            "type": "template" if template else "text",
        }
        if template:
            payload["template"] = {
                "name": template["name"],
                "language": {"code": template["language"]},
            }
            if params:
                payload["template"]["components"] = [
                    {
                        "type": "body",
                        "parameters": [
                            {"type": "text", "text": value} for value in params
                        ],
                    }
                ]
        else:
            payload["text"] = {"body": body, "preview_url": False}
        result = graph(
            "POST",
            f"{channel.remote_id}/messages",
            credentials(channel)["token"],
            data=payload,
        )
        entries = result.get("messages") or [{}]
        remote = entries[0].get("id")
    else:
        result = waha(
            "POST",
            "sendText",
            {
                "session": channel.remote_id,
                "chatId": conversation.recipient,
                "text": body,
            },
        )
        remote = result.get("id")
        if isinstance(remote, dict):
            remote = remote.get("_serialized")
    if not isinstance(remote, str) or not remote:
        raise ProviderError(uncertain=True)
    return remote


def rate_card(channel, phone, category, day: date, *, billing=None):
    """Only exact operator-pinned recipient markets and volume tiers can price a message."""
    config = channel.settings if billing is None else billing
    try:
        encoded = os.getenv("CRM_META_RATE_CARD_B64")
        entries = json.loads(
            base64.b64decode(encoded, validate=True)
            if encoded
            else os.getenv("CRM_META_RATE_CARD", "[]")
        )
        prefix_rates = [
            item
            for item in entries
            if phone
            and phone.startswith(item["calling_code"])
            and item["category"] == category
            and item["currency"] == config.get("billing_currency")
            and item["tier"] == config.get("rate_tier", {}).get(category)
            and date.fromisoformat(item["effective_on"]) <= day
            and (not item.get("through") or day <= date.fromisoformat(item["through"]))
        ]
        item = max(
            prefix_rates,
            key=lambda row: (len(row["calling_code"]), row["effective_on"]),
        )
        amount = Decimal(str(item["amount"]))
        if not amount.is_finite() or amount < 0:
            return None
        if (
            sum(
                other["calling_code"] == item["calling_code"]
                and other["effective_on"] == item["effective_on"]
                for other in prefix_rates
            )
            != 1
        ):
            return None
        return {
            key: item[key]
            for key in (
                "market",
                "calling_code",
                "category",
                "currency",
                "tier",
                "effective_on",
                "version",
            )
        } | {
            "amount": str(amount),
            "source": META_PRICING,
        }
    except (InvalidOperation, ValueError, TypeError, KeyError, AttributeError):
        return None
