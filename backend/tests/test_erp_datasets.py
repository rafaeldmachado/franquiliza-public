"""A second brand store reuses the full ERP directory through normal entry points."""

from catalog_fixture import PROFILE
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select, text
from test_bi import request as report_request
from test_erp import erp_environment, ingest, order  # noqa: F401
from test_onboarding import BranchClient, approve, grant  # noqa: F401
from test_operations import HEAD, client, data  # noqa: F401

from app.admin_erp_datasets import publish
from app.bi.engine import AnalyticsBusy, dashboard
from app.bi.snapshot import connect_readonly, snapshot
from app.db import Connection, Job, Membership, Session, Store, StorefrontBrand, now
from app.erp_models import SyncStream, WebhookInbox, WebhookSubscription
from app.integrations import onboarding, varejonline
from app.integrations.client import encrypt_credentials
from app.integrations.datasets import shared_resources
from app.integrations.mapping import stable_id
from app.integrations.reporting import SALES_VIEW
from app.integrations.storage import persist_page
from app.integrations.webhooks import process_delivery
from app.worker import schedule, sync_job

BRANCH = "/api/v1/stores/b"
DIRECTORY = [
    {
        "id": 7,
        "nome": "Cliente compartilhado",
        "classes": ["CLIENTE"],
        "autorizaReceberWhatsapp": True,
    },
    {"id": 8, "nome": "Fornecedor compartilhado", "classes": ["FORNECEDOR"]},
    {"id": 11, "nome": "Funcionário compartilhado", "classes": ["FUNCIONARIO"]},
]


def configure_publisher():
    with Session.begin() as db:
        db.add(
            StorefrontBrand(
                id="milon",
                name="Milon",
                catalog_behavior=PROFILE["behavior"],
                catalog_normalization=PROFILE["normalization"],
                asset_prefix="milon/catalogo",
                theme={},
                version=1,
            )
        )
        db.flush()
        db.get(Store, "a").storefront_brand_id = "milon"
        db.get(Store, "b").storefront_brand_id = "milon"
        db.add(
            Membership(
                subject="demo-owner",
                tenant_id="b",
                store_id="b",
                name="Owner",
                role="owner",
            )
        )
        source = db.get(Connection, "conn-a")
        source.config = {"resources": ["parties"]}
        checkpoint = now() - timedelta(minutes=12)
        db.add(
            SyncStream(
                id="publisher-checkpoint",
                tenant_id="a",
                store_id="a",
                connection_id=source.id,
                resource="parties",
                status="completed",
                watermark=checkpoint,
                last_success_at=checkpoint,
                next_poll_at=now() + timedelta(minutes=10),
                rows=len(DIRECTORY),
            )
        )
    assert ingest("parties", DIRECTORY) == (len(DIRECTORY), 0)
    with Session.begin() as db:
        publish(db, "conn-a", "parties", brand="milon")
    return checkpoint


def test_new_milon_branch_uses_one_directory_and_checkpoint(
    monkeypatch, tmp_path, request
):
    request.getfixturevalue("grant")
    checkpoint = configure_publisher()
    monkeypatch.setenv("ANALYTICS_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(onboarding, "VarejonlineClient", BranchClient)
    response = client.post(BRANCH + "/integrations/varejonline/authorize", headers=HEAD)
    enrolled = response.json()
    recipient = enrolled["connection_id"]
    state = parse_qs(urlsplit(enrolled["url"]).query)["state"][0]
    approve(state)
    path = BRANCH + f"/connections/{recipient}"
    assert (
        client.post(path + "/branch", json={"branch_id": "7"}, headers=HEAD).status_code
        == 200
    )
    schedule()

    with Session.begin() as db:
        assert db.get(SyncStream, "publisher-checkpoint").watermark == checkpoint
        jobs = {(job.connection_id, job.resource) for job in db.scalars(select(Job))}
        assert (recipient, "parties") not in jobs and (
            recipient,
            "sales_orders",
        ) in jobs
        assert (
            db.scalar(
                select(SyncStream).where(
                    SyncStream.connection_id == recipient,
                    SyncStream.resource == "parties",
                )
            )
            is None
        )
        connection = db.get(Connection, recipient)
        persist_page(
            db,
            connection,
            varejonline.resource_for("sales_orders"),
            [order(entidade={"id": 7})],
        )
        persist_page(
            db,
            connection,
            varejonline.resource_for("sellers"),
            [{"id": 9, "nome": "Vendedor da filial", "ativo": True}],
        )
        db.execute(text(SALES_VIEW))
        # A share can be published after a recipient already had work in flight.
        db.add(
            Job(
                id="old-job",
                connection_id=recipient,
                resource="parties",
                status="running",
            )
        )
        db.add(
            WebhookSubscription(
                id="old-subscription",
                tenant_id="b",
                store_id="b",
                connection_id=recipient,
                event="TERCEIROS",
                secret_hash="synthetic",
                encrypted_secret="synthetic",
                callback_base="",
            )
        )
        db.flush()
        db.add(
            WebhookInbox(
                id="old-webhook",
                tenant_id="b",
                store_id="b",
                connection_id=recipient,
                subscription_id="old-subscription",
                object_path="terceiros/7",
                event_type="UPDATE",
                payload={"object": varejonline.BASE_URL + "terceiros/7"},
            )
        )

    def fail_fetch(_):
        pytest.fail("A shared recipient contacted ERP for the party directory")

    sync_job("old-job", fail_fetch)
    process_delivery("old-webhook", fail_fetch)
    with Session() as db:
        assert db.get(Job, "old-job").status == "completed"
        assert db.get(WebhookInbox, "old-webhook").status == "completed"

    response = client.get(
        BRANCH + "/erp/parties", params={"connection_id": recipient}, headers=HEAD
    )
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert {row["name"] for row in items} == {row["nome"] for row in DIRECTORY} | {
        "Vendedor da filial"
    }
    assert {
        (row["tenant_id"], row["store_id"], row["connection_id"]) for row in items
    } == {("b", "b", recipient)}
    party_id = stable_id("conn-a", "parties", "7")
    response = client.get(BRANCH + f"/erp/sources/{party_id}", headers=HEAD)
    assert response.json()["payload"]["nome"] == "Cliente compartilhado"
    response = client.post(path + "/sync", json={"resource": "parties"}, headers=HEAD)
    assert response.status_code == 409
    health = client.get(path + "/streams/summary", headers=HEAD).json()["items"]
    assert next(row for row in health if row["resource"] == "parties")["shared"]
    report = client.get(
        BRANCH + "/erp/reports/sales?since=2026-11-01&until=2026-11-30", headers=HEAD
    )
    assert report.json()["items"][0]["customer_name"] == "Cliente compartilhado"
    contact = client.post(
        BRANCH + "/bi/customers/contacts",
        json={
            "connection_id": recipient,
            "party_id": party_id,
            "seller_id": "9",
            "at": "2026-11-17T12:00:00-03:00",
            "channel": "whatsapp",
            "outcome": "no_response",
            "next_action": "Tentar novamente",
        },
        headers={**HEAD, "Idempotency-Key": "shared-party-contact"},
    )
    assert contact.status_code == 200, contact.text
    with connect_readonly(snapshot("b", "b", force=True)) as con:
        assert con.execute("SELECT name FROM bi_parties").fetchall() == [
            ("Cliente compartilhado",)
        ]
    report_args = report_request(
        "customers", tenant_id="b", store_id="b", connection_id=recipient
    )
    dashboard(report_args)

    with Session.begin() as db:
        db.get(Store, "b").storefront_brand_id = None
    local_parties = client.get(BRANCH + "/erp/parties", headers=HEAD).json()["items"]
    assert [row["name"] for row in local_parties] == ["Vendedor da filial"]
    assert (
        client.get(BRANCH + f"/erp/sources/{party_id}", headers=HEAD).status_code == 404
    )
    with pytest.raises(AnalyticsBusy):
        dashboard(report_args)


def test_own_directory_snapshot_loads_only_referenced_parties(monkeypatch, tmp_path):
    monkeypatch.setenv("ANALYTICS_DATA_DIR", str(tmp_path))
    assert ingest("parties", DIRECTORY) == (len(DIRECTORY), 0)
    ingest("sales_orders", [order(cliente={"id": 7})])
    with connect_readonly(snapshot("a", "a", force=True)) as con:
        assert con.execute("SELECT name FROM bi_parties").fetchall() == [
            ("Cliente compartilhado",)
        ]


def test_selected_store_sharing_requires_matching_verified_source():
    configure_publisher()
    with Session.begin() as db:
        for connection_id, company in (
            ("selected", "company-a"),
            ("other-erp-account", "company-b"),
        ):
            db.add(
                Connection(
                    id=connection_id,
                    tenant_id="b",
                    store_id="b",
                    branch_id="4",
                    status="connected",
                    credentials=encrypt_credentials({"cnpj_empresa": company}),
                )
            )
        db.get(Store, "b").storefront_brand_id = None
    with Session.begin() as db:
        assert not shared_resources(db, "selected")
        policy = publish(db, "conn-a", "parties", target_id="selected")
        assert publish(db, "conn-a", "parties", target_id="selected") == policy
        assert shared_resources(db, "selected") == {"parties"}
        with pytest.raises(ValueError, match="same verified ERP source"):
            publish(db, "conn-a", "parties", target_id="other-erp-account")
        assert not shared_resources(db, "other-erp-account")


def test_brand_product_publisher_reuses_canonical_skus_and_recipient_stock(monkeypatch):
    from app import storefront_index
    from app.erp_models import Product, SourceRecord
    from test_erp import balance, product

    monkeypatch.setattr(storefront_index, "REFRESH_DELAY", timedelta())
    configure_publisher()
    with Session.begin() as db:
        source = db.get(Connection, "conn-a")
        source.config = {"resources": ["parties", "products"]}
        db.add(Connection(
            id="conn-b", tenant_id="b", store_id="b", branch_id="2", status="connected",
            config={"resources": ["products", "inventory_current"]}, credentials=source.credentials,
        ))
        db.flush()
        recipient = db.get(Connection, "conn-b")
        persist_page(db, recipient, varejonline.resource_for("inventory_current"), [
            balance(produto={"id": 10}, entidade={"id": 2}, saldoAtual=3),
            balance(produto={"id": 20}, entidade={"id": 2}, saldoAtual="0.5"),
            balance(produto={"id": 30}, entidade={"id": 2}, saldoAtual=40),
        ])
        db.add(SyncStream(
            connection_id="conn-b", tenant_id="b", store_id="b", resource="inventory_current",
            last_success_at=now(),
        ))
    assert ingest("products", [
        product(id=id_, descricao="Conjunto Jeans", permiteVenda=True, codigoReferenciaBase=str(id_),
                categorias=[{"nivel": "MARCA", "nome": "Milon"}, {"nivel": "GRUPO", "nome": "SHORT-SAIA"}])
        for id_ in (10, 20)
    ]) == (2, 0)
    with Session.begin() as db:
        publish(db, "conn-a", "products", brand="milon")
        assert shared_resources(db, "conn-b") == {"parties", "products"}
    while storefront_index.refresh_one_catalog():
        pass

    response = client.get("/api/v1/public/stores/b?page=1")
    assert response.status_code == 200, response.text
    items = response.json()["products"]
    assert [(row["name"], row["category"], row["stock"]) for row in items] == [
        ("Conjunto Denim", "Short-saia", 3)
    ]
    assert client.get("/api/v1/public/stores/a", params={"detail": items[0]["id"]}).status_code == 503
    canonical = client.get(BRANCH + "/erp/products", headers=HEAD).json()["items"]
    assert {row["connection_id"] for row in canonical} == {"conn-b"}
    assert len(canonical) == 2

    assets = BRANCH + "/storefront/assets"
    response = client.get(assets, params={"q": "10"}, headers=HEAD)
    assert response.status_code == 200, response.text
    (available,) = response.json()["products"]
    assert available["id"] == items[0]["id"]
    assert available["reference"] == "10" and available["available"]

    response = client.get(assets, params={"q": "conjunto jeans", "limit": 1}, headers=HEAD)
    assert response.status_code == 200, response.text
    first = response.json()
    response = client.get(
        assets,
        params={"q": "conjunto jeans", "limit": 1, "after": first["next_after"]},
        headers=HEAD,
    )
    assert response.status_code == 200, response.text
    second = response.json()
    assert second["next_after"] is None
    assert {
        row["reference"]: row["available"]
        for row in first["products"] + second["products"]
    } == {"10": True, "20": False}

    with Session.begin() as db:
        assert db.scalars(select(Product).where(Product.connection_id == "conn-b")).all() == []
        assert db.scalars(select(SourceRecord).where(
            SourceRecord.connection_id == "conn-b", SourceRecord.resource == "products"
        )).all() == []
        db.get(Connection, "conn-b").upstream_namespace = "different-verified-namespace"
    assert client.get("/api/v1/public/stores/b?page=1").json()["products"] == []
