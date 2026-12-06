"""Synthetic CRM latency regression, run against a migrated disposable database."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from time import perf_counter
import sys

from fastapi import Header
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import crm_plan
from app.auth import identity
from app.crm_directory import PHONE_INDEX
from app.crm_models import Channel
from app.db import Connection, Record, Session, Store, engine
from app.main import app
from crm_fixture import CONNECTION, CUSTOMER, OTHER, STORE, TENANT, USERS, seed

STAFFED_TIME = datetime.now(timezone.utc).replace(
    hour=15, minute=0, second=0, microsecond=0
)
SCOPES = (
    (TENANT, STORE, CONNECTION, "vendedora", 1_250_000, 34_000, 109_000),
    (TENANT, "crm-west", "perf-west", "gestora", 60_000, 12_000, 30_000),
    (
        "crm-external",
        "crm-external",
        "perf-external",
        "externa",
        60_000,
        12_000,
        30_000,
    ),
)


def seed_scale(db, tenant, store, source, seller, parties, orders, lines):
    db.get(Store, store).settings = {
        "crm_contact_policy": {
            "work_days": list(range(7)),
            "start_hour": 0,
            "end_hour": 24,
        }
    }
    if source != CONNECTION:
        db.add(
            Connection(
                id=source,
                tenant_id=tenant,
                store_id=store,
                branch_id="qa",
                provider="varejonline",
            )
        )
        db.add(
            Channel(
                id=f"{source}-channel",
                tenant_id=tenant,
                store_id=store,
                provider="meta",
                account_id=source,
                remote_id=source,
                status="connected",
                credentials="",
                settings={"synthetic": True},
            )
        )
    db.add(
        Record(
            tenant_id=tenant,
            store_id=store,
            kind="erp_identity_link",
            source_id=f"{source}:sellers:load",
            data={
                "subject": USERS[seller],
                "resource": "sellers",
                "connection_id": source,
                "external_id": "load",
            },
        )
    )
    db.flush()
    args = dict(
        tenant=tenant,
        store=store,
        src=source,
        parties=parties,
        orders=orders,
        lines=lines,
        buyers=orders // 3,
        channel="crm-meta" if source == CONNECTION else f"{source}-channel",
        history="crm-conversation" if source == CONNECTION else f"{source}-thread-1",
        subject=USERS[seller],
        clock=STAFFED_TIME,
    )
    for statement in (
        """INSERT INTO erp_source_records
           (id,tenant_id,store_id,connection_id,resource,external_id,payload,payload_hash,observed_at,schema_version,mapping_version)
           SELECT :src||'-p-'||i,:tenant,:store,:src,'parties','load-'||i,'{}','fixture',now(),1,1
           FROM generate_series(1,:parties) i""",
        """INSERT INTO erp_parties
           (id,tenant_id,store_id,connection_id,name,roles,attributes,"references",updated_at)
           SELECT :src||'-p-'||i,:tenant,:store,:src,'Contato Série '||lpad(i::text,7,'0'),'["cliente"]',
                  jsonb_build_object('phones',jsonb_build_array('+1202'||lpad((1000000+i)::text,7,'0')),
                     'whatsapp_consent',true,'memo',repeat(md5(i::text),8)), '{}',now()
           FROM generate_series(1,:parties) i""",
        """INSERT INTO erp_source_records
           (id,tenant_id,store_id,connection_id,resource,external_id,payload,payload_hash,observed_at,schema_version,mapping_version)
           SELECT :src||'-d-'||i,:tenant,:store,:src,'sales_orders','load-d-'||i,'{}','fixture',now(),1,1
           FROM generate_series(1,:orders) i""",
        """INSERT INTO erp_documents
           (id,tenant_id,store_id,connection_id,kind,direction,status,currency,total,discount,party_external_id,
            business_date,attributes,"references",updated_at)
           SELECT :src||'-d-'||i,:tenant,:store,:src,'sales_order','outbound','confirmed','BRL',100,0,'load-'||(1+i%:buyers),
                  current_date-(5+i%110), '{}','{"seller":{"external_id":"load"}}',now()
           FROM generate_series(1,:orders) i""",
        """INSERT INTO erp_document_lines
           (id,tenant_id,store_id,connection_id,document_id,line_key,quantity,total,discount,attributes,"references")
           SELECT :src||'-l-'||i,:tenant,:store,:src,:src||'-d-'||(1+i%:orders),i::text,1,25,1,'{}','{}'
           FROM generate_series(1,:lines) i""",
        """INSERT INTO crm_conversations (id,tenant_id,store_id,channel_id,recipient,assignee,last_at)
           SELECT :src||'-thread-'||i,:tenant,:store,:channel,:src||'-recipient-'||i,:subject,:clock
           FROM generate_series(1,4000) i""",
        """INSERT INTO crm_messages (id,tenant_id,store_id,channel_id,conversation_id,
            direction,status,intent,body,details,created_at)
           SELECT :src||'-message-'||i,:tenant,:store,:channel,:history,'outbound','sent','reply',
                  'Mensagem de teste',jsonb_build_object('provider','meta','provider_attempt',true),:clock
           FROM generate_series(1,20000) i""",
    ):
        db.execute(text(statement), args)


def prepare():
    # Bulk-load the synthetic cards before building the directory index as a
    # migration on existing data would.
    with Session.begin() as db:
        db.execute(text("DROP INDEX ix_crm_erp_party_phones"))
        seed(db, channels=True)
        db.flush()
        # All bulk rows are generated with matching IDs in this isolated fixture.
        db.execute(text("SET LOCAL session_replication_role=replica"))
        for scope in SCOPES:
            seed_scale(db, *scope)
            print(f"CRM fixture: {scope[1]} seeded", flush=True)
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as db:
        db.execute(text(PHONE_INDEX.format(concurrently="CONCURRENTLY")))
        db.execute(text("ANALYZE"))
        db.execute(text("VACUUM erp_source_records"))
        db.execute(text("VACUUM erp_parties"))


def verify():
    def fixture_identity(authorization: str = Header()):
        return {"sub": USERS[authorization], "name": authorization}

    app.dependency_overrides[identity] = fixture_identity
    crm_plan.now = lambda: STAFFED_TIME
    with TestClient(app) as client:

        def request(case):
            store, who, suffix = case
            started = perf_counter()
            path = (
                suffix
                if suffix.startswith("/")
                else f"/api/v1/stores/{store}/crm/{suffix}"
            )
            response = client.get(path, headers={"Authorization": who})
            elapsed = perf_counter() - started
            advisory = " (missed 5s target)" if elapsed > 5 else ""
            print(
                f"CRM latency: {store} {who} {suffix} {elapsed:.3f}s{advisory}",
                flush=True,
            )
            assert response.status_code == 200, (
                case,
                response.status_code,
                response.text[:240],
            )
            data = response.json()
            if suffix.startswith("plan"):
                own_source = next(spec[2] for spec in SCOPES if spec[1] == store)
                known = {CUSTOMER, OTHER} if store == STORE else set()
                assert any(
                    item["id"].startswith(own_source + "-p-") for item in data["items"]
                )
                assert all(
                    item["id"].startswith(own_source + "-p-") or item["id"] in known
                    for item in data["items"] + data["overflow"]
                ), (case, [(item["id"], item["reason"]) for item in data["items"]])
            if suffix == "customers":
                assert len(data["items"]) == 50
                assert data["total"] >= 4000
            if suffix == "conversations":
                assert len(data["items"]) == 50 and data["more"]
            if suffix == "conversations/crm-conversation":
                assert len(data["messages"]) == 40 and data["more"]
            if suffix == "customers?search=0000200":
                assert [row["id"] for row in data["items"]] == [CONNECTION + "-p-200"]
            if suffix == "customers?search=Contato":
                assert len(data["items"]) == 50 and data["total"] == 34_000 // 3
            if suffix == "customers?search=1200000":
                assert not data["items"] and data["total"] == 0
            if suffix.startswith("/"):
                assert data["attempts_utc"] == {"pending": 40000}
            return data

        for group in (
            [
                (STORE, "gerente", "configuration"),
                (STORE, "vendedora", "configuration"),
                ("crm-external", "externa", "configuration"),
            ],
            [
                (STORE, "gerente", "plan"),
                (STORE, "vendedora", "plan"),
                ("crm-external", "externa", "plan"),
            ],
            [
                (STORE, "gerente", "plan?view=week"),
                (STORE, "vendedora", "plan?view=week"),
                ("crm-west", "gestora", "plan?view=week"),
            ],
            [
                (STORE, "gerente", "customers"),
                (STORE, "vendedora", "customers"),
                ("crm-west", "gestora", "customers"),
            ],
            [
                (STORE, "gerente", "customers?search=0000200"),
                (STORE, "vendedora", f"customers/{CUSTOMER}"),
                (STORE, "vendedora", "conversations"),
                (STORE, "vendedora", "conversations/crm-conversation"),
                (
                    STORE,
                    "gestora",
                    f"/api/v1/tenants/{TENANT}/usage/meta?period={STAFFED_TIME:%Y-%m}",
                ),
            ],
            [
                (STORE, "gerente", "customers?search=Contato"),
                (STORE, "gerente", "customers?search=1200000"),
            ],
        ):
            with ThreadPoolExecutor(max_workers=len(group)) as threads:
                list(threads.map(request, group))


if __name__ == "__main__":
    assert engine.url.database == "franquiliza_crm_latency_test"
    assert engine.url.host == "127.0.0.1"
    {"seed": prepare, "verify": verify}[sys.argv[1]]()
