"""Synthetic workforce, storefront and receiving data for the disposable browser stack."""

import json
import sys
from pathlib import Path
from uuid import UUID


PEOPLE = [
    ("manager", "Marina", "Gerente", "manager"),
    ("ana", "Ana", "Silva", "salesperson"),
    ("diego", "Diego", "Santos", "salesperson"),
]
PURCHASE_PEOPLE = [
    ("owner", "Olívia", "Proprietária", "owner"),
    ("compras", "Caio", "Compras", "procurement"),
    ("operacoes", "Otávia", "Operações", "operations"),
]
ACCOUNTS = PEOPLE + PURCHASE_PEOPLE
STORES = {
    "coverage": "Loja Cobertura",
    "schedule": "Loja Escala",
    "absence": "Loja Ausências",
    "employment": "Loja Vínculos",
    "attendance": "Loja Presença",
    "collector": "Loja Terminal",
    "blended": "Loja Terminal e Fila",
    "restricted": "Loja Restrita",
    "external": "Loja de Outra Empresa",
    "disabled": "Loja Sem Escalas",
}


def subject(index):
    return str(UUID(int=index + 1))


def realm(origin):
    data = json.loads(Path("infra/realm.json").read_text())
    client = data["clients"][0]
    client["redirectUris"] = [origin + "/auth/callback"]
    client["webOrigins"] = [origin]
    client["attributes"]["post.logout.redirect.uris"] = origin
    data["users"] = [
        {
            "id": subject(index),
            "username": username,
            "firstName": first,
            "lastName": last,
            "email": f"{username}@workforce.example.test",
            "emailVerified": True,
            "enabled": True,
            "credentials": [
                {"type": "password", "value": "workforce-test-only", "temporary": False}
            ],
        }
        for index, (username, first, last, _) in enumerate(ACCOUNTS)
    ]
    return data


def seed_seasonal(db):
    from app.db import Connection, Membership, Store, Tenant
    from app.integrations.storage import persist_page
    from app.integrations.varejonline import resource_for

    store = "compras-e2e"
    db.add(Tenant(id=store, name="Compras QA", modules=["catalog", "shifts"]))
    db.flush()
    profile = json.loads(Path("backend/migrations/profiles/0022_catalog_profiles.json").read_text())["milon"]
    db.add(Store(id=store, tenant_id=store, slug=store, name="Compras QA", settings={
        "catalog_behavior": {"seasonal": profile["behavior"]["seasonal"]},
    }))
    db.flush()
    for index, (_, first, last, role) in enumerate(ACCOUNTS):
        db.add(Membership(
            subject=subject(index), name=f"{first} {last}", role=role,
            tenant_id=store, store_id=store,
        ))
    source = Connection(
        id=store,
        tenant_id=store,
        store_id=store,
        branch_id="1",
        status="fixture",
        paused=True,
        config={"fixture": {"end": "2026-08-14"}},
    )
    db.add(source)
    db.flush()
    products = [
        {
            "id": id,
            "codigoInterno": sku,
            "descricao": name,
            "codigoReferenciaBase": "SERENO",
            "ativo": True,
            "permiteVenda": True,
            "mercadoriaBase": False,
            "unidade": "PC",
            "preco": 90,
            "categorias": [
                {"nivel": "GRUPO", "nome": "800 - VESTIDO"},
                {"nivel": "GÊNERO", "nome": "FEMININO"},
                {"nivel": "COLEÇÃO", "nome": season},
            ],
            "valorAtributos": [{"nome": "TAMANHO", "valor": "6"}],
        }
        for id, sku, name, season in (
            (1, "SERENO-ANTIGO", "Vestido Sereno anterior", "MI25"),
            (2, "00026", "Vestido Sereno novo", "MI26"),
        )
    ]
    sales = [
        {
            "id": index,
            "data": day,
            "entidade": {"id": 1},
            "cliente": {"id": 1},
            "valorTotal": 320,
            "itens": [
                {
                    "produto": {"id": 1},
                    "unidade": "PC",
                    "quantidade": 4,
                    "valorTotal": 400,
                    "valorDesconto": 80,
                },
            ],
        }
        for index, day in enumerate(
            ["05-01-2024", "10-08-2025", *[f"{day:02}-09-2025" for day in range(1, 6)]],
            1,
        )
    ]
    for resource, records in {
        "products": products,
        "sales_orders": sales,
        "parties": [{"id": 1, "nome": "Cliente QA"}],
        "inventory_history": [
            {
                "id": "stock-a",
                "produto": {"id": 1},
                "entidade": {"id": 1},
                "data": "2026-08-15",
                "quantidade": 10,
            }
        ],
    }.items():
        _, errors = persist_page(db, source, resource_for(resource), records)
        if errors:
            raise ValueError(f"Invalid seasonal fixture: {resource}")


def seed_storefront(db, store="vitrine-e2e", *, analytics=False, feedback=False):
    from datetime import timedelta
    from hashlib import sha256
    from io import BytesIO

    from PIL import Image
    from sqlalchemy import select

    from app.db import (
        Connection,
        Membership,
        Record,
        Store,
        StorefrontBrandImage,
        StorefrontBrandMedia,
        Tenant,
        now,
    )
    from app.erp_models import SyncStream
    from app.integrations.storage import persist_page
    from app.integrations.varejonline import resource_for

    reference = "FEEDBACK-42" if feedback else "FLORA-42"
    name = ("Vitrine Atividade QA" if analytics else "Vitrine Preferências QA" if feedback else "Vitrine QA")
    db.add(Tenant(id=store, name=name, modules=["catalog"]))
    db.flush()
    db.add(
        Store(
            id=store,
            tenant_id=store,
            slug=store,
            name=name,
            storefront_brand_id="milon",
            settings={"whatsapp": "11987654321"},
        )
    )
    db.flush()
    db.add(
        Membership(
            subject=subject(0),
            name="Marina Gerente",
            role="manager",
            tenant_id=store,
            store_id=store,
        )
    )
    connection = Connection(
        id=store, tenant_id=store, store_id=store, branch_id="1", status="connected"
    )
    db.add(connection)
    db.flush()

    variants = [(1, "6", 1, 129.90), (2, "8", 2, 139.90), (3, "8", 7, 109.90)]
    if feedback:
        variants.append((4, "8", 70, 69.90))
    if analytics:
        variants += [(product, "8", 8, 79.90) for product in range(4, 20)]
    payloads = {
        "products": [
            {
                "id": product,
                "descricao": (
                    ("Vestido Jeans Flora" if feedback else "Vestido Flora") if product < 3 else "Bermuda Rio" if product == 3
                    else f"Produto de teste {product:02}"
                ),
                "ativo": True,
                "permiteVenda": True,
                "codigoReferenciaBase": reference if product < 3 else "RIO-12" if product == 3 else f"TESTE-{product:02}",
                "dataCriacao": (
                    now() - timedelta(days=400 if product < 3 else 5)
                ).isoformat(),
                "categorias": [
                    {
                        "nivel": "CATEGORIA",
                        "nome": "10 - Vestidos" if product < 3 else "20 - Bermudas",
                    },
                    {"nivel": "GRUPO", "nome": "VESTIDOS" if product < 3 else "BERMUDAS"},
                    {
                        "nivel": "GENERO",
                        "nome": "Feminino" if product < 3 else "Masculino",
                    },
                    {"nivel": "MARCA", "nome": "Milon"},
                ],
                "valorAtributos": [
                    {"nome": "TAMANHO", "valor": size},
                    {"nome": "COR", "valor": "Rosa"},
                ],
            }
            for product, size, _, _ in variants
        ],
        "inventory_current": [
            {"produto": {"id": product}, "entidade": {"id": 1}, "saldoAtual": stock}
            for product, _, stock, _ in variants
        ],
        "price_lists": [
            {
                "id": 1,
                "nome": "Varejo",
                "ativo": True,
                "disponivel": True,
                "permanente": True,
            }
        ],
        "prices:1": [
            {"produto": {"id": product}, "preco": price, "ativo": True}
            for product, _, _, price in variants
        ],
    }
    for resource, payload in payloads.items():
        persist_page(db, connection, resource_for(resource), payload)
        stream = db.scalar(
            select(SyncStream).where(
                SyncStream.connection_id == store, SyncStream.resource == resource
            )
        )
        if stream is None:
            stream = SyncStream(
                tenant_id=store, store_id=store, connection_id=store, resource=resource
            )
            db.add(stream)
        stream.last_success_at = now()
    for record in db.scalars(
        select(Record).where(Record.store_id == store, Record.kind == "product")
    ):
        record.data = {**record.data, "description": "Vestido de algodão com bolsos."}

    if analytics:
        return  # Reuse the synthetic shared brand gallery seeded by the baseline storefront.

    images = []
    for color in (("violet", "tomato", "plum") if feedback else ("pink", "salmon")):
        buffer = BytesIO()
        Image.new("RGB", (240, 320), color).save(buffer, format="WEBP")
        image = buffer.getvalue()
        digest = sha256(image).hexdigest()
        db.add(
            StorefrontBrandImage(
                brand_id="milon", digest=digest, content=image, subject="e2e"
            )
        )
        images.append(f"/api/v1/public/brands/milon/images/{digest}.webp")
    db.add(
        StorefrontBrandMedia(
            brand_id="milon",
            reference=reference,
            selector_key=sha256(b"{}").hexdigest(),
            data={
                "approved": True,
                "images": images,
                "videos": [] if feedback else ["https://media.example.test/flora.mp4"],
                **({"photo_roles": dict(zip(images, ("part", "model", "complete")))} if feedback else {}),
            },
            subject="e2e",
        )
    )

    if not feedback:
        db.add(StorefrontBrandMedia(
            brand_id="milon", reference="RIO-12", selector_key=sha256(b"{}").hexdigest(),
            data={"approved": True, "images": [images[0]]}, subject="e2e",
        ))


def seed_gifts(db):
    from app.db import Record, Store, Tenant

    store = "presentes-e2e"
    field = "variant:EMBALAGEM"
    db.add(Tenant(id=store, name="Presentes QA", modules=["catalog"]))
    db.flush()
    db.add(Store(id=store, slug=store, tenant_id=store, name="Presentes QA", settings={
        "catalog_behavior": {
            "presentation": {
                "secondary_filters": ["category", field],
                "multi_select": [field],
                "filter_groups": {field: [
                    {"label": "Papelaria", "values": ["Papel"]},
                    {"label": "Caixas de madeira", "values": ["Madeira"]},
                ]},
                "remembered_filter": field,
                "retention_months": 3,
            },
        }
    }))
    db.flush()
    for id_, name, category, packaging in (
        ("gifts-card", "Cartão floral", "Cartões", "Papel"),
        ("gifts-kit", "Kit de chá", "Kits", "Papel"),
        ("gifts-box", "Caixa para presente", "Caixas", "Madeira"),
    ):
        db.add(Record(
            id=id_, source_id=id_, tenant_id=store, store_id=store, kind="product",
            data={"name": name, "category": category, "stock": 4, "variant_attributes": {"EMBALAGEM": packaging}},
        ))


def seed_purchase_stores(db):
    from app.db import Membership, Store, Tenant

    for store, name, tenant, roles in (
        ("compras-filial-e2e", "Filial Compras QA", "compras-e2e", {"owner"}),
        ("compras-sem-catalogo-e2e", "Loja sem Catálogo", "sem-catalogo-e2e",
         {"owner", "manager", "salesperson"}),
    ):
        if tenant != "compras-e2e":
            db.add(Tenant(id=tenant, name=name, modules=[]))
            db.flush()
        db.add(Store(id=store, tenant_id=tenant, slug=store, name=name))
        db.flush()
        for index, (_, first, last, role) in enumerate(ACCOUNTS):
            if role in roles:
                db.add(Membership(
                    subject=subject(index), name=f"{first} {last}", role=role,
                    tenant_id=tenant, store_id=store,
                ))


def seed_storefront_consultation(db):
    from app.db import Record, Store

    store = "consulta-atividade-e2e"
    tenant = "vitrine-atividade-e2e"
    db.add(Store(id=store, tenant_id=tenant, slug=store, name="Vitrine Consulta QA", settings={
        "whatsapp": "11987654321",
    }))
    db.flush()
    db.add(Record(id="consulta-sku", tenant_id=tenant, store_id=store, kind="product", source_id="qa:consulta",
                  data={"name": "Camisa Consulta", "stock": 3, "category": "Camisas"}))


def seed_receiving(db):
    from app.db import Connection, Membership, Store, Tenant
    from app.integrations.storage import persist_page
    from app.integrations.varejonline import resource_for

    root = Path(__file__).resolve().parents[2]
    fixtures = json.loads(
        (root / "backend/tests/fixtures/reconciliation/varejonline.json").read_text()
    )
    for store, name, user, role, permissions in (
        ("receiving-e2e", "Recebimento QA", 0, "manager", ["receiving:terms"]),
        ("receiving-sheet-e2e", "Recebimento Planilha QA", 5, "operations", []),
    ):
        db.add(Tenant(id=store, name=store, modules=["catalog"]))
        db.flush()
        db.add(Store(id=store, tenant_id=store, slug=store, name=name))
        db.flush()
        db.add(
            Membership(
                subject=subject(user),
                name=f"{ACCOUNTS[user][1]} {ACCOUNTS[user][2]}",
                role=role,
                tenant_id=store,
                store_id=store,
                permissions=permissions,
            )
        )
        connection = Connection(
            id=store,
            tenant_id=store,
            store_id=store,
            branch_id="1",
            status="connected",
        )
        db.add(connection)
        db.flush()
        for resource, payload in fixtures.items():
            if store == "receiving-sheet-e2e" and resource in (
                "goods_invoices",
                "inbound_movements",
            ):
                continue
            persist_page(db, connection, resource_for(resource), payload)


def seed():
    from app.db import Membership, Session, Store, Tenant, engine

    if (
        engine.url.host != "127.0.0.1"
        or engine.url.database != "franquiliza_workforce_test"
    ):
        raise RuntimeError(
            "Workforce fixtures require the dedicated local test database"
        )
    with Session.begin() as db:
        seed_seasonal(db)
        for store, name in STORES.items():
            tenant = "e2e-attendance" if store == "restricted" else f"e2e-{store}"
            if store != "restricted":
                db.add(
                    Tenant(
                        id=tenant,
                        name=name,
                        modules={"disabled": [], "blended": ["shifts", "queue"]}.get(
                            store, ["shifts"]
                        ),
                    )
                )
                db.flush()
            settings = (
                {"queue": {"in_attendance_terminal": True}}
                if store == "blended"
                else {}
            )
            db.add(
                Store(
                    id=store, tenant_id=tenant, slug=store, name=name, settings=settings
                )
            )
            db.flush()
            for index, (username, first, last, role) in enumerate(PEOPLE):
                if store in {"external", "restricted"} and username != "manager":
                    continue
                db.add(
                    Membership(
                        subject=subject(index),
                        name=f"{first} {last}",
                        role=role,
                        tenant_id=tenant,
                        store_id=store,
                    )
                )

        seed_storefront(db)
        seed_storefront(db, "vitrine-atividade-e2e", analytics=True)
        seed_storefront(db, "vitrine-preferencias-e2e", feedback=True)
        seed_storefront_consultation(db)
        seed_gifts(db)
        seed_purchase_stores(db)
        seed_receiving(db)


if __name__ == "__main__":
    if sys.argv[1] == "realm":
        print(json.dumps(realm(sys.argv[2])))
    elif sys.argv[1] == "seed":
        seed()
    else:
        raise SystemExit("Expected realm or seed")
