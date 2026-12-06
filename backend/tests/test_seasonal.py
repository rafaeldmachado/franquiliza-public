"""PostgreSQL contract for a saved August buying scenario."""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from sqlalchemy import select

from test_operations import HEAD, client, data  # noqa: F401
from app.db import Connection, Event, Session, Store, Tenant
from catalog_fixture import SEASONAL
from app.integrations.storage import persist_page
from app.integrations.varejonline import resource_for

ROOT = "/api/v1/stores/a/seasonal"


def variant(id, sku, season, model="FLO", size="6", group="800 - VESTIDO"):
    return {
        "id": id,
        "codigoInterno": sku,
        "descricao": sku,
        "codigoReferenciaBase": model,
        "ativo": True,
        "permiteVenda": True,
        "mercadoriaBase": False,
        "unidade": "PC",
        "preco": 100,
        "categorias": [
            {"nivel": "GRUPO", "nome": group},
            {"nivel": "CATEGORIA", "nome": "Categoria ampla do ERP"},
            {"nivel": "GÊNERO", "nome": "FEMININO"},
            {"nivel": "COLEÇÃO", "nome": season},
        ],
        "valorAtributos": [{"nome": "TAMANHO", "valor": size}],
    }


def sale(id, day, units, customer=1, product=1, discount=20, canceled=False):
    return {
        "id": id,
        "data": day,
        "entidade": {"id": 1},
        "cliente": {"id": customer},
        "valorTotal": (100 - discount) * units,
        "cancelado": canceled,
        "itens": [
            {
                "produto": {"id": product},
                "quantidade": units,
                "unidade": "PC",
                "valorTotal": 100 * units,
                "valorDesconto": discount * units,
            },
        ],
    }


def ingest(resource, payload):
    with Session.begin() as db:
        rows, errors = persist_page(
            db, db.get(Connection, "seasonal"), resource_for(resource), payload
        )
        assert rows == len(payload) and not errors


@pytest.fixture
def scenario():
    with Session.begin() as db:
        db.get(Store, "a").settings = {"catalog_behavior": {"seasonal": SEASONAL}}
        db.add(
            Connection(
                id="seasonal",
                tenant_id="a",
                store_id="a",
                branch_id="1",
                config={"fixture": {"end": "2026-08-15"}},
            )
        )
    ingest(
        "products",
        [
            variant(1, "ANTIGO", "MI25"),
            variant(2, "0012", "MI26"),
            variant(3, "NOVO", "MI26", "RIO"),
            variant(4, "OUTRA-GRADE", "MI25", size="8"),
            variant(5, "VERAO", "MV25"),
            variant(6, "INVERNO-ALIAS", "INVERNO26", "SERRA"),
        ],
    )
    ingest(
        "parties",
        [
            {"id": 1, "nome": "Pessoa A"},
            {"id": 2, "nome": "Pessoa B"},
            {"id": 3, "nome": "Diversos"},
        ],
    )
    ingest(
        "sales_orders",
        [
            sale(10, "01-01-2024", 1, product=5),
            sale(11, "20-08-2025", 4),
            sale(12, "09-09-2025", 6),
            sale(13, "15-09-2025", 4, discount=70),
            sale(14, "10-10-2025", 4),
            sale(15, "01-11-2025", 5),
            sale(16, "04-11-2025", 4),
            sale(17, "11-11-2025", 5, customer=2),
            sale(18, "15-11-2025", 5, customer=3),
            sale(19, "18-11-2025", 1, customer=2),
            sale(20, "20-11-2025", 90, canceled=True),
            sale(21, "25-11-2025", 90, product=5),
        ],
    )
    ingest(
        "sales_returns",
        [
            {
                "id": 100,
                "tipoDevolucao": "ONLINE",
                "data": "26-11-2025",
                "entidade": {"id": 1},
                "idPedido": 15,
                "itensDevolvidos": [{"idProduto": 1, "quantidade": 1, "unidade": "PC"}],
            }
        ],
    )
    ingest(
        "inventory_history",
        [
            {
                "id": str(product),
                "produto": {"id": product},
                "entidade": {"id": 1},
                "data": "2026-08-16",
                "quantidade": quantity,
            }
            for product, quantity in ((1, 40), (4, 100), (5, 50))
        ],
    )
    return {
        "context": {
            "connection": "seasonal",
            "as_of": "2026-08-16",
            "season": "MI26",
            "season_from": "2026-11-01",
            "season_to": "2026-11-01",
            "comparable_collection": "MI25",
            "comparable_from": "2025-11-01",
            "aliases": {"INVERNO26": "MI26"},
        },
        "assumptions": {
            "new_growth": 100,
            "inflation": 10,
            "discount": 25,
            "reserve": 10,
            "reuse": 50,
            "buffer": 20,
            "promotions": [{"month": "2026-09-01", "lift": 50}],
            "budget": 70,
            "sellability_weight": 0,
            "margin_weight": 0,
            "price_weight": 0,
            "variety_weight": 100,
        },
        "candidates": [
            {"sku": "0012", "cost": 20},
            {"sku": "NOVO", "cost": 24, "compare_sku": "ANTIGO"},
            {"sku": "FUTURO", "name": "Cotação", "compare_sku": "ANTIGO"},
            {"sku": "INVERNO-ALIAS", "compare_sku": "OUTRA-GRADE"},
        ],
    }


def preview(scenario):
    result = client.post(ROOT + "/preview", json=scenario, headers=HEAD)
    assert result.status_code == 200, result.text
    return result.json()


def test_august_forecast_and_carryover(scenario):
    plan = preview(scenario)
    summary = plan["forecast"]
    assert (summary["pieces"], summary["gross"], summary["net"]) == (25, 2750, 2062.5)
    assert summary["lookback_days"] > 365
    assert summary["cohorts"]["returning"]["customers"] == 1
    assert summary["cohorts"]["returning"]["frequency"] == 2
    assert summary["cohorts"]["returning"]["pieces"] == 8
    assert summary["cohorts"]["new"]["pieces"] == 6
    assert summary["cohorts"]["anonymous"]["customers"] is None
    assert summary["cohorts"]["anonymous"]["pieces"] == 5
    assert summary["returned_units"] == 1
    assert summary["identity_coverage"] == pytest.approx(14 / 19, abs=1e-6)
    assert {r["month"] for r in plan["history"]["rows"]} == {
        "2025-08-01",
        "2025-09-01",
        "2025-10-01",
        "2025-11-01",
    }
    assert (
        next(row for row in plan["history"]["labels"] if row["raw"] == "INVERNO26")[
            "year"
        ]
        == 2026
    )
    assert any(
        row["sku"] == "INVERNO-ALIAS" for row in plan["selection"]["suggestions"]
    )
    lines = plan["grades"]
    assert len(lines) == 1
    line = lines[0]
    assert line["grade"] == ["VESTIDO", "6", "FEMININO", "PC"]
    assert line["safety_units"] == 5 and line["buffer_basis"] == "scenario"
    assert line["usable"] == 9 and line["gap"] == 21
    assert line["carryover"][0]["skus"] == ["ANTIGO"]
    assert [
        row["regular_consumed"] for row in plan["inventory"]["months"]
    ] == pytest.approx([4 * 15 / 31, 6, 4])
    september = plan["inventory"]["months"][1]
    assert (september["event_consumed"], september["deep_discount_history"]) == (5, 4)
    ranked = {row["sku"]: row for row in plan["selection"]["rows"]}
    assert ranked["0012"]["similarity"] == "model"
    assert ranked["NOVO"]["evidence"] == ["ANTIGO"]
    assert ranked["FUTURO"]["cost"] is None and ranked["FUTURO"]["quantity"] == 0
    assert ranked["0012"]["quantity"] == 2 and ranked["NOVO"]["quantity"] == 1
    assert plan["selection"]["issues"][0]["sku"] == "INVERNO-ALIAS"


def test_saved_snapshot_idempotent_and_reviewable_after_source_changes(scenario):
    plan = preview(scenario)
    request = {
        "key": str(uuid4()),
        "title": "Pedido de inverno",
        "scenario": scenario,
        "fingerprint": plan["fingerprint"],
        "quantities": {"0012": 2, "NOVO": 1},
    }
    broken = {**request, "quantities": {"0012": 22}}
    assert client.post(ROOT + "/drafts", json=broken, headers=HEAD).status_code == 422
    url = ROOT + "/drafts/" + request["key"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(
            pool.map(
                lambda _: client.post(ROOT + "/drafts", json=request, headers=HEAD),
                range(2),
            )
        )
    assert [reply.status_code for reply in replies] == [200, 200]
    saved = replies[0].json()
    assert replies[1].json() == saved
    assert saved["summary"]["known_cost"] == 64
    ingest("sales_orders", [sale(22, "26-11-2025", 12)])
    assert preview(scenario)["forecast"]["pieces"] == 37
    assert (
        client.post(
            ROOT + "/drafts", json={**request, "key": str(uuid4())}, headers=HEAD
        ).status_code
        == 409
    )
    assert client.get(url, headers=HEAD).json() == saved
    assert client.get(ROOT + "/drafts", headers=HEAD).json()["drafts"] == [
        saved["summary"]
    ]
    assert client.get(url + "/export", headers=HEAD).json()["csv"] == (
        "Produto;Quantidade;Unidade\r\n0012;2;PC\r\nNOVO;1;PC\r\n"
    )
    assert client.get(url.replace("/a/", "/b/"), headers=HEAD).status_code == 403
    with Session.begin() as db:
        assert (
            len(
                db.scalars(
                    select(Event).where(Event.kind == "seasonal_purchase_draft_saved")
                ).all()
            )
            == 1
        )
        db.get(Tenant, "a").modules = ["dashboard"]
    assert client.get(url, headers=HEAD).status_code == 403
