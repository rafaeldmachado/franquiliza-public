"""Read account balances from the Openi Open Finance API."""

import re
from datetime import datetime, timedelta, timezone
from uuid import UUID

import httpx
from .bank_transport import AccountBalance, BankProviderError, bank_amount, request_json


BASE_URL = "https://of.openi.com.br/v1/"
ACCOUNT_TYPES = {"CHECKING_ACCOUNT": "checking", "SAVINGS_ACCOUNT": "savings"}


def openi_request(client, method, path, **kwargs):
    result = request_json(client, method, path, **kwargs)
    if result.get("status") != "success" or not isinstance(result.get("data"), dict):
        raise BankProviderError("invalid_response")
    return result["data"]


def openi_client(api_key):
    return httpx.Client(
        base_url=BASE_URL,
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=httpx.Timeout(8, connect=3),
        trust_env=False,
        follow_redirects=False,
    )


def fetch_balances(client, item_id, now):
    path = f"items/{item_id}"
    item = openi_request(client, "GET", path)
    if item.get("id") != item_id:
        raise BankProviderError("invalid_response")
    if item.get("status") in ("auth_error", "waiting_user_input"):
        raise BankProviderError("consent_required")
    if item.get("status") != "synced":
        raise BankProviderError("item_not_synced")
    accounts = openi_request(client, "GET", path + "/accounts").get("accounts")
    if not isinstance(accounts, list):
        raise BankProviderError("invalid_response")

    balances = {}
    for account in accounts:
        if not isinstance(account, dict):
            raise BankProviderError("invalid_response")
        subtype = account.get("subtype")
        if (
            account.get("type") != "BANK"
            or not isinstance(subtype, str)
            or subtype not in ACCOUNT_TYPES
        ):
            continue
        if account.get("currentBalance") is None:
            continue
        try:
            account_id = str(UUID(account["id"]))
            currency = account["currency"]
            amount = bank_amount(account["currentBalance"])
            updated = datetime.fromisoformat(account["updatedAt"])
            if (
                updated.utcoffset() is None
                or updated > now + timedelta(minutes=5)
                or not re.fullmatch(r"[A-Z]{3}", currency)
                or account_id in balances
            ):
                raise ValueError
        except (ArithmeticError, AttributeError, KeyError, TypeError, ValueError):
            raise BankProviderError("invalid_account") from None
        number = account.get("accountNumber")
        suffix = re.search(r"[0-9]{4}$", number) if isinstance(number, str) else None
        balances[account_id] = AccountBalance(
            account_id,
            ACCOUNT_TYPES[subtype],
            currency,
            amount,
            updated.astimezone(timezone.utc),
            suffix.group() if suffix else None,
        )
    if not balances:
        raise BankProviderError("no_balances")
    return balances.values()
