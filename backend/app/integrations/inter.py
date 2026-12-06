"""Banco Inter Empresas balance lookup using OAuth client credentials and mTLS."""

import ssl
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

import httpx
from cryptography import x509
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives.serialization import load_pem_private_key

from .bank_transport import AccountBalance, BankProviderError, bank_amount, request_json

BASE_URL = "https://cdpj.partners.bancointer.com.br/"
BRASILIA = ZoneInfo("America/Sao_Paulo")


def account_suffix(account):
    return account[-4:] if len(account) > 4 else None


def validate_certificate(certificate, private_key, checked_at):
    try:
        leaf = x509.load_pem_x509_certificate(certificate.encode())
        key = load_pem_private_key(private_key.encode(), password=None)
        if leaf.public_key() != key.public_key():
            raise ValueError
    except (TypeError, ValueError, UnsupportedAlgorithm):
        raise BankProviderError("invalid_certificate") from None
    if leaf.not_valid_after_utc <= checked_at:
        raise BankProviderError("certificate_expired")
    if leaf.not_valid_before_utc > checked_at:
        raise BankProviderError("invalid_certificate")
    return leaf.not_valid_after_utc


def inter_client(credentials):
    context = ssl.create_default_context()
    # OpenSSL loads the chain into memory. The worker never leaves PEM files on disk.
    try:
        with TemporaryDirectory(prefix="fq-inter-") as directory:
            certificate = Path(directory) / "client.crt"
            private_key = Path(directory) / "client.key"
            certificate.write_text(credentials["certificate"], encoding="ascii")
            private_key.write_text(credentials["private_key"], encoding="ascii")
            context.load_cert_chain(certificate, private_key, password=lambda: b"")
    except (OSError, ValueError, KeyError):
        raise BankProviderError("invalid_certificate") from None
    return httpx.Client(
        base_url=BASE_URL,
        verify=context,
        timeout=httpx.Timeout(8, connect=3),
        trust_env=False,
        follow_redirects=False,
    )


def fetch_balances(client, credentials, item_id, clock):
    token = request_json(
        client,
        "POST",
        "oauth/v2/token",
        data={
            "grant_type": "client_credentials",
            "scope": "extrato.read",
            "client_id": credentials["client_id"],
            "client_secret": credentials["client_secret"],
        },
    ).get("access_token")
    if (
        not isinstance(token, str)
        or not token
        or not token.isascii()
        or any(char.isspace() for char in token)
    ):
        raise BankProviderError("invalid_response")
    account = credentials["account_number"]
    response = request_json(
        client,
        "GET",
        "banking/v2/saldo",
        headers={
            "Authorization": f"Bearer {token}",
            "x-conta-corrente": account,
        },
    )
    observed_at = clock()
    try:
        amount = bank_amount(response["disponivel"])
        reference = response.get("dataReferencia")
        if reference:
            date_format = "%d/%m/%Y" if "/" in reference else "%Y-%m-%d"
            reference = datetime.strptime(reference, date_format).date()
            if reference > observed_at.astimezone(BRASILIA).date():
                raise ValueError
    except (ArithmeticError, KeyError, ValueError, TypeError):
        raise BankProviderError("invalid_account") from None
    return [
        AccountBalance(
            item_id,
            "checking",
            "BRL",
            amount,
            observed_at,
            account_suffix(account),
            reference or None,
        )
    ]
