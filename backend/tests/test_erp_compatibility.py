"""Regression contracts from pi-server origin/main f79d980a, including Grafana facts."""

from datetime import timedelta
from decimal import Decimal
import pytest
from sqlalchemy import select, text
from test_operations import data, client, HEAD  # noqa: F401
from test_erp import erp_environment, ingest, product, order, balance, count  # noqa: F401
from app.db import Record, Session, Store, now
from app.erp_models import (
    Document,
    PaymentComponent,
    PriceList,
    Product,
    SourceRecord,
    SyncStream,
)
from app.integrations.reporting import SALES_VIEW, RECEIPTS_VIEW
from app.integrations.grafana import QUERIES


def install_views():
    from app.db import engine

    with engine.begin() as db:
        db.execute(text(SALES_VIEW))
        db.execute(text(RECEIPTS_VIEW))


def seed_facts():
    ingest(
        "parties",
        [{"id": 7, "nome": "Cliente", "documento": "redacted", "classes": ["CLIENTE"]}],
    )
    ingest("sellers", [{"id": 9, "nome": "Vendedora", "ativo": True, "terceiroId": 17}])
    p = order(
        horario="15:42:11",
        idProvisao=88,
        valorLiquido="80",
        valorDesconto="10",
        valorFrete="2",
        composicaoPagamento={
            "valorAdiantamento": "20",
            "valorVoucher": "5",
            "valorValePresente": "0",
            "valorTroca": "15",
        },
        itens=[
            {
                "produto": {"id": 1},
                "quantidade": 2,
                "valorTotal": "100.01",
                "valorDesconto": "10",
                "valorDescontoItem": "4",
                "valorDescontoRateado": "6",
                "valorCusto": "40",
            }
        ],
    )
    ingest("sales_orders", [p])
    for id in (1, 2):
        ingest(
            "receivables",
            [
                {
                    "id": id,
                    "entidade": {"id": 1},
                    "terceiro": {"id": 7},
                    "idProvisao": 88,
                    "valor": "50",
                    "baixada": True,
                    "valorBaixado": "50",
                    "dataBaixa": "17/11/2026",
                    "composicaoValorBaixado": {
                        "saldoDevedor": 0,
                        "cartoes": [
                            {
                                "numParcelas": 2,
                                "recebimentoOperadoraCartao": [
                                    {
                                        "numeroParcela": id,
                                        "valorBruto": "50",
                                        "valorLiquido": "48",
                                        "dataVencimento": f"17/0{id}/2027",
                                        "idParcelaOperadoraCartao": 100 + id,
                                    }
                                ],
                            }
                        ],
                    },
                }
            ],
        )


def test_product_taxonomy_dimensions_and_source_history_cover_storefront():
    ingest(
        "products",
        [
            product(
                codigoReferenciaBase="REF",
                codigoSKU="SKU",
                codigoInterno="INTERNAL",
                produtoBase={"id": 10, "nome": "Vestido"},
                permiteVenda=True,
                mercadoriaBase=False,
                dataCriacao="15-10-2026 11:20:00",
                urlsFotosProduto=["https://cdn.example/image.jpg"],
                valorAtributos=[
                    {"nome": "COR", "valor": "Azul"},
                    {"nome": "TAMANHO", "valor": "6"},
                ],
                categorias=[
                    {"nivel": "CATEGORIA", "nome": "Vestidos"},
                    {"nivel": "MARCA", "nome": "Milon"},
                    {"nivel": "COLEÇÃO", "nome": "Verão"},
                    {"nivel": "GÊNERO", "nome": "Menina"},
                ],
            )
        ],
    )
    with Session() as db:
        row = db.scalar(select(Product))
        assert row.reference == "REF"
        assert row.variant_attributes == {"COR": "Azul", "TAMANHO": "6"}
        assert {c["scheme"]: c["name"] for c in row.classifications} == {
            "CATEGORIA": "Vestidos",
            "MARCA": "Milon",
            "COLEÇÃO": "Verão",
            "GÊNERO": "Menina",
        }
        from app.integrations.industry_profiles import export_projection

        assert export_projection(row, {}, "pi-apparel")["collection"] == "Verão"
        assert row.parent_external_id == "10" and row.saleable and not row.is_parent
        assert row.created_at.hour == 14 and row.attributes["sku_code"] == "SKU"
        assert row.attributes["images"] == ["https://cdn.example/image.jpg"]


def test_intraday_money_components_and_reports_do_not_multiply_sales():
    seed_facts()
    install_views()
    with Session() as db:
        doc = db.scalar(select(Document).where(Document.kind == "sales_order"))
        assert doc.occurred_at.hour == 18 and doc.occurred_at.minute == 42
        assert doc.attributes["legacy_bi_net"] == 60 and doc.total == Decimal("100.01")
        assert count(db, PaymentComponent) == 2
        row = db.execute(text("SELECT * FROM erp_reporting_sales")).mappings().one()
        assert row["commercial_net"] == Decimal("100.01") and row["legacy_bi_net"] == 60
        assert row["legacy_gross"] == Decimal("110.01") and row["card_fees"] == 4
        assert (
            row["cost_total"] == 40 and row["units"] == 2 and row["scheduled_net"] == 96
        )
        assert row["seller_name"] == "Vendedora" and row["customer_name"] == "Cliente"
        receipts = (
            db.execute(text("SELECT * FROM erp_reporting_receipts")).mappings().all()
        )
        assert len(receipts) == 2 and sum(r["net"] for r in receipts) == 96
    result = client.get(
        "/api/v1/stores/a/erp/reports/sales?since=2026-11-01&until=2026-11-30",
        headers=HEAD,
    )
    assert (
        result.status_code == 200 and result.json()["items"][0]["legacy_bi_net"] == "60"
    )
    assert (
        client.get(
            "/api/v1/stores/b/erp/reports/sales?since=2026-11-01&until=2026-11-30",
            headers=HEAD,
        ).status_code
        == 403
    )


@pytest.mark.parametrize("report", list(QUERIES))
def test_grafana_panel_family_queries_execute_and_are_scoped(report):
    seed_facts()
    install_views()
    response = client.get(
        f"/api/v1/stores/a/erp/reports/metrics/{report}?since=2026-01-01&until=2027-12-31",
        headers=HEAD,
    )
    assert response.status_code == 200, response.text
    assert response.json()["items"]
    if report == "overview":
        row = response.json()["items"][0]
        assert (
            row["transactions"] == 1
            and Decimal(row["legacy_bi_net"]) == 60
            and Decimal(row["ticket"]) == 60
        )
        assert Decimal(row["units_per_transaction"]) == 2


def table(id=1, **extra):
    return {
        "id": id,
        "nome": "Tabela",
        "ativo": True,
        "disponivel": True,
        "permanente": True,
        "promocao": False,
        "idsEntidades": [1],
        **extra,
    }


def test_public_price_eligibility_and_unknown_calculated_rules_fail_closed():
    from app.integrations.catalog import effective_price

    ingest(
        "price_lists",
        [
            table(),
            table(2, promocao=True, peso=20),
            table(3, peso=99, classificacoesCliente=[{"id": 1}]),
        ],
    )
    ingest("prices:1", [{"produto": {"id": 1}, "preco": 100, "ativo": True}])
    ingest("prices:2", [{"produto": {"id": 1}, "preco": 80, "ativo": True}])
    ingest("prices:3", [{"produto": {"id": 1}, "preco": 1, "ativo": True}])
    from app.erp_models import Price

    with Session() as db:
        tables = {
            source.external_id: row
            for row, source in db.execute(
                select(PriceList, SourceRecord).join(
                    SourceRecord, SourceRecord.id == PriceList.id
                )
            )
        }
        prices = {row.price_list_external_id: row for row in db.scalars(select(Price))}
        assert effective_price(tables, prices, "1", now())[:3] == (80, 100, "2")
        assert effective_price(tables, prices, "1", now(), configured="1")[:3] == (
            100,
            None,
            "1",
        )
        assert effective_price(tables, prices, "1", now(), unresolved=True)[0] is None
        assert effective_price(tables, prices, "2", now())[0] is None
        discount = {
            "percent": 10,
            "starts_at": (now() - timedelta(days=1)).isoformat(),
            "expires_at": (now() + timedelta(days=1)).isoformat(),
        }
        assert effective_price(tables, prices, "1", now(), local_discount=discount)[
            :2
        ] == (72, 80)
        discount["expires_at"] = (now() - timedelta(minutes=1)).isoformat()
        assert effective_price(tables, prices, "1", now(), local_discount=discount)[
            :2
        ] == (80, 100)


def test_public_catalog_uses_saleable_fresh_stock_and_no_private_payload():
    ingest(
        "products",
        [
            product(
                permiteVenda=True,
                mercadoriaBase=False,
                codigoReferenciaBase="REF",
                valorAtributos=[{"nome": "COR", "valor": "Azul"}],
            )
        ],
    )
    ingest("inventory_current", [balance()])
    ingest("price_lists", [table()])
    ingest("prices:1", [{"produto": {"id": 1}, "preco": 100, "ativo": True}])
    with Session.begin() as db:
        for name in ("products", "inventory_current", "price_lists", "prices:1"):
            stream = db.scalar(select(SyncStream).where(SyncStream.resource == name))
            if not stream:
                db.add(
                    SyncStream(
                        tenant_id="a",
                        store_id="a",
                        connection_id="conn-a",
                        resource=name,
                        last_success_at=now(),
                    )
                )
            else:
                stream.last_success_at = now()
    response = client.get("/api/v1/public/stores/a/catalog")
    assert response.status_code == 200, response.text
    row = response.json()["products"][0]
    assert (
        row["price"] == "100.00"
        and row["reference"] == "REF"
        and Decimal(row["stock"]) == 7
    )
    assert "payload" not in row and "tenant_id" not in row and "cost" not in row
    with Session.begin() as db:
        db.scalar(
            select(SyncStream).where(SyncStream.resource == "inventory_current")
        ).last_success_at = now() - timedelta(hours=25)
    assert client.get("/api/v1/public/stores/a/catalog").status_code == 503


def test_local_policies_are_typed_audited_and_not_overwritten_by_erp():
    discount = {
        "reference": "REF",
        "percent": "15.00",
        "starts_at": now().isoformat(),
        "expires_at": (now() + timedelta(days=1)).isoformat(),
    }
    assert (
        client.put(
            "/api/v1/stores/a/policies/parent_discount/REF", json=discount, headers=HEAD
        ).status_code
        == 200
    )
    assert (
        client.put(
            "/api/v1/stores/a/policies/parent_discount/REF",
            json={**discount, "percent": 150},
            headers=HEAD,
        ).status_code
        == 422
    )
    config = {
        "weights": dict(age=15, excess=20, demand=30, season=15, discount=10, value=10)
    }
    assert (
        client.put(
            "/api/v1/stores/a/policies/ranking_profile/main",
            json={"name": "Equilibrado", "config": config},
            headers=HEAD,
        ).status_code
        == 200
    )
    schedule = {
        "profile_id": "main",
        "starts_at": now().isoformat(),
        "expires_at": (now() + timedelta(days=1)).isoformat(),
    }
    assert (
        client.put(
            "/api/v1/stores/a/policies/ranking_schedule/one",
            json=schedule,
            headers=HEAD,
        ).status_code
        == 200
    )
    assert (
        client.put(
            "/api/v1/stores/a/policies/ranking_schedule/two",
            json=schedule,
            headers=HEAD,
        ).status_code
        == 409
    )
    ingest("products", [product(codigoReferenciaBase="REF")])
    with Session() as db:
        assert (
            db.scalar(select(Record).where(Record.kind == "parent_discount")).data[
                "percent"
            ]
            == "15.00"
        )
        assert (
            db.scalar(select(Record).where(Record.kind == "ranking_schedule")).data[
                "config"
            ]["weights"]["demand"]
            == 30
        )


def test_cash_reconciliation_and_non_cash_balances_keep_their_semantics():
    ingest(
        "cash_reconciliations",
        [
            {
                "id": 1,
                "entidade": {"id": 1},
                "operacao": "FECHAMENTO",
                "dataOperacao": "17/11/2026 20:15:00",
                "valorDinheiro": 5,
                "fechamentoCaixa": {
                    "valoresInformados": {"dinheiro": 5},
                    "valoresCalculados": {"dinheiro": 6},
                },
            }
        ],
    )
    with Session() as db:
        row = db.scalar(select(Document))
        assert row.kind == "cash_reconciliation" and row.occurred_at.hour == 23
        assert (
            row.direction == "none"
            and row.total is None
            and row.attributes["cash_closing"]["valoresInformados"]["dinheiro"] == 5
        )
    ingest(
        "receivables",
        [
            {
                "id": 1,
                "entidade": {"id": 1},
                "valor": 100,
                "baixada": False,
                "composicaoValorBaixado": {"saldoDevedor": 100, "idRenegociacao": 999},
            }
        ],
    )
    with Session() as db:
        assert count(db, PaymentComponent) == 0


def test_ranking_schedule_retains_snapshot_when_profile_changes():
    config = {
        "weights": dict(age=15, excess=20, demand=30, season=15, discount=10, value=10)
    }
    profile = {"name": "Original", "config": config}
    path = "/api/v1/stores/a/policies/"
    assert (
        client.put(
            path + "ranking_profile/main", json=profile, headers=HEAD
        ).status_code
        == 200
    )
    schedule = {
        "profile_id": "main",
        "starts_at": now().isoformat(),
        "expires_at": (now() + timedelta(days=1)).isoformat(),
    }
    assert (
        client.put(
            path + "ranking_schedule/one", json=schedule, headers=HEAD
        ).status_code
        == 200
    )
    assert (
        client.put(
            path + "ranking_profile/main",
            json={**profile, "name": "Changed"},
            headers=HEAD,
        ).status_code
        == 200
    )
    assert (
        client.put(
            path + "ranking_schedule/one",
            json={**schedule, "canceled": True},
            headers=HEAD,
        ).status_code
        == 200
    )
    with Session() as db:
        row = db.scalar(select(Record).where(Record.kind == "ranking_schedule"))
        assert row.data["profile_name"] == "Original"
    settings = {
        "display_name": "Minha loja",
        "show_prices": False,
        "context": {"season_mapping": {"Verão": "summer"}},
    }
    assert (
        client.put(
            path + "storefront_settings/default", json=settings, headers=HEAD
        ).status_code
        == 200
    )
    with Session() as db:
        assert db.get(Store, "a").settings["storefront"]["show_prices"] is False
