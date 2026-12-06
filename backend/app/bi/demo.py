"""Explicit synthetic review data; never a fallback for a live store."""

import os
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from ..db import Connection, Record, now
from ..erp_models import FinanceEntry, SyncStream
from ..integrations.storage import persist_page
from ..integrations.varejonline import resource_for


def seed(db, tenant, store, subject):
    if (
        os.environ.get("FQ_ENV") != "preview"
        or os.environ.get("ALLOW_DEMO_AUTH") != "false"
    ):
        raise RuntimeError("Synthetic BI data is restricted to authenticated previews")
    key = f"bi-demo-{store}"
    if db.get(Connection, key):
        return
    connection = Connection(
        id=key,
        tenant_id=tenant,
        store_id=store,
        branch_id="1",
        status="synthetic",
        paused=True,
        config={
            "source": {"branch_name": "Demonstração — dados fictícios"},
            "synthetic": True,
            "resources": [],
        },
    )
    db.add(connection)
    db.flush()

    def ingest(resource, payload):
        _, errors = persist_page(db, connection, resource_for(resource), payload)
        if errors:
            raise ValueError("Invalid synthetic BI fixture")

    products = [
        {
            "id": i,
            "descricao": name,
            "ativo": True,
            "unidade": unit,
            "preco": str(20 + i * 15),
            "custoReferencial": str(8 + i * 5),
            "categorias": [{"nivel": "Categoria", "nome": category}],
        }
        for i, (name, unit, category) in enumerate(
            [
                ("Garrafa térmica", "UN", "Utilidades"),
                ("Café em grãos", "KG", "Alimentos"),
                ("Caderno", "UN", "Papelaria"),
                ("Consultoria", "H", "Serviços"),
            ],
            1,
        )
    ]
    ingest("products", products)
    ingest(
        "parties",
        [
            {
                "id": i,
                "nome": f"Cliente fictício {i:02}",
                "classes": ["CLIENTE"],
                "autorizaReceberWhatsapp": i % 3 != 0,
            }
            for i in range(1, 25)
        ],
    )
    ingest(
        "sellers",
        [
            {"id": i, "nome": f"Representante fictício {i}", "ativo": True}
            for i in (1, 2)
        ],
    )
    today = date.today()
    orders = []
    for n in range(168):
        day = today - timedelta(days=n)
        for j in range(1, 3):
            product = (n + j) % 4 + 1
            qty = Decimal("0.5") if product == 2 else Decimal(2)
            gross = qty * Decimal(20 + product * 15)
            advance = Decimal(10) if n % 17 == 0 else Decimal(0)
            orders.append(
                {
                    "id": n * 2 + j,
                    "data": day.strftime("%d/%m/%Y"),
                    "horario": f"{10 + j * 3}:30:00",
                    "entidade": {"id": 1},
                    "cliente": {"id": (n * 3 + j) % 24 + 1},
                    "representante": {"id": j},
                    "valorTotal": str(gross),
                    "valorLiquido": str(gross),
                    "composicaoPagamento": {"valorAdiantamento": str(advance)},
                    "itens": [
                        {
                            "produto": {"id": product},
                            "quantidade": str(qty),
                            "valorTotal": str(gross),
                            "valorDesconto": "0",
                            "valorCusto": str(qty * Decimal(8 + product * 5)),
                        }
                    ],
                }
            )
    ingest("sales_orders", orders)
    ingest(
        "inventory_current",
        [
            {
                "produto": {"id": i},
                "entidade": {"id": 1},
                "saldoAtual": 0 if i == 3 else 35 + i * 4,
                "quantidadeReservada": 0,
                "estoqueMinimo": 5,
                "quantidadeEstoqueTransito": 10,
            }
            for i in range(1, 5)
        ],
    )
    for resource in ("receivables", "payables"):
        ingest(
            resource,
            [
                {
                    "id": i,
                    "entidade": {"id": 1},
                    "valor": str(200 + i * 35),
                    "baixada": False,
                    "terceiro": {"id": i % 24 + 1},
                    "dataEmissao": (today - timedelta(days=30)).strftime("%d/%m/%Y"),
                    "dataVencimento": (today + timedelta(days=i * 3 - 15)).strftime(
                        "%d/%m/%Y"
                    ),
                    "composicaoValorBaixado": {"saldoDevedor": str(200 + i * 35)},
                }
                for i in range(1, 16)
            ],
        )
    for resource in ("purchase_orders", "inbound_movements"):
        ingest(
            resource,
            [
                {
                    "id": i,
                    "entidade": {"id": 1},
                    "data": (today - timedelta(days=i * 3)).strftime("%d/%m/%Y"),
                    "fornecedor": {"id": 24},
                    "valorTotal": "450",
                    "itens": [
                        {
                            "produto": {"id": 1},
                            "quantidade": "10",
                            "valorTotal": "450",
                            "valorDesconto": "0",
                        }
                    ],
                }
                for i in range(1, 7)
            ],
        )
    for resource in (
        "products",
        "parties",
        "sellers",
        "sales_orders",
        "inventory_current",
        "inventory_history",
        "inbound_movements",
        "purchase_orders",
        "receivables",
        "payables",
    ):
        stream = db.scalar(
            select(SyncStream).where(
                SyncStream.connection_id == key, SyncStream.resource == resource
            )
        )
        if not stream:
            stream = SyncStream(
                tenant_id=tenant, store_id=store, connection_id=key, resource=resource
            )
            db.add(stream)
        stream.status = "completed"
        stream.last_success_at = now()
        stream.next_poll_at = now() + timedelta(days=365)
    db.add(
        Record(
            tenant_id=tenant,
            store_id=store,
            kind="erp_identity_link",
            source_id=f"{key}:sellers:1",
            data={
                "connection_id": key,
                "resource": "sellers",
                "external_id": "1",
                "subject": subject,
            },
        )
    )
    if not db.scalar(
        select(Record).where(
            Record.store_id == store,
            Record.tenant_id == tenant,
            Record.kind == "target",
            Record.source_id == today.strftime("%Y-%m"),
        )
    ):
        db.add(
            Record(
                tenant_id=tenant,
                store_id=store,
                kind="target",
                source_id=today.strftime("%Y-%m"),
                data={"amount": "15000"},
            )
        )
    for n in range(30):
        db.add(
            FinanceEntry(
                tenant_id=tenant,
                store_id=store,
                entry_type="bank_transaction",
                direction="incoming" if n % 3 else "outgoing",
                currency="BRL",
                amount=Decimal(150 + n * 11),
                business_date=today - timedelta(days=n),
                description="Movimento fictício para demonstração",
                status="reconciled",
                external_reference=f"demo-{n}",
                attributes={"account_id": "conta-ficticia"},
            )
        )
