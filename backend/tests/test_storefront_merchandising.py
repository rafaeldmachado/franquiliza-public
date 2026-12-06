from datetime import timedelta
from zoneinfo import ZoneInfo

from app.db import Session, Store, now
from app.storefront_merchandising import FACTORS, MerchandisingScore, rank_products
from app.storefront_ranking_signals import ranking_signals
from test_erp import balance, erp_environment, ingest, order, product  # noqa: F401
from test_erp_industries import refresh_inventory
from test_operations import HEAD, client, data  # noqa: F401


def weights(**values):
    return {factor: values.get(factor, 0) for factor in FACTORS}


def test_scores_and_rotation_match_pi_server():
    products = [
        {
            "id": str(i),
            "reference": reference,
            "ranking_key": ("connection", reference, color),
            "name": name,
            "stock": stock,
            "price": price,
            "discountPercent": discount,
        }
        for i, (reference, color, name, stock, price, discount) in enumerate(
            [
                ("A", "Azul", "Vestido A", 10, 100, 10),
                ("A", "Rosa", "Vestido A", 6, 120, 20),
                ("B", "Verde", "Calça B", 2, 70, 0),
                ("C", "", "Camisa C", 8, 20, 5),
                ("D", "", "Meia D", 1, 50, 30),
            ]
        )
    ]
    signals = {
        item["ranking_key"]: {
            "weeklyDemand": (1, 2, 0, 1, 0.1)[i],
            "peerDemand": 1,
            "ageDays": (180, 400, None, 20, 450)[i],
            "ageSource": "receipts" if i in (0, 3) else "mixed",
            "receiptCoverage": 0.4,
            "collection": ("Verão", "Verão", "Inverno", "Contínua", "")[i],
        }
        for i, item in enumerate(products)
    }
    config = MerchandisingScore(
        weights=dict(zip(FACTORS, [15, 20, 30, 15, 10, 10])),
        season="summer",
        mapping={"Verão": "summer", "Inverno": "winter", "Contínua": "evergreen"},
        rotationPercent=20,
    )
    result = rank_products(
        products, config, signals, "fixture", now(), ZoneInfo("America/Sao_Paulo")
    )
    assert [(row["ids"][0], row["score"], row["exploration"]) for row in result] == [
        # Values computed by pi-server's rank_products at f79d980.
        ("1", 57.50, False),
        ("4", 39.43, False),
        ("3", 34.35, False),
        ("2", 26.39, False),
        ("0", 53.03, True),
    ]


def test_merchandising_uses_store_erp_signals_and_orders_paged_catalog():
    clock = now()
    since = clock - timedelta(days=5)
    for i, name in ((1, "Alfa"), (2, "Zulu")):
        ingest(
            "products",
            [
                product(
                    i,
                    descricao=name,
                    permiteVenda=True,
                    codigoReferenciaBase=name,
                    preco=100,
                )
            ],
        )
    ingest(
        "inventory_current",
        [
            balance(produto={"id": 1}, saldoAtual=20),
            balance(produto={"id": 2}, saldoAtual=4),
        ],
    )
    refresh_inventory()
    items = [{"produto": {"id": 2}, "quantidade": 40}]
    ingest(
        "sales_orders",
        [
            order(11, data=since.isoformat(), itens=items),
            order(12, data=since.isoformat(), itens=items, cancelado=True),
        ],
    )
    ingest(
        "outbound_movements",
        [
            {
                "id": 13,
                "idPedido": 11,
                "entidade": {"id": 1},
                "data": since.isoformat(),
                "mercadorias": [{"produto": {"id": 2}, "quantidade": 10}],
            }
        ],
    )
    ingest(
        "inbound_movements",
        [
            {
                "id": 14,
                "entidade": {"id": 1},
                "data": (clock - timedelta(days=2)).isoformat(),
                "tipoEntrada": "DEVOLUCAO_VENDA",
                "itensDisponiveis": [{"produto": {"id": 2}, "quantidade": 2}],
            },
            {
                "id": 15,
                "entidade": {"id": 1},
                "data": (clock - timedelta(days=14)).isoformat(),
                "itensDisponiveis": [{"produto": {"id": 2}, "quantidade": 10}],
            },
        ],
    )
    with Session() as db:
        ranking_key = ("conn-a", "Zulu", "")
        signals = ranking_signals(
            [
                {
                    "id": "zulu",
                    "ranking_key": ranking_key,
                    "external_key": ("conn-a", "2"),
                    "variant_name": "Zulu",
                    "stock": 4,
                    "created_at": clock - timedelta(days=100),
                }
            ],
            clock,
            db=db,
            store=db.get(Store, "a"),
        )
    signal = signals[ranking_key]
    assert signal["sales90"] == 8
    assert signal["ageDays"] == 8
    assert signal["ageSource"] == "receipts"

    store = "/api/v1/stores/a"
    public = "/api/v1/public/stores/a"
    profile = {
        "name": "Demanda",
        "config": {"algorithm": "pi-merchandising-v1", "weights": weights(demand=100)},
    }

    def references(page=1, **params):
        response = client.get(public, params={"page": page, "limit": 1, **params})
        assert response.status_code == 200, response.text
        return [item["reference"] for item in response.json()["products"]]

    assert references() == ["Alfa"]
    invalid = {
        **profile,
        "config": {**profile["config"], "parameters": {"ageFullDays": 90}},
    }
    path = store + "/policies/ranking_profile/demand"
    assert client.put(path, headers=HEAD, json=invalid).status_code == 422
    assert client.put(path, headers=HEAD, json=profile).status_code == 200
    assert (
        client.patch(
            store + "/storefront/display",
            headers=HEAD,
            json={
                "default_sort": "merchandising",
                "default_profile_id": "demand",
            },
        ).status_code
        == 200
    )
    assert references() == ["Zulu"]
    assert references(2) == ["Alfa"]
    assert references(q="Alfa") == ["Alfa"]
    assert references(sort="name") == ["Alfa"]
