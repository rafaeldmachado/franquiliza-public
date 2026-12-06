"""Rehearse adoption of a populated legacy schema, then verify non-owner policies."""

import os
import subprocess
import sys
from pathlib import Path
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from catalog_fixture import SEASONAL
from test_operations import data  # noqa: F401
from app.db import Base, Connection, Job, Membership, Record, Session, engine, now
from app.erp_models import Product, SourceRecord, SyncStream


def test_legacy_adoption_repeatable_migration_and_scoped_readonly_core():
    assert engine.url.database.endswith("_test")
    with engine.begin() as db:
        db.execute(
            text("""DROP VIEW IF EXISTS erp_visible_parties, crm_visible_customers, erp_party_sources,
                        erp_visible_streams, erp_shared_stream_checkpoints, erp_visible_products, erp_product_sources, erp_dataset_routes""")
        )
    Base.metadata.drop_all(engine)
    with engine.begin() as db:
        db.execute(text("DROP TABLE IF EXISTS alembic_version"))
    root = Path(__file__).resolve().parents[1]
    config = Config(str(root / "alembic.ini"))
    command.upgrade(config, "0001")
    with engine.begin() as db:
        db.execute(
            text(
                """INSERT INTO tenants(id,name,modules)
                  VALUES ('a','A','["catalog"]'),('b','B','["catalog"]')"""
            )
        )
        db.execute(
            text(
                "INSERT INTO stores(id,tenant_id,name,slug,timezone,settings) VALUES ('a','a','A','loja-demo','America/Sao_Paulo','{}'),('b','b','B','b','America/Sao_Paulo','{}')"
            )
        )
        db.execute(
            text(
                "INSERT INTO records(id,tenant_id,store_id,kind,source_id,data,updated_at) VALUES ('editorial','a','a','product','p',json_build_object('published',true),now())"
            )
        )
        db.execute(text("""
            INSERT INTO records(id,tenant_id,store_id,kind,source_id,data,updated_at)
            VALUES ('legacy-draft','b','b','seasonal_purchase_draft','draft',
                json_build_object('plan',json_build_object('classification_source',CAST(:source AS text))),now())
        """), {"source": SEASONAL["classification_source"]})
        db.execute(
            text(
                "INSERT INTO memberships(id,subject,name,tenant_id,store_id,role,permissions) VALUES ('old-owner','original','Owner','a',NULL,'owner','[]')"
            )
        )
        db.execute(
            text(
                "INSERT INTO connections(id,tenant_id,store_id,provider,branch_id,credentials,paused,status,interval_seconds,checkpoints) VALUES ('legacy','a','a','varejonline','1','',false,'disconnected',180,'{}'),('legacy-b','b','b','varejonline','2','',false,'disconnected',180,'{}')"
            )
        )
        db.execute(
            text(
                "INSERT INTO jobs(id,connection_id,status,attempts,available_at,rows) VALUES ('j1','legacy','pending',0,now(),0),('j2','legacy','pending',0,now(),0)"
            )
        )
    command.upgrade(config, "0010")
    with engine.begin() as db:
        db.execute(text("""
            INSERT INTO bank_balance_feeds (id,tenant_id,store_id,item_id,label,credentials)
            VALUES ('local-feed','a','a','test-local','Banco local','encrypted'),
                   ('foreign-feed','b','b','test-foreign','Banco externo','encrypted')
        """))
    command.upgrade(config, "0011")
    with engine.begin() as db:
        db.execute(text("""
            INSERT INTO memberships
                (id, subject, name, tenant_id, store_id, role, permissions, erp_user_key, active)
            VALUES ('linked-user', 'linked', 'Linked user', 'a', 'a', 'salesperson', '[]', '7', false)
        """))
    command.upgrade(config, "0012")
    confirmed_at = now()
    with Session.begin() as db:
        for key, resource, error in [
            ("no-invoice", "invoice_xml:1", "invoice_xml_unavailable"),
            (
                "no-cancellation",
                "invoice_cancel_xml:2",
                "invoice_cancel_xml_unavailable",
            ),
            ("real-error", "invoice_xml:3", "http_400"),
        ]:
            db.add(
                SyncStream(
                    id=key,
                    tenant_id="a",
                    store_id="a",
                    connection_id="legacy",
                    resource=resource,
                    status="failed",
                    error=error,
                    cycle_started_at=confirmed_at,
                )
            )
            db.add(
                Job(
                    id=key,
                    connection_id="legacy",
                    resource=resource,
                    status="failed",
                    error=error,
                    finished_at=confirmed_at,
                )
            )
    command.upgrade(config, "0015")
    with engine.begin() as db:
        for tenant, connection, field in (
            ("a", "legacy", " edição "),
            ("b", "legacy-b", "tecido"),
        ):
            scope = dict(
                id=f"product-{tenant}", tenant_id=tenant, store_id=tenant, connection_id=connection
            )
            db.execute(
                SourceRecord.__table__.insert().values(
                    **scope,
                    resource="products",
                    external_id="123",
                    payload={},
                    payload_hash="hash",
                )
            )
            db.execute(
                Product.__table__.insert().values(
                    **scope, name="Produto de teste", active=True, variant_attributes={field: "valor"}
                )
            )
    for attempt in range(2):
        migrated = subprocess.run(
            [sys.executable, "-m", "app.migrate"],
            cwd=root,
            env=os.environ,
            capture_output=True,
            text=True,
        )
        assert migrated.returncode == 0, migrated.stderr
        if attempt == 0:
            with engine.begin() as db:
                assert db.scalar(text("SELECT count(*) FROM storefront_catalog_state")) == 2
                db.execute(text("""
                    UPDATE storefront_catalog_state SET published_revision=revision
                    WHERE store_id='a'
                """))
    with Session() as db:
        assert db.get(Record, "editorial").data["published"]
        legacy_member = db.get(Membership, "old-owner")
        assert legacy_member.active and legacy_member.erp_user_key is None
        linked_user = db.get(Membership, "linked-user")
        assert linked_user.erp_user_key == "7" and not linked_user.active
        assert db.get(Connection, "legacy").config == {}
        assert db.get(Job, "j1").resource == "" and db.get(Job, "j2").status == "failed"
        for key in ("no-invoice", "no-cancellation"):
            stream = db.get(SyncStream, key)
            assert stream.status == "completed_without_xml"
            assert stream.error is None and stream.cycle_started_at is None
            assert stream.last_success_at == confirmed_at
            assert db.get(Job, key).status == "failed"
        error = db.get(SyncStream, "real-error")
        assert error.status == "failed" and error.error == "http_400"
    with engine.begin() as db:
        assert db.scalar(text("SELECT version_num FROM alembic_version")) == "0025"
        assert db.scalar(text("""
            SELECT indisvalid FROM pg_index
            WHERE indexrelid = to_regclass('public.ix_erp_source_records_mapping_error')
        """))
        assert db.scalar(text("SELECT 1 FROM pg_extension WHERE extname = 'pg_stat_statements'"))
        assert db.execute(
            text(
                "SELECT theme->>'catalog_style', version FROM storefront_brands WHERE id = 'milon'"
            )
        ).one() == ("editorial", 2)
        assert (
            db.scalar(
                text(
                    "SELECT subject FROM storefront_brand_changes WHERE brand_id = 'milon' AND version = 2"
                )
            )
            == "migration:0008"
        )
        assert (
            db.scalar(text("SELECT storefront_brand_id FROM stores WHERE id='a'"))
            == "milon"
        )
        assert db.execute(text("""
            SELECT catalog_normalization->>'category_source',
                   catalog_behavior->'presentation'->>'remembered_filter'
            FROM storefront_brands WHERE id='milon'
        """)).one() == ("GRUPO", "variant:TAMANHO")
        assert db.scalar(text("""
            SELECT published_revision IS NULL FROM storefront_catalog_state WHERE store_id='b'
        """))
        assert db.scalar(text("""
            SELECT settings->'catalog_behavior'->'seasonal' FROM stores WHERE id='b'
        """)) == SEASONAL
        columns = set(
            db.scalars(
                text(
                    "SELECT column_name FROM information_schema.columns WHERE table_name='erp_products'"
                )
            )
        )
        assert {
            "offering_type",
            "variant_attributes",
            "classifications",
            "tracking_mode",
        } <= columns
        assert not {"color", "size", "collection", "gender"} & columns
        db.execute(
            text(
                "INSERT INTO erp_source_records(id,tenant_id,store_id,connection_id,resource,external_id,payload,payload_hash,observed_at,schema_version,mapping_version) VALUES ('foreign','b','b','legacy-b','products','1','{}','hash',now(),1,1)"
            )
        )
        db.execute(
            text(
                "INSERT INTO erp_bank_accounts(id,tenant_id,provider,label,currency,account_type,attributes) VALUES ('foreign-bank','b','test','Masked bank','BRL','deposit','{}')"
            )
        )
        db.execute(
            text(
                "INSERT INTO erp_webhook_subscriptions(id,tenant_id,store_id,connection_id,event,secret_hash,encrypted_secret,callback_base,status,available_at,attempts) VALUES ('foreign-wh','b','b','legacy-b','PRODUTOS','','','','active',now(),0)"
            )
        )
        db.execute(
            text(
                "INSERT INTO erp_webhook_receipt_counters(subscription_id,tenant_id,store_id,connection_id,outcome,http_status,count,first_received_at,last_received_at) VALUES ('foreign-wh','b','b','legacy-b','invalid_notification',422,7,now(),now())"
            )
        )
        db.execute(
            text("""
            UPDATE connections SET upstream_namespace='verified-synthetic-account'
            WHERE id IN ('legacy', 'legacy-b')
        """)
        )
        db.execute(
            text("""
            INSERT INTO erp_dataset_shares(id, source_connection_id, target_connection_id, resource)
            VALUES ('directory-share', 'legacy-b', 'legacy', 'parties')
        """)
        )
        db.execute(
            text("""
            INSERT INTO erp_source_records(
                id, tenant_id, store_id, connection_id, resource, external_id, payload,
                payload_hash, observed_at, schema_version, mapping_version)
            VALUES ('shared-party', 'b', 'b', 'legacy-b', 'parties', '42', '{}',
                    'hash', now(), 1, 1)
        """)
        )
        db.execute(
            text("""
            INSERT INTO erp_parties(id, tenant_id, store_id, connection_id, attributes,
                                    "references", updated_at, name, roles)
            VALUES ('shared-party', 'b', 'b', 'legacy-b',
                    jsonb_build_object('phones',jsonb_build_array('+12025550123'),'whatsapp_consent',true),
                    '{}', now(), 'Shared', '[]')
        """)
        )
        db.execute(text("""
            INSERT INTO storefront_visits (tenant_id, store_id, id, started_at, geo_status)
            SELECT tenant_id, id, gen_random_uuid(), now(), 'disabled' FROM stores WHERE id IN ('a','b')
        """))
        db.execute(text("""
            INSERT INTO storefront_activity (tenant_id, store_id, visit_id, seq, kind, elapsed_ms, active_ms, data)
            SELECT tenant_id, store_id, id, 1, 'presence', 0, 0, '{}' FROM storefront_visits
        """))
        db.execute(text("""
            INSERT INTO erp_dataset_shares(id, source_connection_id, target_connection_id, resource)
            VALUES ('product-share', 'legacy-b', 'legacy', 'products')
        """))
        db.execute(text("""
            INSERT INTO storefront_customers (tenant_id, store_id, device, phone_key, phone_encrypted)
            SELECT tenant_id, id, id, id, 'synthetic' FROM stores WHERE id IN ('a','b')
        """))
        db.execute(text("SET LOCAL ROLE franquiliza_app"))
        db.execute(text("SELECT set_config('app.tenant_id','a',true)"))
        assert db.scalar(text("SELECT count(*) FROM storefront_visits")) == 0
        assert db.scalar(text("SELECT count(*) FROM storefront_customers")) == 0
        assert db.scalar(text("SELECT count(*) FROM erp_visible_products")) == 0
        db.execute(text("SELECT set_config('app.store_id','b',true)"))
        assert db.scalar(text("SELECT count(*) FROM storefront_activity")) == 0
        db.execute(text("SELECT set_config('app.store_id','a',true)"))
        assert db.scalar(text("SELECT count(*) FROM storefront_visits")) == 1
        assert db.scalars(text("SELECT device FROM storefront_customers")).all() == ["a"]
        assert db.execute(text("""
            SELECT tenant_id, store_id, connection_id FROM erp_visible_products
        """)).one() == ("a", "a", "legacy")
        assert db.execute(text("""
            SELECT external_id FROM erp_product_sources ORDER BY external_id
        """)).scalars().all() == ["1", "123"]
        assert db.scalar(text("SELECT count(*) FROM storefront_activity")) == 1
        db.execute(text("SELECT set_config('app.store_id','',true)"))
        for table in ("storefront_product_assets", "storefront_asset_keys"):
            assert db.scalar(
                text(
                    "SELECT relrowsecurity FROM pg_class WHERE oid=to_regclass(:table)"
                ),
                {"table": table},
            )
        assert not db.scalar(
            text(
                "SELECT has_table_privilege(current_user,'storefront_brand_changes','UPDATE')"
            )
        )
        assert not db.scalar(
            text("SELECT has_table_privilege(current_user,'storefront_brand_images','UPDATE')")
        )
        assert not db.scalar(
            text("SELECT has_table_privilege(current_user,'storefront_brand_media','DELETE')")
        )
        assert db.scalar(text("""
            SELECT indisvalid FROM pg_index
            WHERE indexrelid=to_regclass('ix_erp_balance_current_store_stock')
        """))
        for table in (
            "storefront_catalog_state",
            "storefront_catalog_variants",
            "storefront_catalog_fields",
        ):
            assert db.scalar(
                text("SELECT relrowsecurity FROM pg_class WHERE oid=to_regclass(:table)"),
                {"table": table},
            )
        assert db.scalar(text(
            "SELECT has_column_privilege(current_user,'storefront_catalog_state','revision','UPDATE')"
        ))
        assert not db.scalar(text(
            "SELECT has_column_privilege(current_user,'storefront_catalog_state','published_revision','UPDATE')"
        ))
        assert not db.scalar(text(
            "SELECT has_table_privilege(current_user,'storefront_catalog_variants','INSERT')"
        ))
        assert not db.scalar(text(
            "SELECT has_table_privilege(current_user,'storefront_catalog_fields','INSERT')"
        ))
        assert db.scalars(text("SELECT key FROM storefront_catalog_fields")).all() == [
            "variant:EDIÇÃO"
        ]
        from app.storefront_index import queue_catalog_refresh

        visible = db.execute(text("""
            SELECT store_id, revision, published_revision FROM storefront_catalog_state
        """)).one()
        assert visible.store_id == "a" and visible.revision != visible.published_revision
        queue_catalog_refresh(db, "a", "a")
        assert db.scalar(text("SELECT revision FROM storefront_catalog_state")) != visible.revision
        assert db.scalars(text("SELECT id FROM erp_source_records")).all() == ["product-a"]
        assert db.scalar(text("SELECT count(*) FROM erp_visible_parties")) == 0
        db.execute(text("SELECT set_config('app.store_id','a',true)"))
        assert db.execute(
            text("""
            SELECT id, tenant_id, store_id, connection_id FROM erp_visible_parties
        """)
        ).one() == ("shared-party", "a", "a", "legacy")
        assert db.scalar(text("SELECT count(*) FROM erp_parties")) == 0
        assert db.scalar(text("SELECT count(*) FROM erp_party_sources")) == 1
        assert db.execute(
            text("""
            SELECT phone,owners FROM crm_phone_owners('legacy',ARRAY['12025550123'])
        """)
        ).one() == ("12025550123", 1)
        assert db.execute(
            text(
                "SELECT id,tenant_id,store_id,connection_id FROM crm_visible_customers"
            )
        ).one() == ("shared-party", "a", "a", "legacy")
        assert (
            db.execute(
                text("SELECT * FROM crm_phone_owners('legacy-b',ARRAY['12025550123'])")
            ).all()
            == []
        )
        assert not db.scalar(
            text(
                "SELECT has_table_privilege(current_user, 'erp_dataset_shares', 'SELECT')"
            )
        )

        assert db.scalar(text("SELECT count(*) FROM erp_bank_accounts")) == 0
        assert db.scalars(text("SELECT id FROM bank_balance_feeds")).all() == ["local-feed"]
        for column in ("credentials", "item_id"):
            assert not db.scalar(text("""
                SELECT has_column_privilege(current_user,'bank_balance_feeds',:column,'SELECT')
            """), {"column": column})
        assert not db.scalar(text("SELECT has_table_privilege(current_user,'bank_balance_feeds','INSERT')"))
        assert db.scalar(text("SELECT provider FROM bank_balance_feeds WHERE id='local-feed'")) == "openi"
        assert db.execute(text("UPDATE bank_balance_feeds SET error='changed' WHERE id='local-feed'")).rowcount == 0
        assert db.scalar(text("SELECT count(*) FROM erp_webhook_receipt_counters")) == 0
        assert db.scalar(
            text(
                "SELECT has_table_privilege(current_user,'erp_webhook_receipt_counters','INSERT')"
            )
        )
        assert db.scalar(
            text(
                "SELECT has_column_privilege(current_user,'erp_webhook_receipt_counters','count','UPDATE')"
            )
        )
        assert not db.scalar(
            text(
                "SELECT has_column_privilege(current_user,'erp_webhook_receipt_counters','subscription_id','UPDATE')"
            )
        )
        assert not db.scalar(
            text(
                "SELECT has_table_privilege(current_user,'erp_webhook_receipt_counters','DELETE')"
            )
        )
        assert db.scalar(
            text(
                "SELECT relrowsecurity FROM pg_class WHERE oid='erp_webhook_receipt_counters'::regclass"
            )
        )
        for table in (
            "erp_bank_accounts",
            "erp_bank_account_allocations",
            "erp_bank_statements",
            "erp_bank_transactions",
            "erp_bank_balances",
            "erp_bank_reconciliations",
            "erp_inventory_aggregates",
        ):
            assert db.scalar(
                text("SELECT has_table_privilege(current_user,:table,'SELECT')"),
                {"table": table},
            )
            assert not db.scalar(
                text("SELECT has_table_privilege(current_user,:table,'INSERT')"),
                {"table": table},
            )
            assert not db.scalar(
                text("SELECT has_table_privilege(current_user,:table,'UPDATE')"),
                {"table": table},
            )
            assert not db.scalar(
                text("SELECT has_table_privilege(current_user,:table,'DELETE')"),
                {"table": table},
            )
            assert db.scalar(
                text(
                    "SELECT relrowsecurity FROM pg_class WHERE oid=to_regclass(:table)"
                ),
                {"table": table},
            )

        assert db.scalar(
            text(
                "SELECT has_table_privilege(current_user,'erp_source_records','SELECT')"
            )
        )
        assert not db.scalar(
            text(
                "SELECT has_table_privilege(current_user,'erp_source_records','INSERT')"
            )
        )
        assert not db.scalar(
            text("SELECT has_table_privilege(current_user,'erp_documents','UPDATE')")
        )
        assert db.scalar(
            text(
                "SELECT has_column_privilege(current_user,'erp_webhook_subscriptions','last_received_at','UPDATE')"
            )
        )
        assert not db.scalar(
            text(
                "SELECT has_column_privilege(current_user,'erp_webhook_subscriptions','secret_hash','UPDATE')"
            )
        )
        assert db.scalar(
            text("SELECT has_table_privilege(current_user,'erp_rate_limits','UPDATE')")
        )
    with engine.begin() as db:
        db.execute(text("SET LOCAL ROLE franquiliza_app"))
        db.execute(text("SELECT set_config('app.tenant_id','b',true)"))
        assert set(db.scalars(text("SELECT id FROM erp_source_records"))) == {
            "foreign",
            "product-b",
            "shared-party",
        }
        assert db.scalars(text("SELECT key FROM storefront_catalog_fields")).all() == [
            "variant:TECIDO"
        ]
        assert db.scalar(text("SELECT count(*) FROM erp_bank_accounts")) == 1
