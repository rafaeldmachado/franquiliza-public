"""ERP failure/recovery contracts using real PostgreSQL and HTTP fixtures."""

import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import func, select
from test_operations import data, client, HEAD  # noqa: F401
from app.db import Connection, Job, Record, Session, now
from app.erp_models import (
    Document,
    DocumentLine,
    InventoryBalance,
    Obligation,
    Product,
    Settlement,
    SourceRecord,
    SourceRevision,
    SyncStream,
)
from app.integrations import varejonline as vo
from app.integrations.client import (
    ERPError,
    ReconnectRequired,
    RetryLater,
    StreamUnavailable,
    VarejonlineClient,
    encrypt_credentials,
    validate_token,
)
from app.integrations.storage import persist_page
from app.worker import schedule, tick


@pytest.fixture(autouse=True)
def erp_environment(request, monkeypatch):
    request.getfixturevalue("data")
    monkeypatch.setenv("CREDENTIAL_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("VAREJONLINE_CLIENT_ID", "test-client")
    monkeypatch.setenv("VAREJONLINE_CLIENT_SECRET", "test-secret")
    monkeypatch.setenv("VAREJONLINE_REDIRECT_URI", "http://localhost/callback")
    monkeypatch.setenv("ERP_PAGES_PER_JOB", "10")
    monkeypatch.delenv("ERP_PAGE_SIZE", raising=False)
    with Session.begin() as db:
        db.add(
            Connection(
                id="conn-a",
                tenant_id="a",
                store_id="a",
                branch_id="1",
                status="connected",
                config={"resources": ["products"]},
                credentials=encrypt_credentials(
                    {
                        "access_token": "sensitive-access",
                        "refresh_token": "sensitive-refresh",
                        "cnpj_empresa": "company-a",
                        "expires_at": (now() + timedelta(hours=1)).isoformat(),
                    }
                ),
            )
        )


def ingest(resource, payload, force=False):
    with Session.begin() as db:
        return persist_page(
            db,
            db.get(Connection, "conn-a"),
            vo.resource_for(resource),
            payload,
            force=force,
        )


def product(id=1, **extra):
    return {
        "id": id,
        "descricao": "Produto",
        "ativo": True,
        "preco": Decimal("19.99000001"),
        **extra,
    }


def order(id=1, **extra):
    return {
        "id": id,
        "data": "17-11-2026",
        "entidade": {"id": 1},
        "valorTotal": Decimal("100.01"),
        "valorLiquido": Decimal("60.01"),
        "cliente": {"id": 7},
        "representante": {"id": 9},
        "itens": [{"produto": {"id": 1}, "quantidade": 2, "valorTotal": "100.01"}],
        **extra,
    }


def balance(**extra):
    return {
        "produto": {"id": 1},
        "entidade": {"id": 1},
        "saldoAtual": 10,
        "quantidadeReservada": 3,
        "quantidadeEstoqueTransito": 9,
        **extra,
    }


class FixtureClient:
    pages = []
    requests = []

    def __init__(self, connection_id):
        self.connection_id = connection_id

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def fetch(self, resource, params):
        self.requests.append((resource.name, dict(params)))
        result = self.pages.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def fake_client(pages):
    return type("Client", (FixtureClient,), {"pages": list(pages), "requests": []})


def count(db, model):
    return db.scalar(select(func.count()).select_from(model))


def test_money_idempotency_revision_replay_and_late_evidence():
    assert ingest("products", [product(dataAlteracao="17/11/2026 12:00:00")]) == (1, 0)
    ingest("products", [product(dataAlteracao="17/11/2026 12:00:00")])
    with Session() as db:
        assert count(db, Product) == 1 and count(db, SourceRevision) == 1
        assert db.scalar(select(SourceRecord)).payload["preco"] == Decimal(
            "19.99000001"
        )
    ingest("products", [product(descricao="Old", dataAlteracao="16/11/2026 12:00:00")])
    with Session() as db:
        assert (
            db.scalar(select(Product)).name == "Produto"
            and count(db, SourceRevision) == 2
        )
    from app.integrations.replay import replay

    assert replay("conn-a") == (1, 0)


def test_branch_scope_and_missing_branch():
    ingest("sales_orders", [order(), order(2, entidade={"id": 2})])
    with Session() as db:
        assert count(db, Document) == count(db, SourceRecord) == 1
    with pytest.raises(ValueError, match="missing_branch"):
        ingest("payables", [{"id": 1, "valor": 100}])


def test_orders_invoices_tenders_and_cancellation():
    ingest("sales_orders", [order()])
    ingest(
        "goods_invoices",
        [
            {
                "id": 1,
                "entidade": {"id": 1},
                "data": "17/11/2026",
                "tipo": "SAIDA",
                "status": "EMITIDO",
                "valorTotal": "100.01",
                "modeloDocumentoFiscal": "NOTA_65",
                "itens": [
                    {
                        "produto": {"id": 1},
                        "quantidade": 2,
                        "valorTotal": "100.01",
                        "ibsCbs": {
                            "cst": "TRIBUTACAO_INTEGRAL",
                            "cbs": {"valorCbs": "0.90"},
                        },
                    }
                ],
            }
        ],
    )
    with Session() as db:
        sales = db.scalars(select(Record).where(Record.kind == "sale")).all()
        assert len(sales) == 1 and sales[0].data["net"] == Decimal("100.01")
        assert count(db, Document) == 2
        line = db.scalar(
            select(DocumentLine)
            .join(Document, DocumentLine.document_id == Document.id)
            .where(Document.kind == "goods_invoice")
        )
        assert line.attributes["taxes"]["ibsCbs"]["cst"] == "TRIBUTACAO_INTEGRAL"
        assert db.scalar(
            select(SyncStream).where(SyncStream.resource == "invoice_xml:1")
        )
    ingest("sales_orders", [order(cancelado=True)])
    with Session() as db:
        assert db.scalar(select(Record).where(Record.kind == "sale")).data["net"] == 0


def test_inventory_semantics_ordering_and_editorial_fields():
    ingest("inventory_current", [balance()])
    ingest("products", [product(estoqueMinimo=1000, estoqueMaximo=2000)])
    with Session.begin() as db:
        record = db.scalar(select(Record).where(Record.kind == "product"))
        assert record.data["stock"] == 7
        record.data = {
            **record.data,
            "published": True,
            "description": "Editorial",
            "image": "approved.png",
        }
    ingest("products", [product(descricao="Novo nome", estoque=99999)])
    ingest("inventory_current", [balance(saldoAtual=-1, quantidadeReservada=2)])
    with Session() as db:
        record = db.scalar(select(Record).where(Record.kind == "product"))
        assert record.data["stock"] == -3 and record.data["published"]
        assert (
            record.data["description"] == "Editorial"
            and record.data["image"] == "approved.png"
        )
        assert record.data["name"] == "Novo nome"
        canonical = db.scalar(select(InventoryBalance))
        assert canonical.available == -3 and canonical.in_transit == 9


def test_return_and_inventory_history_composite_identity():
    p = {"id": 1, "entidade": {"id": 1}, "data": "17-11-2026", "itensDevolvidos": []}
    ingest(
        "sales_returns",
        [{**p, "tipoDevolucao": "ONLINE"}, {**p, "tipoDevolucao": "OFFLINE"}],
    )

    def history(day, quantity):
        return {
            "entidade": {"id": 1},
            "produto": {"id": 1},
            "quantidade": quantity,
            "data": day,
        }

    ingest("inventory_history", [history("16/11/2026", 5), history("17/11/2026", 6)])
    ingest("inventory_history", [history("17-11-2026", 7)])
    with Session() as db:
        assert count(db, Document) == 2 and count(db, InventoryBalance) == 2


def test_settlement_and_reversal_never_invent_payment_events():
    p = {
        "id": 3,
        "entidade": {"id": 1},
        "terceiro": {"id": 2},
        "valor": "100.00",
        "baixada": True,
        "valorBaixado": "105.00",
        "dataBaixa": "17/11/2026",
        "composicaoValorBaixado": {
            "dinheiro": "50",
            "renegociacao": "55",
            "saldoDevedor": "0",
        },
    }
    ingest("receivables", [p])
    with Session() as db:
        title = db.scalar(select(Obligation))
        assert (
            title.principal == 100
            and title.settled_amount == 105
            and title.outstanding == 0
        )
        assert (
            title.status == "settled"
            and db.scalar(select(Settlement)).payment_id is None
        )
    ingest(
        "receivables",
        [
            {
                **p,
                "baixada": False,
                "valorBaixado": 0,
                "composicaoValorBaixado": {},
                "dataBaixa": None,
            }
        ],
    )
    with Session() as db:
        assert (
            count(db, Settlement) == 0
            and db.scalar(select(Obligation)).status == "open"
        )
        assert db.scalar(select(Obligation)).outstanding is None


def test_quarantine_retains_source_and_hides_outdated_projection():
    ingest("sales_orders", [order()])
    assert ingest("sales_orders", [order(valorTotal="bad"), order(2)]) == (2, 1)
    response = client.get("/api/v1/stores/a/erp/documents", headers=HEAD)
    assert response.status_code == 200 and len(response.json()["items"]) == 1
    with Session() as db:
        raw = db.scalar(select(SourceRecord).where(SourceRecord.external_id == "1"))
        assert (
            raw.mapping_error == "invalid_canonical_payload"
            and raw.payload["valorTotal"] == "bad"
        )
    ingest("sales_orders", [order(valorTotal="101.02")])
    assert (
        len(client.get("/api/v1/stores/a/erp/documents", headers=HEAD).json()["items"])
        == 2
    )


@pytest.mark.parametrize(
    "configured,page_size", [(None, 300), ("100", 100), ("999", 300), ("0", 1)]
)
def test_short_pages_continue_until_empty_and_resume(
    monkeypatch, configured, page_size
):
    monkeypatch.setenv("ERP_PAGES_PER_JOB", "1")
    if configured is not None:
        monkeypatch.setenv("ERP_PAGE_SIZE", configured)
    fake = fake_client([[product(1)], [product(2)], []])
    tick(fake)
    with Session() as db:
        state = db.scalar(select(SyncStream))
        began = state.cycle_started_at
        assert state.offset == page_size and state.cursor == {"offset": page_size}
        assert state.watermark is None and state.status == "partial"
    tick(fake)
    tick(fake)
    assert [p["inicio"] for _, p in fake.requests] == [0, page_size, 2 * page_size]
    assert all(p["quantidade"] == page_size for _, p in fake.requests)
    with Session() as db:
        state = db.scalar(select(SyncStream))
        assert (
            state.watermark == began - timedelta(minutes=5)
            and state.status == "completed"
        )
        assert count(db, Product) == 2


def test_larger_pages_resume_existing_backfill_without_reset_or_skipped_offset(
    monkeypatch,
):
    monkeypatch.setenv("ERP_PAGES_PER_JOB", "1")
    schedule()
    with Session.begin() as db:
        stream = db.scalar(select(SyncStream))
        stream.cycle_started_at = now()
        stream.offset = 1000
        stream.cursor = {"offset": 1000}
        stream.rows = 1000
        stream.status = "partial"
    fake = fake_client([[product(1001)], []])
    tick(fake)
    with Session() as db:
        stream = db.scalar(select(SyncStream))
        assert stream.offset == 1300 and stream.rows == 1001
        assert stream.watermark is None
    tick(fake)
    assert [p["inicio"] for _, p in fake.requests] == [1000, 1300]
    assert all(p["quantidade"] == 300 for _, p in fake.requests)
    with Session() as db:
        stream = db.scalar(select(SyncStream))
        assert stream.status == "completed" and stream.rows == 1001


@pytest.mark.parametrize(
    "resource,first_record,saved_offset",
    [
        ("cash_accounts", {"codigo": "6-1", "tipo": "CAIXA", "idEntidade": 1}, 100),
        ("paid_advances", None, 0),
        ("received_advances", {"id": 1, "idEntidade": 1}, 300),
    ],
)
def test_finance_empty_json_page_completes_import(
    monkeypatch, resource, first_record, saved_offset
):
    monkeypatch.setenv("ERP_PAGES_PER_JOB", "1")
    monkeypatch.setenv("ERP_PAGE_SIZE", str(saved_offset or 300))
    with Session.begin() as db:
        db.get(Connection, "conn-a").config = {
            "resources": [resource],
            "webhooks_enabled": False,
        }
    offsets = []

    def respond(request):
        offset = int(request.url.params["inicio"])
        offsets.append(offset)
        if offset == 0 and first_record is not None:
            return httpx.Response(200, json=[first_record])
        return httpx.Response(200, headers={"Content-Type": "application/json"})

    def client_factory(connection_id):
        return VarejonlineClient(
            connection_id, transport=httpx.MockTransport(respond), limiter=lambda: None
        )

    assert tick(client_factory)
    if first_record is not None:
        with Session() as db:
            stream = db.scalar(select(SyncStream))
            assert stream.status == "partial" and stream.cursor == {
                "offset": saved_offset
            }
        monkeypatch.setenv("ERP_PAGE_SIZE", "300")
        assert tick(client_factory)

    assert offsets == ([0, saved_offset] if first_record is not None else [0])
    with Session() as db:
        stream = db.scalar(select(SyncStream))
        assert stream.status == "completed" and stream.error is None
        assert stream.last_success_at is not None and stream.cursor == {}
        assert stream.rows == count(db, SourceRecord) == int(first_record is not None)
    result = client.get(
        "/api/v1/stores/a/connections/conn-a/streams/summary", headers=HEAD
    )
    assert result.status_code == 200
    (summary,) = result.json()["items"]
    assert summary["status"] == "completed" and summary["error"] is None
    assert summary["next_retry_at"] is None


def test_accounting_accounts_empty_result_recovers_saved_cursor(monkeypatch):
    monkeypatch.setenv("ERP_PAGES_PER_JOB", "1")
    with Session.begin() as db:
        db.get(Connection, "conn-a").config = {
            "resources": ["accounting_accounts"],
            "webhooks_enabled": False,
        }

    assert tick(fake_client([[{"id": 1}]]))
    with Session.begin() as db:
        stream = db.scalar(select(SyncStream))
        assert stream.cursor == {"offset": 300}
        stream.status = "failed"
        stream.error = "http_400"
        stream.next_poll_at = now() - timedelta(seconds=1)

    offsets = []

    def respond(request):
        offsets.append(int(request.url.params["inicio"]))
        return httpx.Response(
            400, json={"mensagem": "Não foram encontrados registros."}
        )

    def client_factory(connection_id):
        return VarejonlineClient(
            connection_id, transport=httpx.MockTransport(respond), limiter=lambda: None
        )

    assert tick(client_factory)
    with Session.begin() as db:
        stream = db.scalar(select(SyncStream))
        assert stream.status == "completed" and stream.error is None
        assert stream.cursor == {} and stream.watermark is not None
        assert stream.rows == 1 and count(db, SourceRecord) == 1
        stream.next_poll_at = now() - timedelta(seconds=1)

    assert tick(client_factory)
    assert offsets == [300, 0]
    with Session() as db:
        stream = db.scalar(select(SyncStream))
        assert stream.status == "completed" and stream.rows == 0
        assert count(db, SourceRecord) == 1


@pytest.mark.parametrize(
    "resource,message",
    [
        ("products", "Não foram encontrados registros."),
        ("accounting_accounts", "Parâmetro inválido."),
        ("accounting_accounts", "Não foram encontrados registros. " + "x" * 4096),
        ("invoice_xml:1", "Nota fiscal não encontrada no DFe. Chave=incompleta"),
        ("invoice_cancel_xml:1", "Não foram encontrados registros."),
    ],
)
def test_unrecognized_bad_requests_remain_errors(resource, message):
    with VarejonlineClient(
        "conn-a",
        transport=httpx.MockTransport(
            lambda _: httpx.Response(400, json={"mensagem": message})
        ),
        limiter=lambda: None,
    ) as erp:
        with pytest.raises(ERPError, match="^http_400$"):
            erp.fetch(vo.resource_for(resource), {})


@pytest.mark.parametrize(
    "kind,message",
    [
        ("invoice_xml", "Nota fiscal não encontrada no DFe. Chave=" + "1" * 44),
        ("invoice_cancel_xml", "nota.fiscal.erro.mensageria.cancelamento.sem.xml"),
    ],
)
def test_unavailable_fiscal_xml_completes_without_an_artifact(kind, message):
    resource = f"{kind}:1"
    with Session.begin() as db:
        db.get(Connection, "conn-a").config = {
            "resources": ["goods_invoices"],
            "webhooks_enabled": False,
        }
    assert tick(fake_client([[]]))
    with Session.begin() as db:
        db.add(
            SyncStream(
                connection_id="conn-a", tenant_id="a", store_id="a", resource=resource
            )
        )

    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(400, json={"mensagem": message})

    def client_factory(connection_id):
        return VarejonlineClient(
            connection_id,
            transport=httpx.MockTransport(respond),
            limiter=lambda: None,
        )

    assert tick(client_factory)
    with Session.begin() as db:
        job = db.scalar(select(Job).where(Job.resource == resource))
        assert job.status == "completed" and job.attempts == 1
        assert job.error is None and job.finished_at and job.rows == 0
        assert count(db, SourceRecord) == 0
        stream = db.scalar(select(SyncStream).where(SyncStream.resource == resource))
        assert stream.status == "completed_without_xml"
        assert stream.error is None and stream.last_success_at
        stream.next_poll_at = now() - timedelta(seconds=1)
    assert tick(client_factory) is False
    base = "/api/v1/stores/a/connections/conn-a/streams"
    health = client.get(base + "?group=fiscal_files", headers=HEAD)
    assert health.status_code == 200
    (item,) = health.json()["items"]
    assert item["resource"] == resource and item["status"] == "completed_without_xml"
    assert item["error"] is None and item["next_retry_at"] is None
    assert message not in health.text
    issues = client.get(base + "?group=fiscal_files&issues_only=true", headers=HEAD)
    assert issues.status_code == 200 and issues.json()["items"] == []
    summary = client.get(base + "/summary", headers=HEAD)
    assert summary.status_code == 200
    fiscal = next(
        row for row in summary.json()["items"] if row["resource"] == "fiscal_files"
    )
    assert fiscal["status"] == "completed"
    assert fiscal["completed_count"] == fiscal["without_xml_count"] == 1
    assert (
        fiscal["failed_count"]
        == fiscal["warning_count"]
        == fiscal["pending_count"]
        == 0
    )
    assert fiscal["next_retry_at"] is None

    with Session.begin() as db:
        db.add(Job(id="old-queued-retry", connection_id="conn-a", resource=resource))
    assert tick(client_factory)
    assert len(requests) == 1
    with Session() as db:
        job = db.get(Job, "old-queued-retry")
        assert job.status == "completed" and job.error is None


@pytest.mark.parametrize(
    "resource,content_type,content",
    [
        ("cash_accounts", "application/json", b"["),
        ("cash_accounts", "text/html", b""),
        ("products", "application/json", b""),
    ],
)
def test_unrecognized_empty_or_malformed_pages_still_fail(
    resource, content_type, content
):
    with VarejonlineClient(
        "conn-a",
        transport=httpx.MockTransport(
            lambda _: httpx.Response(
                200, headers={"Content-Type": content_type}, content=content
            )
        ),
        limiter=lambda: None,
    ) as erp:
        with pytest.raises(ERPError, match="invalid_json"):
            erp.fetch(vo.resource_for(resource), {})


def test_failure_preserves_committed_page_and_watermark(monkeypatch):
    monkeypatch.setenv("ERP_PAGES_PER_JOB", "1")
    tick(fake_client([[product()]]))
    tick(fake_client([ERPError("http_500")]))
    with Session() as db:
        stream = db.scalar(select(SyncStream))
        assert (
            stream.offset == 300
            and stream.watermark is None
            and count(db, Product) == 1
        )
        job = db.scalar(select(Job).where(Job.status == "pending"))
        assert job.error == "http_500" and job.attempts == 1
        assert stream.next_poll_at == job.available_at


def test_exhausted_job_resumes_from_saved_cursor_automatically(monkeypatch):
    monkeypatch.setenv("ERP_PAGES_PER_JOB", "1")
    tick(fake_client([[product()]]))
    tick(fake_client([ERPError("invalid_json")]))
    with Session.begin() as db:
        retry = db.scalar(select(Job).where(Job.status == "pending"))
        retry.attempts = 4
        retry.available_at = now() - timedelta(seconds=1)
    tick(fake_client([ERPError("invalid_json")]))
    with Session() as db:
        stream = db.scalar(select(SyncStream))
        job = db.scalar(select(Job).where(Job.status == "failed"))
        assert job.attempts == 5 and job.finished_at is not None
        assert stream.status == "failed" and stream.error == "invalid_json"
        assert stream.next_poll_at == job.available_at
        assert stream.next_poll_at - job.finished_at >= timedelta(hours=1)
        assert stream.cursor == {"offset": 300} and stream.rows == 1
    recovered = fake_client([[]])
    assert tick(recovered) is False
    with Session.begin() as db:
        db.scalar(select(SyncStream)).next_poll_at = now() - timedelta(seconds=1)
    schedule()
    schedule()
    assert tick(recovered) is True
    assert [params["inicio"] for _, params in recovered.requests] == [300]
    with Session() as db:
        stream = db.scalar(select(SyncStream))
        assert stream.status == "completed" and stream.error is None
        assert stream.rows == 1 and count(db, Product) == 1
        assert count(db, Job) == 3


def test_scheduler_recovers_existing_failed_imports_and_respects_pause_and_config():
    schedule()
    with Session.begin() as db:
        stream = db.scalar(select(SyncStream))
        stream.status = "failed"
        stream.error = "http_400"
        stream.next_poll_at = now() - timedelta(seconds=1)
        db.scalar(select(Job)).status = "failed"
        db.get(Connection, "conn-a").config = {"resources": []}
    assert tick(fake_client([])) is False
    with Session.begin() as db:
        connection = db.get(Connection, "conn-a")
        connection.config = {"resources": ["products"]}
        connection.paused = True
    assert tick(fake_client([])) is False
    with Session.begin() as db:
        db.get(Connection, "conn-a").paused = False
    assert tick(fake_client([[]])) is True
    with Session() as db:
        assert db.scalar(select(SyncStream)).status == "completed"


def test_rejected_credentials_require_reconnect_before_retry():
    tick(fake_client([ReconnectRequired("refresh_rejected")]))
    with Session.begin() as db:
        assert db.get(Connection, "conn-a").status == "reconnect_required"
        stream = db.scalar(select(SyncStream))
        stream.next_poll_at = now() - timedelta(seconds=1)
    assert tick(fake_client([])) is False


@pytest.mark.parametrize("code", ["http_403", "http_404"])
def test_unavailable_resource_is_rechecked_later_without_blocking_other_imports(code):
    with Session.begin() as db:
        db.get(Connection, "conn-a").config = {"resources": ["products", "payables"]}

    class PartialClient(FixtureClient):
        def fetch(self, resource, params):
            if resource.name == "payables":
                raise StreamUnavailable(code)
            return []

    tick(PartialClient)
    tick(PartialClient)
    with Session() as db:
        states = {s.resource: s.status for s in db.scalars(select(SyncStream))}
        assert states == {"payables": "failed", "products": "completed"}
        assert db.get(Connection, "conn-a").status == "connected"
        job = db.scalar(select(Job).where(Job.resource == "payables"))
        assert job.attempts == 1 and job.error == code
        assert job.available_at - job.finished_at >= timedelta(days=1)
    assert tick(fake_client([])) is False


def test_expired_lease_recovery():
    schedule()
    with Session.begin() as db:
        job = db.scalar(select(Job))
        job.status = "running"
        job.attempts = 1
        job.lease_until = now() - timedelta(minutes=1)
    tick(fake_client([[]]))
    with Session() as db:
        job = db.scalar(select(Job))
        assert job.status == "completed" and job.attempts == 2


def test_independent_connections_parallel_and_no_duplicate_jobs():
    with Session.begin() as db:
        db.add(
            Connection(
                id="conn-b",
                tenant_id="b",
                store_id="b",
                branch_id="2",
                status="connected",
                config={"resources": ["products"]},
            )
        )
    schedule()
    schedule()
    with Session() as db:
        assert count(db, Job) == 2
    barrier = threading.Barrier(2, timeout=5)

    class ParallelClient(FixtureClient):
        def fetch(self, resource, params):
            barrier.wait()
            return []

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(tick, ParallelClient) for _ in range(2)]
        for future in futures:
            future.result(timeout=15)
    with Session() as db:
        assert (
            db.scalar(
                select(func.count()).select_from(Job).where(Job.status == "completed")
            )
            == 2
        )


def test_bearer_auth_decimal_transport_and_durable_rotation():
    with Session.begin() as db:
        db.get(Connection, "conn-a").credentials = encrypt_credentials(
            {
                "access_token": "old",
                "refresh_token": "old-refresh",
                "cnpj_empresa": "company-a",
                "expires_at": (now() - timedelta(minutes=1)).isoformat(),
            }
        )
    requests = []

    def respond(request):
        requests.append(request)
        if request.url.path.endswith("/oauth/token"):
            return httpx.Response(
                200,
                json={
                    "access_token": "rotated",
                    "refresh_token": "rotated-refresh",
                    "expires_in": 1800,
                },
            )
        assert (
            request.headers["Authorization"] == "Bearer rotated"
            and "token" not in request.url.params
        )
        return httpx.Response(200, content=b'[{"id":1,"preco":19.99000001}]')

    with VarejonlineClient(
        "conn-a", transport=httpx.MockTransport(respond), limiter=lambda: None
    ) as erp:
        assert erp.fetch(vo.resource_for("products"), {})[0]["preco"] == Decimal(
            "19.99000001"
        )
    with Session() as db:
        token = json.loads(
            Fernet(os.environ["CREDENTIAL_KEY"].encode()).decrypt(
                db.get(Connection, "conn-a").credentials.encode()
            )
        )
        assert token["refresh_token"] == "rotated-refresh" and len(requests) == 2


def test_shared_rate_limit_safe_errors_and_response_bounds(monkeypatch):
    from app.integrations.client import acquire_rate_slot

    with VarejonlineClient(
        "conn-a",
        transport=httpx.MockTransport(
            lambda _: httpx.Response(429, headers={"Retry-After": "240"}, text="secret")
        ),
        limiter=lambda: None,
    ) as erp:
        with pytest.raises(RetryLater) as failure:
            erp.fetch(vo.resource_for("products"), {})
        assert failure.value.seconds == 240 and "secret" not in str(failure.value)
    with pytest.raises(RetryLater):
        acquire_rate_slot()
    for content, maximum, code in [
        (b'{"error":"secret"}', 100, "invalid_list_response"),
        (b"[" + b" " * 50 + b"]", 20, "response_too_large"),
    ]:
        monkeypatch.setenv("ERP_MAX_RESPONSE_BYTES", str(maximum))
        with VarejonlineClient(
            "conn-a",
            transport=httpx.MockTransport(
                lambda _, c=content: httpx.Response(200, content=c)
            ),
            limiter=lambda: None,
        ) as erp:
            with pytest.raises(ERPError, match=code):
                erp.fetch(vo.resource_for("products"), {})


def test_api_permissions_scope_cursor_and_decimal_strings():
    ingest("products", [product(1), product(2), product(3)])
    page = client.get("/api/v1/stores/a/erp/products?limit=2", headers=HEAD).json()
    second = client.get(
        "/api/v1/stores/a/erp/products?after=" + page["next_cursor"], headers=HEAD
    ).json()
    assert len(page["items"]) == 2 and len(second["items"]) == 1
    assert not ({p["id"] for p in page["items"]} & {p["id"] for p in second["items"]})
    assert client.get("/api/v1/stores/b/erp/products", headers=HEAD).status_code == 403
    from app.main import app
    from app.auth import identity

    app.dependency_overrides[identity] = lambda: {"sub": "seller"}
    try:
        assert client.get("/api/v1/stores/a/erp/obligations").status_code == 403
    finally:
        app.dependency_overrides.clear()
    ingest("sales_orders", [order()])
    assert (
        client.get("/api/v1/stores/a/erp/documents", headers=HEAD).json()["items"][0][
            "total"
        ]
        == "100.01000000"
    )


def test_config_backfill_company_binding_and_timezone():
    tick(fake_client([[product()], []]))
    assert (
        client.patch(
            "/api/v1/stores/a/connections/conn-a",
            headers=HEAD,
            json={"config": {"resources": ["https://private-server"]}},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/stores/a/connections/conn-a/sync",
            headers=HEAD,
            json={"resource": "products", "full_refresh": True},
        ).status_code
        == 200
    )
    with Session() as db:
        stream = db.scalar(select(SyncStream))
        assert (
            stream.watermark is None and stream.cursor == {} and count(db, Product) == 1
        )
    from app.integrations.client import ReconnectRequired
    from app.integrations.mapping import parse_datetime

    with pytest.raises(ReconnectRequired, match="erp_company_changed"):
        validate_token(
            {"access_token": "new", "refresh_token": "new", "cnpj_empresa": "other"},
            {"cnpj_empresa": "original"},
        )
    assert parse_datetime("17-11-2026 12:00:00").hour == 15
    assert parse_datetime("17-11-2018 12:00:00").hour == 14


def test_configure_resource_scope_preserves_settings_and_cursor(monkeypatch):
    monkeypatch.setenv("ERP_PAGES_PER_JOB", "1")
    original_config = {
        "resources": ["products", "sale_configurations"],
        "initial_since": "2025-01-01T00:00:00+00:00",
        "fetch_invoice_xml": False,
        "webhooks_enabled": False,
        "reconciliation_seconds": 120,
        "source": {"branch_name": "Loja A"},
    }
    with Session.begin() as db:
        db.get(Connection, "conn-a").config = {
            **original_config,
            "resources": ["products"],
        }
    assert tick(fake_client([[product()]]))
    with Session.begin() as db:
        db.get(Connection, "conn-a").config = original_config

    url = "/api/v1/stores/a/connections/conn-a"
    for invalid in ([], ["products", "products"], ["unknown"]):
        assert (
            client.patch(url, headers=HEAD, json={"resources": invalid}).status_code
            == 422
        )
    selection = ["products"]
    assert (
        client.patch(url, headers=HEAD, json={"resources": selection}).status_code
        == 200
    )
    assert (
        client.post(
            url + "/sync", headers=HEAD, json={"resource": "sale_configurations"}
        ).status_code
        == 422
    )
    with Session() as db:
        assert db.get(Connection, "conn-a").config == {
            **original_config,
            "resources": selection,
        }
        stream = db.scalar(select(SyncStream))
        assert stream.cursor == {"offset": 300} and count(db, SourceRecord) == 1


def test_bulk_pages_use_bounded_queries():
    from sqlalchemy import event
    from app.db import engine

    statements = []

    def capture(*args):
        statements.append(args[2])

    event.listen(engine, "before_cursor_execute", capture)
    try:
        ingest("products", [product(i) for i in range(100)])
        product_queries = len(statements)
        statements.clear()
        ingest(
            "inventory_current",
            [{**balance(), "produto": {"id": i}} for i in range(100)],
        )
        assert product_queries < 15 and len(statements) < 15
    finally:
        event.remove(engine, "before_cursor_execute", capture)


def test_duplicate_pages_fail_without_advancing_cursor_and_pause_prevents_collection(
    monkeypatch,
):
    monkeypatch.setenv("ERP_PAGES_PER_JOB", "1")
    tick(fake_client([[product()]]))
    tick(fake_client([[product()]]))
    with Session.begin() as db:
        stream = db.scalar(select(SyncStream))
        assert stream.offset == 300 and stream.error == "pagination_stalled"
        db.get(Connection, "conn-a").paused = True
    forbidden = fake_client([AssertionError("should not collect")])
    tick(forbidden)
    assert forbidden.requests == []


def test_http_401_refreshes_once_and_stream_paths_reject_untrusted_urls():
    calls = []

    def response(request):
        calls.append(request)
        if request.url.path.endswith("/oauth/token"):
            return httpx.Response(
                200, json={"access_token": "renewed", "expires_in": 1800}
            )
        if request.headers["Authorization"] == "Bearer renewed":
            return httpx.Response(200, json=[])
        return httpx.Response(401)

    with VarejonlineClient(
        "conn-a", transport=httpx.MockTransport(response), limiter=lambda: None
    ) as erp:
        assert erp.fetch(vo.resource_for("products"), {}) == []
    assert len(calls) == 3
    for name in (
        "prices:https://internal",
        "invoice_xml:../1",
        "unknown",
        "prices:1/../2",
    ):
        with pytest.raises(ValueError):
            vo.resource_for(name)


def test_oauth_consumes_state_once_verifies_branch_and_binds_company(monkeypatch):
    from app.db import OAuthState
    from app.integrations import oauth

    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            json={
                "access_token": "new",
                "refresh_token": "new-refresh",
                "expires_in": 1800,
                "cnpj_empresa": "company-a",
            }
            if request.url.path.endswith("/oauth/token")
            else {"id": 1},
        )
    )
    original_client = httpx.Client
    monkeypatch.setattr(oauth, "acquire_rate_slot", lambda: None)
    monkeypatch.setattr(
        oauth.httpx,
        "Client",
        lambda **kwargs: original_client(transport=transport, **kwargs),
    )
    with Session.begin() as db:
        db.add(OAuthState(id="once", connection_id="conn-a"))
    response = client.get(
        "/api/v1/oauth/varejonline/callback?code=unused-code&state=once",
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert (
        client.get(
            "/api/v1/oauth/varejonline/callback?code=unused-code&state=once"
        ).status_code
        == 400
    )
    with Session() as db:
        token = json.loads(
            Fernet(os.environ["CREDENTIAL_KEY"].encode()).decrypt(
                db.get(Connection, "conn-a").credentials.encode()
            )
        )
        assert (
            token["refresh_token"] == "new-refresh"
            and db.get(OAuthState, "once") is None
        )


def test_return_cancellation_from_entry_in_both_arrival_orders():
    returned = {
        "id": 1,
        "entidade": {"id": 1},
        "tipoDevolucao": "ONLINE",
        "idEntradaGerada": 5,
        "data": "17/11/2026",
        "itensDevolvidos": [],
    }
    entry = {
        "id": 5,
        "entidade": {"id": 1},
        "tipoEntrada": "DEVOLUCAO_VENDA",
        "data": "17/11/2026",
        "cancelado": True,
        "itensDisponiveis": [],
    }
    ingest("inbound_movements", [entry])
    ingest("sales_returns", [returned])
    with Session() as db:
        assert (
            db.scalar(select(Document).where(Document.kind == "sales_return")).status
            == "canceled"
        )
    ingest("inbound_movements", [{**entry, "cancelado": False}])
    with Session() as db:
        assert (
            db.scalar(select(Document).where(Document.kind == "sales_return")).status
            == "recorded"
        )
    ingest("inbound_movements", [entry])
    with Session() as db:
        assert (
            db.scalar(select(Document).where(Document.kind == "sales_return")).status
            == "canceled"
        )


def test_schema_drift_is_quarantined_and_oauth_logs_redact_codes():
    assert ingest("products", [product(ativo="unexpected")]) == (1, 1)
    from app.integrations.logging import OAuthAccessFilter
    import logging

    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        "",
        0,
        "%s %s %s %s %s",
        (
            "remote",
            "GET",
            "/api/v1/oauth/varejonline/callback?code=secret&state=private",
            "1.1",
            303,
        ),
        None,
    )
    OAuthAccessFilter().filter(record)
    assert "secret" not in record.getMessage() and "private" not in record.getMessage()


def test_xml_backlog_does_not_starve_dataset_continuations(monkeypatch):
    from app import worker

    monkeypatch.setenv("ERP_PAGES_PER_JOB", "1")
    with Session.begin() as db:
        connection = db.get(Connection, "conn-a")
        connection.config = {
            "resources": ["products", "sales_orders", "goods_invoices"]
        }
        past = now() - timedelta(hours=1)
        for i in range(150):
            db.add(
                SyncStream(
                    tenant_id="a",
                    store_id="a",
                    connection_id="conn-a",
                    resource=f"invoice_xml:{i + 1}",
                    next_poll_at=past,
                )
            )
            db.add(
                Job(
                    connection_id="conn-a",
                    resource=f"invoice_xml:{i + 1}",
                    status="pending",
                    available_at=past,
                )
            )
    calls = []

    def observed_sync(job_id, client_factory=None):
        with Session.begin() as db:
            job = db.get(Job, job_id)
            calls.append(job.resource)
            job.status = "completed"
            job.finished_at = now()
            job.lease_until = None
            state = db.scalar(
                select(SyncStream).where(
                    SyncStream.connection_id == job.connection_id,
                    SyncStream.resource == job.resource,
                )
            )
            state.status = "completed"
            state.next_poll_at = now() + timedelta(hours=1)

    monkeypatch.setattr(worker, "sync_job", observed_sync)
    for _ in range(6):
        assert worker.tick() is True
    assert [name.startswith("invoice_xml:") for name in calls] == [
        False,
        True,
        False,
        True,
        False,
        True,
    ]
    assert set(calls[::2]) == {"products", "sales_orders", "goods_invoices"}


def test_active_global_cooldown_does_not_claim_or_churn_pending_jobs(monkeypatch):
    from app import worker
    from app.erp_models import RateLimit
    from app.integrations.client import rate_key

    schedule()
    with Session.begin() as db:
        db.add(RateLimit(id=rate_key(), blocked_until=now() + timedelta(minutes=3)))
    assert (
        worker.tick(fake_client([AssertionError("No provider calls during cooldown")]))
        is False
    )
    with Session() as db:
        job = db.scalar(select(Job))
        assert job.status == "pending" and job.attempts == 0


def test_busy_worker_skips_sleep_but_idle_worker_remains_interruptible(monkeypatch):
    from app import worker

    monkeypatch.setattr(worker, "STOPPING", False)
    calls = []
    waits = []

    def fake_tick():
        calls.append(len(waits))
        return len(calls) < 3

    def fake_sleep(seconds):
        waits.append(seconds)
        worker.stop()

    monkeypatch.setattr(worker, "tick", fake_tick)
    monkeypatch.setattr(worker.time, "sleep", fake_sleep)
    worker.run_worker()
    assert calls == [0, 0, 0] and waits == [0.5]


def test_worker_pool_is_bounded_and_parallelizes_independent_turns(monkeypatch):
    from app import worker

    monkeypatch.setenv("ERP_WORKER_CONCURRENCY", "2")
    barrier = threading.Barrier(2)
    names = []

    def run_once():
        names.append(threading.current_thread().name)
        barrier.wait(timeout=5)

    monkeypatch.setattr(worker, "run_worker", run_once)
    worker.run()
    assert len(set(names)) == 2


def test_parallel_turns_keep_same_account_reads_serialized():
    with Session.begin() as db:
        db.get(Connection, "conn-a").config = {
            "resources": ["products", "sales_orders"]
        }
    schedule()
    entered = threading.Event()
    release = threading.Event()
    calls = []

    class Guarded(FixtureClient):
        def fetch(self, resource, params):
            calls.append(resource.name)
            if not entered.is_set():
                entered.set()
                assert release.wait(timeout=5)
            return []

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(tick, Guarded)
        try:
            assert entered.wait(timeout=5)
            assert pool.submit(tick, Guarded).result(timeout=3) is False
            assert len(calls) == 1
        finally:
            release.set()
        assert first.result(timeout=5) is True
    assert tick(Guarded) is True
    assert set(calls) == {"products", "sales_orders"} and len(calls) == 2
