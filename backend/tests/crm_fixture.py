"""Synthetic records shared by the CRM API and browser suites."""

from datetime import timedelta
from zoneinfo import ZoneInfo
from sqlalchemy import text

from app.crm_models import Channel, Conversation
from app.db import Connection, Event, Membership, Record, Store, Tenant, engine, now
from app.integrations.client import encrypt_credentials
from app.integrations.mapping import stable_id
from app.integrations.storage import persist_page
from app.integrations.varejonline import RESOURCES

USERS = {
    "gestora": "d2e1a655-7d6c-4c59-a378-643ba28d23d1",
    "vendedora": "d2e1a655-7d6c-4c59-a378-643ba28d23d2",
    "outra": "d2e1a655-7d6c-4c59-a378-643ba28d23d3",
    "externa": "d2e1a655-7d6c-4c59-a378-643ba28d23d4",
    "gerente": "d2e1a655-7d6c-4c59-a378-643ba28d23d5",
}
STORE = "crm-centro"
TENANT = "crm-tenant"
CONNECTION = "crm-varejo"
CUSTOMER = stable_id(CONNECTION, "parties", "1")
OTHER = stable_id(CONNECTION, "parties", "2")
PHONE = "12025550123"
SYNTHETIC_CPF = "12345678909"
BASE = f"/api/v1/stores/{STORE}/crm"


from catalog_fixture import PROFILE


def seed(db, *, channels=False):
    assert engine.url.database.endswith("_test")
    db.add_all(
        [
            Tenant(id=TENANT, name="Rede CRM QA"),
            Tenant(id="crm-external", name="Outra rede"),
        ]
    )
    db.flush()
    db.add_all(
        [
            Store(
                id=STORE,
                slug=STORE,
                tenant_id=TENANT,
                name="Loja Centro CRM",
                settings={
                    "crm_contact_policy": {
                        "start_hour": 0,
                        "end_hour": 24,
                        "work_days": list(range(7)),
                    },
                    "crm_drafts_enabled": True,
                    "catalog_behavior": {
                        key: PROFILE["behavior"][key]
                        for key in ("customer_traits", "recommendation_fields", "customer_preferences")
                    },
                },
            ),
            Store(
                id="crm-west", slug="crm-west", tenant_id=TENANT, name="Loja Oeste CRM"
            ),
            Store(
                id="crm-external",
                slug="crm-external",
                tenant_id="crm-external",
                name="Loja Externa",
            ),
        ]
    )
    db.flush()
    db.add_all(
        [
            Membership(
                subject=USERS["gestora"],
                tenant_id=TENANT,
                store_id=None,
                name="Gestora CRM",
                role="owner",
            ),
            Membership(
                subject=USERS["vendedora"],
                tenant_id=TENANT,
                store_id=STORE,
                name="Vendedora CRM",
                role="salesperson",
            ),
            Membership(
                subject=USERS["gerente"],
                tenant_id=TENANT,
                store_id=STORE,
                name="Gerente CRM",
                role="manager",
            ),
            Membership(
                subject=USERS["outra"],
                tenant_id=TENANT,
                store_id=STORE,
                name="Outra vendedora",
                role="salesperson",
            ),
            Membership(
                subject=USERS["externa"],
                tenant_id="crm-external",
                store_id=None,
                name="Titular externa",
                role="owner",
            ),
        ]
    )
    connection = Connection(
        id=CONNECTION,
        tenant_id=TENANT,
        store_id=STORE,
        branch_id="40",
        status="connected",
        provider="varejonline",
        last_sync=now(),
    )
    db.add(connection)
    db.flush()

    def ingest(resource, data):
        return persist_page(db, connection, RESOURCES[resource], data)

    ingest(
        "parties",
        [
            {
                "id": 1,
                "nome": "Cliente Sintética",
                "documento": SYNTHETIC_CPF,
                "ativo": True,
                "autorizaReceberWhatsapp": True,
                "telefones": [{"ddi": "1", "ddd": "202", "numero": "5550123"}],
            },
            {
                "id": 2,
                "nome": "Cliente Sintética",
                "ativo": True,
                "autorizaReceberWhatsapp": True,
                "telefones": [{"ddi": "1", "ddd": "202", "numero": "5550124"}],
            },
            {"id": 3, "nome": "DIVERSOS", "ativo": True},
            {
                "id": 4,
                "nome": "Cliente sem consentimento",
                "ativo": True,
                "telefones": [{"ddi": "1", "ddd": "202", "numero": "5550125"}],
            },
        ],
    )
    ingest(
        "sellers",
        [
            {"id": 9, "nome": "Vendedora CRM", "ativo": True},
            {"id": 10, "nome": "Outra vendedora", "ativo": True},
        ],
    )
    for seller, subject in (("9", USERS["vendedora"]), ("10", USERS["outra"])):
        db.add(
            Record(
                tenant_id=TENANT,
                store_id=STORE,
                kind="erp_identity_link",
                source_id=f"{CONNECTION}:sellers:{seller}",
                data={
                    "subject": subject,
                    "resource": "sellers",
                    "connection_id": CONNECTION,
                    "external_id": seller,
                },
            )
        )
    today = now().astimezone(ZoneInfo("America/Sao_Paulo")).date()

    def order(id, party, seller, days, total, **extra):
        return {
            "id": id,
            "cliente": {"id": party},
            "representante": {"id": seller},
            "entidade": {"id": 40},
            "data": (today - timedelta(days=days)).strftime("%d/%m/%Y"),
            "valorTotal": str(total),
            **extra,
        }

    ingest("products", [{"id": 610, "nome": "Camiseta de teste", "ativo": True}])
    ingest(
        "sales_orders",
        [
            order(101, 1, 9, 75, 100),
            order(
                102,
                1,
                9,
                35,
                80,
                itens=[
                    {
                        "produto": {"id": 610},
                        "descricao": "Camiseta de teste",
                        "quantidade": 2,
                        "valorTotal": "80",
                        "valorDesconto": "20",
                    }
                ],
            ),
            order(103, 1, 9, 35, 20),
            order(104, 1, 10, 1, 999, cancelado=True),
            order(106, 2, 10, 80, 75),
            order(107, 3, 9, 72, 500),
            order(108, 4, 9, 80, 50),
        ],
    )
    ingest(
        "sales_returns",
        [order(201, 1, 9, 20, 30, idPedido=102, tipoDevolucao="ONLINE")],
    )
    from app.erp_models import Product

    product = db.get(Product, stable_id(CONNECTION, "products", "610"))
    product.variant_attributes = {"TAMANHO": "M"}
    product.classifications = [
        {"scheme": "CATEGORIA", "name": "Camisetas"},
        {"scheme": "ESTILO", "name": "Casual"},
        {"scheme": "ESTAÇÃO", "name": "Verão"},
    ]
    db.flush()
    if channels:
        for provider, account, remote in (
            ("meta", "1234567", "74477"),
            ("waha", "waha", "fq_" + "1" * 32),
        ):
            db.add(
                Channel(
                    id=f"crm-{provider}",
                    tenant_id=TENANT,
                    store_id=STORE,
                    provider=provider,
                    remote_id=remote,
                    account_id=account,
                    status="connected",
                    credentials=encrypt_credentials(
                        {"token": "fixture", "secret": "fixture"}
                    ),
                    settings={
                        "billing_timezone": "America/Sao_Paulo",
                        "billing_currency": "BRL",
                        "billing_owner": "tenant",
                        "rate_tier": {"service": "standard"},
                        "synthetic": True,
                    },
                )
            )
        db.flush()
        db.add(
            Conversation(
                id="crm-conversation",
                tenant_id=TENANT,
                store_id=STORE,
                channel_id="crm-meta",
                recipient=PHONE,
                phone=PHONE,
                customer_id=CUSTOMER,
                assignee=USERS["vendedora"],
                last_inbound=now() - timedelta(minutes=5),
            )
        )
    db.flush()


def add_activity(db, count=30):
    for offset in range(count):
        db.add(
            Event(
                tenant_id=TENANT,
                store_id=STORE,
                subject=USERS["vendedora"],
                kind="crm.action_completed",
                data={"customer_id": f"fixture-{offset}"},
                created_at=now() - timedelta(days=2 + offset % 7),
            )
        )


def add_paging_records(db, *, customers=125, orders=275, threads=115, messages=115):
    """Create histories larger than each public page with tied timestamps."""
    sql = [
        """INSERT INTO erp_source_records
            (id,tenant_id,store_id,connection_id,resource,external_id,payload,payload_hash,observed_at,schema_version,mapping_version)
            SELECT 'paging-p-'||i,:tenant,:store,:source,'parties','paging-'||i,'{}','fixture',now(),1,1
            FROM generate_series(1,:customers) i""",
        """INSERT INTO erp_parties
            (id,tenant_id,store_id,connection_id,name,roles,attributes,"references",updated_at)
            SELECT 'paging-p-'||i,:tenant,:store,:source,'Carteira Série '||lpad(i::text,4,'0'),
                   '["cliente"]','{}','{}',now() FROM generate_series(1,:customers) i""",
        """INSERT INTO records (id,tenant_id,store_id,kind,source_id,data,updated_at)
            SELECT 'paging-owner-'||i,:tenant,:store,'crm_assignment',:source||':'||'paging-'||i,
                   json_build_object('subject', CASE WHEN i%2=1 THEN cast(:seller as text) ELSE cast(:other as text) END),now()
            FROM generate_series(1,:customers) i""",
        """INSERT INTO erp_source_records
            (id,tenant_id,store_id,connection_id,resource,external_id,payload,payload_hash,observed_at,schema_version,mapping_version)
            SELECT 'paging-d-'||i,:tenant,:store,:source,'sales_orders','paging-d-'||i,'{}','fixture',now(),1,1
            FROM generate_series(1,:orders) i""",
        """INSERT INTO erp_documents
            (id,tenant_id,store_id,connection_id,kind,direction,status,currency,total,party_external_id,business_date,attributes,"references",updated_at)
            SELECT 'paging-d-'||i,:tenant,:store,:source,'sales_order','outbound','confirmed','BRL',1,
                   CASE WHEN i<=:customers THEN 'paging-'||i ELSE '1' END,
                   date(now() AT TIME ZONE 'America/Sao_Paulo')-(61+i%11), '{}','{}',now()
            FROM generate_series(1,:orders) i""",
        """INSERT INTO crm_conversations
            (id,tenant_id,store_id,channel_id,recipient,customer_id,assignee,last_at)
            SELECT 'paging-c-'||lpad(i::text,5,'0'),:tenant,:store,'crm-meta','paging-recipient-'||i,
                   'paging-p-'||(1+(i-1)%:customers), :seller, now()-interval '30 days'
            FROM generate_series(1,:threads) i""",
        """INSERT INTO crm_messages
            (id,tenant_id,store_id,channel_id,conversation_id,direction,intent,status,body,details,created_at)
            SELECT 'paging-m-'||lpad(i::text,5,'0'),:tenant,:store,'crm-meta','crm-conversation',
                   'inbound','inbound','received','Registro sintético '||i,'{}',now()-interval '30 days'
            FROM generate_series(1,:messages) i""",
    ]
    for statement in sql:
        db.execute(
            text(statement),
            dict(
                tenant=TENANT,
                store=STORE,
                source=CONNECTION,
                seller=USERS["vendedora"],
                other=USERS["outra"],
                customers=customers,
                orders=orders,
                threads=threads,
                messages=messages,
            ),
        )
