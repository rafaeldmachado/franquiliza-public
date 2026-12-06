import os
from datetime import timedelta
from urllib.parse import parse_qs

import httpx
import pytest
from cryptography import x509
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from sqlalchemy import select
from test_operations import HEAD, client, data  # noqa: F401

from app.auth import identity
from app.bank_balance_sync import sync_one
from app.bank_models import BankBalanceFeed
from app.db import Event, Session, now
from app.integrations.inter import BASE_URL, inter_client
from app.main import app

ROOT = "/api/v1/stores/a/bank-integrations"
BALANCES = "/api/v1/stores/a/bi/bank-balances"


def make_certificate(expires=None):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Local fixture")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now() - timedelta(days=3))
        .not_valid_after(expires or now() + timedelta(days=100))
        .sign(key, hashes.SHA256())
    )
    return {
        "certificate": cert.public_bytes(serialization.Encoding.PEM).decode(),
        "private_key": key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode(),
    }


@pytest.fixture
def credentials(monkeypatch):
    monkeypatch.setenv("CREDENTIAL_KEY", Fernet.generate_key().decode())
    return dict(
        account_number="00012345-6",
        client_id="synthetic-inter-id",
        client_secret="synthetic-inter-secret",
        **make_certificate(),
    )


def save(credentials, operation="bank-inter-test-create", path=ROOT):
    return client.post(
        path + "/inter",
        headers={**HEAD, "Idempotency-Key": operation},
        json=credentials,
    )


def test_balance_contract_uses_only_inter_available_amount(credentials):
    result = save(credentials)
    assert result.status_code == 200, result.text
    feed_id = result.json()["id"]
    assert save(credentials).json() == {"id": feed_id}
    assert save(credentials, "bank-inter-new-request").status_code == 409
    result = client.get(ROOT, headers=HEAD)
    assert result.headers["Cache-Control"] == "private, no-store"
    assert result.json()["items"][0]["status"] == "pending"
    assert result.json()["items"][0]["account_suffix"] == "3456"
    assert all(
        value not in result.text
        for value in ("123456", "synthetic-inter-secret", "PRIVATE KEY")
    )

    # Validate the actual OpenSSL client can load the generated certificate pair.
    with inter_client(credentials) as transport:
        assert str(transport.base_url) == BASE_URL

    started = now()
    requests = []

    def handle(request):
        requests.append(request.url.path)
        if request.method == "POST":
            assert parse_qs(request.content.decode()) == {
                "scope": ["extrato.read"],
                "grant_type": ["client_credentials"],
                "client_id": [credentials["client_id"]],
                "client_secret": [credentials["client_secret"]],
            }
            return httpx.Response(200, json={"access_token": "synthetic-token"})
        assert request.method == "GET"
        assert request.headers["x-conta-corrente"] == "123456"
        assert request.headers["Authorization"] == "Bearer synthetic-token"
        return httpx.Response(
            200,
            json={
                "disponivel": -50.75,
                "limite": 200,
                "bloqueadoCheque": 75,
                "dataReferencia": (started - timedelta(days=2)).strftime("%d/%m/%Y"),
            },
        )

    def factory(saved):
        assert saved["private_key"] == credentials["private_key"].strip()
        return httpx.Client(base_url=BASE_URL, transport=httpx.MockTransport(handle))

    assert sync_one(factory, lambda: started)
    assert not sync_one(factory, lambda: started + timedelta(hours=23))
    assert requests == ["/oauth/v2/token", "/banking/v2/saldo"]
    bank = client.get(BALANCES, headers=HEAD).json()["feeds"][0]
    assert bank["status"] == "synced" and bank["label"] == "Banco Inter"
    assert bank["accounts"][0]["amount"] == "-50.75000000"
    assert (
        bank["accounts"][0]["reference_date"]
        == (started - timedelta(days=2)).date().isoformat()
    )
    with Session() as db:
        encrypted = db.get(BankBalanceFeed, feed_id).credentials
        assert (
            "BEGIN" not in encrypted and credentials["client_secret"] not in encrypted
        )
        assert Fernet(os.environ["CREDENTIAL_KEY"].encode()).decrypt(encrypted.encode())


def test_invalid_foreign_and_expired_credentials_fail_closed(credentials):
    secret = "must-never-echo"
    failed = save({**credentials, "certificate": {"secret": secret}})
    assert failed.status_code == 422 and secret not in failed.text
    assert (
        save(
            {**credentials, "private_key": make_certificate()["private_key"]}
        ).status_code
        == 422
    )
    assert (
        "venceu"
        in save({**credentials, **make_certificate(now() - timedelta(days=1))}).json()[
            "detail"
        ]
    )
    assert client.get(ROOT.replace("/a/", "/b/"), headers=HEAD).status_code == 403
    app.dependency_overrides[identity] = lambda: {"sub": "seller"}
    try:
        assert save(credentials).status_code == 403
    finally:
        app.dependency_overrides.pop(identity)


def test_certificate_rotation_and_disconnect_keep_feed_identity(credentials):
    feed_id = save(credentials).json()["id"]
    change = {
        **credentials,
        **make_certificate(now() + timedelta(days=200)),
        "feed_id": feed_id,
    }
    wrong = save({**change, "account_number": "654321"}, "bank-rotation-wrong")
    assert wrong.status_code == 422
    assert save(change, "bank-rotation-valid").json() == {"id": feed_id}
    assert client.get(ROOT, headers=HEAD).json()["items"][0]["status"] == "pending"
    with Session.begin() as db:
        db.get(BankBalanceFeed, feed_id).certificate_expires_at = now() - timedelta(
            hours=1
        )
    assert sync_one(lambda _: pytest.fail("Expired certificate used for a request"))
    assert (
        client.get(ROOT, headers=HEAD).json()["items"][0]["status"]
        == "certificate_expired"
    )

    pause = client.post(
        ROOT + f"/inter/{feed_id}/pause",
        headers={**HEAD, "Idempotency-Key": "bank-inter-pause"},
    )
    assert pause.status_code == 200, pause.text
    assert client.get(ROOT, headers=HEAD).json()["items"][0]["status"] == "paused"
    with Session() as db:
        assert db.get(BankBalanceFeed, feed_id).credentials is None
        assert (
            db.scalar(
                select(Event.tenant_id).where(Event.kind == "bank_balance.paused")
            )
            == "a"
        )
