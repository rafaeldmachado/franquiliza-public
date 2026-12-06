import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Event as ThreadEvent
from uuid import UUID

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import func, select, text
from test_operations import HEAD, client, data  # noqa: F401

from app.auth import identity
from app.bank_balance_sync import configure_feed, sync_one
from app.bank_models import BankBalanceFeed, BankBalanceObservation, BankTransaction
from app.bi.sources import SOURCES
from app.db import Event, Membership, Session, Store, Tenant, now
from app.main import app


ITEM = str(UUID(int=1))
FOREIGN_ITEM = str(UUID(int=2))
ACCOUNT = str(UUID(int=3))
SECOND_ACCOUNT = str(UUID(int=4))
KEY = "of_test_synthetic_key"
PATH = "/api/v1/stores/a/bi/bank-balances"


@pytest.fixture
def feed(monkeypatch):
    monkeypatch.setenv("CREDENTIAL_KEY", Fernet.generate_key().decode())
    configure_feed("a", ITEM, "Banco de teste", KEY)
    return now()


def bank_account(account_id, as_of, amount):
    return {
        "id": account_id,
        "type": "BANK",
        "subtype": "CHECKING_ACCOUNT",
        "currency": "BRL",
        "currentBalance": amount,
        "currentAutomaticallyInvestedBalance": "123.00",
        "overdraftLimit": "500.00",
        "updatedAt": as_of.isoformat(),
        "accountNumber": "000991234",
    }


def provider(accounts, status="synced", failure=None):
    requests = []

    def handle(request):
        requests.append(request.url.path)
        assert request.method == "GET"
        assert request.headers["Authorization"] == f"Bearer {KEY}"
        assert request.url.host == "of.openi.com.br"
        if failure:
            return httpx.Response(failure)
        path = request.url.path
        if path.endswith("/accounts"):
            payload = {"accounts": accounts}
        else:
            payload = {"id": path.rsplit("/", 1)[-1], "status": status}
        return httpx.Response(200, json={"status": "success", "data": payload})

    def factory(key):
        return httpx.Client(
            base_url="https://of.openi.com.br/v1/",
            headers={"Authorization": f"Bearer {key}"},
            transport=httpx.MockTransport(handle),
        )

    return factory, requests


def test_daily_poll_preserves_provider_timestamp_and_zero(feed):
    as_of = feed - timedelta(minutes=30)
    factory, requests = provider(
        [
            bank_account(ACCOUNT, as_of, "0.00"),
            bank_account(SECOND_ACCOUNT, as_of, "-15.37"),
            {"type": "CREDIT_CARD", "currentBalance": "99.00"},
        ]
    )
    assert sync_one(factory, lambda: feed)
    assert not sync_one(factory, lambda: feed + timedelta(hours=23))
    assert requests == [f"/v1/items/{ITEM}", f"/v1/items/{ITEM}/accounts"]
    response = client.get(PATH, headers=HEAD)
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "private, no-store"
    accounts = response.json()["feeds"][0]["accounts"]
    assert {a["amount"] for a in accounts} == {"0.00000000", "-15.37000000"}
    assert all(not a["stale"] and a["last_four"] == "1234" for a in accounts)
    assert {datetime.fromisoformat(a["as_of"]) for a in accounts} == {as_of}
    assert not any(value in response.text for value in (KEY, ITEM, "000991234"))

    # A cached source observation is deduplicated and a missing account is marked stale.
    later = feed + timedelta(days=1)
    factory, _ = provider([bank_account(ACCOUNT, as_of, "0.00")])
    assert sync_one(factory, lambda: later)
    accounts = client.get(PATH, headers=HEAD).json()["feeds"][0]["accounts"]
    assert {a["amount"]: a["stale"] for a in accounts} == {
        "0.00000000": False,
        "-15.37000000": True,
    }

    newer = as_of + timedelta(days=1)
    factory, _ = provider([bank_account(ACCOUNT, newer, "12.34")])
    assert sync_one(factory, lambda: later + timedelta(days=1))
    with Session() as db:
        assert db.scalar(select(func.count()).select_from(BankBalanceObservation)) == 3
        assert db.scalar(select(func.count()).select_from(BankTransaction)) == 0
        assert not db.execute(
            text(SOURCES["bi_bank_accounts"][1]), {"tenant": "a", "store": "a"}
        ).all()
        stored = db.scalar(select(BankBalanceFeed))
        assert KEY not in stored.credentials
        assert Fernet(os.environ["CREDENTIAL_KEY"].encode()).decrypt(
            stored.credentials.encode()
        )


def test_two_worker_slots_cannot_poll_the_same_feed(feed):
    locked = ThreadEvent()
    release = ThreadEvent()
    factory, requests = provider([bank_account(ACCOUNT, feed, "12.34")])

    def held_client(key):
        locked.set()
        assert release.wait(10)
        return factory(key)

    with ThreadPoolExecutor() as pool:
        first = pool.submit(sync_one, held_client, lambda: feed)
        try:
            assert locked.wait(10)
            assert not sync_one(factory, lambda: feed)
        finally:
            release.set()
        assert first.result(timeout=10)
    assert len(requests) == 2


def test_failures_preserve_last_good_balance_until_reauthorized(feed):
    factory, _ = provider([bank_account(ACCOUNT, feed, "19.70")])
    assert sync_one(factory, lambda: feed)
    tomorrow = feed + timedelta(days=1)
    factory, _ = provider([], failure=503)
    assert sync_one(factory, lambda: tomorrow)
    assert not sync_one(factory, lambda: tomorrow + timedelta(minutes=59))
    factory, requests = provider([], status="waiting_user_input")
    assert sync_one(factory, lambda: tomorrow + timedelta(hours=1))
    assert requests == [f"/v1/items/{ITEM}"]
    entry = client.get(PATH, headers=HEAD).json()["feeds"][0]
    assert entry["status"] == "consent_required"
    assert entry["accounts"][0]["amount"] == "19.70000000"
    assert entry["accounts"][0]["stale"]


def test_finance_permission_and_explicit_store_binding(feed):
    with Session.begin() as db:
        db.add(Store(id="a2", tenant_id="a", name="A2", slug="a2"))
        db.flush()
        db.add(
            Membership(
                subject="demo-owner",
                tenant_id="a",
                name="Owner",
                role="owner",
                store_id="a2",
            )
        )
    configure_feed("a2", FOREIGN_ITEM, "Outra loja", KEY)
    with pytest.raises(ValueError):
        configure_feed("a2", ITEM, "Vínculo duplicado", KEY)
    assert (
        client.get(PATH, headers=HEAD).json()["feeds"][0]["label"] == "Banco de teste"
    )
    assert (
        client.get(PATH.replace("/a/", "/a2/"), headers=HEAD).json()["feeds"][0][
            "label"
        ]
        == "Outra loja"
    )
    assert client.get(PATH.replace("/a/", "/b/"), headers=HEAD).status_code == 403
    app.dependency_overrides[identity] = lambda: {"sub": "seller"}
    try:
        assert client.get(PATH, headers=HEAD).status_code == 403
    finally:
        app.dependency_overrides.pop(identity)

    configure_feed("a", ITEM, None, None)
    factory, requests = provider([])
    assert sync_one(factory, now)
    assert requests[0] == f"/v1/items/{FOREIGN_ITEM}"
    assert client.get(PATH, headers=HEAD).json()["feeds"][0]["status"] == "paused"
    with Session() as db:
        assert (
            db.scalar(
                select(BankBalanceFeed.credentials).where(
                    BankBalanceFeed.item_id == ITEM
                )
            )
            is None
        )
        assert db.scalar(select(Event.id).where(Event.kind == "bank_balance.paused"))


def test_entitlement_and_invalid_payload_fail_closed(feed):
    factory, _ = provider([bank_account(ACCOUNT, feed, "NaN")])
    assert sync_one(factory, lambda: feed)
    assert client.get(PATH, headers=HEAD).json()["feeds"][0]["accounts"] == []
    with Session.begin() as db:
        assert db.scalar(select(BankBalanceFeed.error)) == "invalid_account"
        db.get(Tenant, "a").modules = []
    assert client.get(PATH, headers=HEAD).status_code == 403
