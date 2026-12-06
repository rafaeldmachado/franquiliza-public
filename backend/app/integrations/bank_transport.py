"""Shared wire limits and balance readings for bank adapters."""

import time
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

import httpx
import simplejson


class BankProviderError(Exception):
    """Only fixed error codes cross the adapter boundary."""


@dataclass(frozen=True)
class AccountBalance:
    account_id: str
    subtype: str
    currency: str
    amount: Decimal
    as_of: datetime
    last_four: str | None
    reference_date: date | None = None


def bank_amount(value):
    amount = Decimal(str(value))
    if (
        not amount.is_finite()
        or amount.copy_abs() >= Decimal("1e20")
        or amount != amount.quantize(Decimal(".00000001"))
    ):
        raise ValueError("invalid_balance")
    return amount


def request_json(client, method, path, **kwargs):
    deadline = time.monotonic() + 12
    try:
        with client.stream(method, path, **kwargs) as response:
            if not response.is_success:
                raise BankProviderError(f"http_{response.status_code}")
            body = bytearray()
            for chunk in response.iter_bytes():
                if len(body) + len(chunk) > 1024 * 1024 or time.monotonic() > deadline:
                    raise BankProviderError("response_limit")
                body.extend(chunk)
        result = simplejson.loads(bytes(body), use_decimal=True)
    except httpx.HTTPError:
        raise BankProviderError("network_error") from None
    except (ValueError, RecursionError):
        raise BankProviderError("invalid_response") from None
    if not isinstance(result, dict):
        raise BankProviderError("invalid_response")
    return result
