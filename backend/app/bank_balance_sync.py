"""Daily Open Finance balance collection and operator enrollment."""

import argparse
import logging
import os
import re
from datetime import timedelta
from getpass import getpass
from urllib.parse import urlsplit
from uuid import UUID

import simplejson
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from .db import Event, Session, Store, now
from .bank_models import (
    BankAccount,
    BankAccountAllocation,
    BankBalanceFeed,
    BankBalanceObservation,
)
from .integrations.client import encrypt_credentials
from .integrations.mapping import stable_id
from .integrations import inter, openi
from .integrations.bank_transport import BankProviderError
from .integrations.storage import upsert

log = logging.getLogger(__name__)
BALANCE_KIND = "reported"
POLL_INTERVAL = timedelta(days=1)
STALE_AFTER = timedelta(hours=26)


def persist_balances(db, feed, balances, collected_at):
    accounts, allocations, observations = [], [], []
    for balance in balances:
        account_id = stable_id(feed.id, "bank_account", balance.account_id)
        accounts.append(
            dict(
                id=account_id,
                tenant_id=feed.tenant_id,
                provider=feed.provider,
                external_reference=balance.account_id,
                label=feed.label,
                currency=balance.currency,
                account_type="deposit",
                attributes={
                    "balance_feed_id": feed.id,
                    "subtype": balance.subtype,
                    "last_four": balance.last_four,
                },
            )
        )
        allocations.append(
            dict(
                id=stable_id(account_id, "store", feed.store_id),
                tenant_id=feed.tenant_id,
                account_id=account_id,
                store_id=feed.store_id,
                fraction=1,
            )
        )
        observations.append(
            dict(
                id=stable_id(account_id, BALANCE_KIND, balance.as_of.isoformat()),
                tenant_id=feed.tenant_id,
                account_id=account_id,
                as_of=balance.as_of,
                kind=BALANCE_KIND,
                position="intraday",
                amount=balance.amount,
                includes_credit_limit=None,
                confirmed=True,
                external_reference=balance.as_of.isoformat(),
                observed_at=collected_at,
                attributes={
                    "basis": "inter_available_balance"
                    if feed.provider == "inter"
                    else "openi_current_balance",
                    "currency": balance.currency,
                    "reference_date": balance.reference_date.isoformat()
                    if balance.reference_date
                    else None,
                },
            )
        )
    upsert(db, BankAccount, accounts)
    upsert(db, BankAccountAllocation, allocations)
    upsert(db, BankBalanceObservation, observations)


def fetch_feed_balances(feed, credentials, client_factory, clock):
    if feed.provider == "inter":
        if not feed.certificate_expires_at or feed.certificate_expires_at <= clock():
            raise BankProviderError("certificate_expired")
        with (client_factory or inter.inter_client)(credentials) as client:
            return inter.fetch_balances(client, credentials, feed.item_id, clock)
    if feed.provider == "openi":
        with (client_factory or openi.openi_client)(credentials["api_key"]) as client:
            return openi.fetch_balances(client, feed.item_id, clock())
    raise BankProviderError("unsupported_provider")


def sync_one(client_factory=None, clock=now):
    with Session.begin() as db:
        feed = db.scalar(
            select(BankBalanceFeed)
            .where(BankBalanceFeed.next_poll_at <= clock())
            .order_by(BankBalanceFeed.next_poll_at, BankBalanceFeed.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if feed is None:
            return False
        # Only this feed row is locked. Other workers and ERP jobs can proceed.
        try:
            credentials = simplejson.loads(
                Fernet(os.environ["CREDENTIAL_KEY"].encode()).decrypt(
                    feed.credentials.encode()
                )
            )
            balances = fetch_feed_balances(feed, credentials, client_factory, clock)
        except BankProviderError as error:
            feed.error = str(error)
        except (InvalidToken, KeyError, AttributeError, TypeError, ValueError):
            feed.error = "credential_error"
        else:
            feed.last_sync_at = clock()
            persist_balances(db, feed, balances, feed.last_sync_at)
            feed.error = None

        delay = POLL_INTERVAL
        if feed.error:
            log.warning("Bank balance sync failed feed=%s code=%s", feed.id, feed.error)
            if feed.error in (
                "network_error",
                "item_not_synced",
                "http_429",
            ) or feed.error.startswith("http_5"):
                delay = timedelta(hours=1)
        feed.next_poll_at = clock() + delay
    return True


def configure_feed(store_slug, item_id, label, key):
    with Session.begin() as db:
        store = db.scalar(select(Store).where(Store.slug == store_slug))
        if store is None:
            raise ValueError("Loja não encontrada.")
        if label is not None:
            db.execute(
                insert(BankBalanceFeed)
                .values(
                    tenant_id=store.tenant_id,
                    store_id=store.id,
                    item_id=item_id,
                    label=label,
                    provider="openi",
                )
                .on_conflict_do_nothing(index_elements=["item_id"])
            )
        feed = db.scalar(
            select(BankBalanceFeed)
            .where(
                BankBalanceFeed.item_id == item_id,
                BankBalanceFeed.store_id == store.id,
                BankBalanceFeed.provider == "openi",
            )
            .with_for_update()
        )
        if feed is None:
            raise ValueError("Vínculo indisponível para esta loja.")
        if label is None:
            feed.credentials = None
            feed.next_poll_at = None
            feed.error = None
            event = "bank_balance.paused"
        else:
            feed.label = label
            feed.credentials = encrypt_credentials({"api_key": key})
            if feed.next_poll_at is None or feed.error:
                feed.next_poll_at = now()
            event = "bank_balance.configured"
        db.add(
            Event(
                tenant_id=store.tenant_id,
                store_id=store.id,
                subject="system:bank-balance-operator",
                kind=event,
                data={"feed_id": feed.id, "provider": "openi"},
            )
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("connect", help="Solicitar um link de consentimento da Openi.")
    for action in ("register", "pause"):
        command = sub.add_parser(action)
        command.add_argument("store_slug")
        command.add_argument("item_id", type=UUID)
        if action == "register":
            command.add_argument("--label", required=True)
    args = parser.parse_args()
    try:
        if args.action == "pause":
            configure_feed(args.store_slug, str(args.item_id), None, None)
            print("Coleta pausada.")
            return
        key = os.getenv("OPENI_API_KEY") or getpass("Chave da API Openi: ")
        if not re.fullmatch(r"of_(?:live|test)_[A-Za-z0-9_-]+", key):
            raise ValueError("Chave da API Openi inválida.")
        if args.action == "connect":
            with openi.openi_client(key) as client:
                data = openi.openi_request(
                    client,
                    "POST",
                    "connect-sessions",
                    json={
                        "redirectUrl": "http://localhost:3000/callback",
                    },
                )
            url = data.get("connectUrl")
            if (
                not isinstance(url, str)
                or urlsplit(url).scheme != "https"
                or urlsplit(url).netloc != "of-connect.openi.com.br"
            ):
                raise BankProviderError("invalid_connect_url")
            print(url)
            return
        label = args.label.strip()
        if not 1 <= len(label) <= 80 or not label.isprintable():
            raise ValueError("Identificação do banco inválida.")
        configure_feed(args.store_slug, str(args.item_id), label, key)
        print("Coleta diária configurada.")
    except (BankProviderError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    except Exception:
        parser.exit(
            1,
            "Falha ao configurar a coleta. Verifique o banco de dados e a chave de credenciais.\n",
        )


if __name__ == "__main__":
    main()
