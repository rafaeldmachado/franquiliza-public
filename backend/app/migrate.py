import os
from zoneinfo import ZoneInfo
from sqlalchemy import text, select
from pathlib import Path
from alembic import command
from alembic.config import Config
from .db import engine, Session, Record, Store, now
from .erp_models import ERP_TABLES

# Adopt the initial schema and apply ordered, transactional migrations.
command.upgrade(
    Config(str(Path(__file__).resolve().parents[1] / "alembic.ini")), "head"
)
with engine.begin() as db:
    db.execute(text("CREATE SCHEMA IF NOT EXISTS keycloak"))

    for table in (
        "records",
        "events",
        "storefront_product_assets",
        "storefront_asset_keys",
        "storefront_catalog_state",
        "storefront_catalog_variants",
        "storefront_catalog_fields",
        *(t for t in ERP_TABLES if t not in ("erp_rate_limits", "erp_dataset_shares")),
    ):
        db.execute(text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
        db.execute(text(f"DROP POLICY IF EXISTS tenant_isolation ON {table}"))
        db.execute(
            text(
                f"CREATE POLICY tenant_isolation ON {table} USING (tenant_id = current_setting('app.tenant_id', true)) WITH CHECK (tenant_id = current_setting('app.tenant_id', true))"
            )
        )
    # API runs as a non-owner role; trusted workers retain the migration role.
    if not db.scalar(text("SELECT 1 FROM pg_roles WHERE rolname='franquiliza_app'")):
        db.execute(text("CREATE ROLE franquiliza_app LOGIN"))
    password = os.environ.get(
        "APP_DATABASE_PASSWORD", os.environ["POSTGRES_PASSWORD"]
    ).replace("'", "''")
    db.exec_driver_sql("ALTER ROLE franquiliza_app PASSWORD '" + password + "'")
    db.execute(text("GRANT USAGE ON SCHEMA public TO franquiliza_app"))
    db.execute(
        text(
            "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO franquiliza_app"
        )
    )
    db.execute(text("REVOKE UPDATE, DELETE ON events FROM franquiliza_app"))
    db.execute(text("REVOKE ALL ON storefront_analytics_exports FROM franquiliza_app"))
    db.execute(text("REVOKE DELETE ON storefront_analytics_limits, storefront_visits FROM franquiliza_app"))
    db.execute(text("GRANT EXECUTE ON FUNCTION crm_webhook_route(text,text,text) TO franquiliza_app"))
    db.execute(text("GRANT EXECUTE ON FUNCTION crm_phone_owners(text,text[]) TO franquiliza_app"))
    db.execute(text("ALTER TABLE bank_balance_feeds ENABLE ROW LEVEL SECURITY"))
    db.execute(text("DROP POLICY IF EXISTS tenant_isolation ON bank_balance_feeds"))
    db.execute(text("DROP POLICY IF EXISTS inter_insert ON bank_balance_feeds"))
    db.execute(text("DROP POLICY IF EXISTS inter_update ON bank_balance_feeds"))
    db.execute(
        text("""
        CREATE POLICY tenant_isolation ON bank_balance_feeds FOR SELECT
        USING (tenant_id = current_setting('app.tenant_id', true))
    """)
    )
    db.execute(
        text("""
        CREATE POLICY inter_insert ON bank_balance_feeds FOR INSERT
        WITH CHECK (provider = 'inter' AND tenant_id = current_setting('app.tenant_id', true))
    """)
    )
    db.execute(
        text("""
        CREATE POLICY inter_update ON bank_balance_feeds FOR UPDATE
        USING (provider = 'inter' AND tenant_id = current_setting('app.tenant_id', true))
        WITH CHECK (provider = 'inter' AND tenant_id = current_setting('app.tenant_id', true))
    """)
    )
    db.execute(text("REVOKE ALL ON bank_balance_feeds FROM franquiliza_app"))
    db.execute(
        text("""
        GRANT SELECT (id, tenant_id, store_id, provider, label, account_suffix, certificate_expires_at, next_poll_at, last_sync_at, error),
              INSERT (id, tenant_id, store_id, provider, item_id, label, account_suffix, certificate_expires_at, credentials, next_poll_at),
              UPDATE (certificate_expires_at, credentials, next_poll_at, error)
        ON bank_balance_feeds TO franquiliza_app
    """)
    )
    db.execute(
        text(
            "REVOKE DELETE ON storefront_brands, storefront_brand_media FROM franquiliza_app"
        )
    )
    db.execute(
        text("REVOKE UPDATE, DELETE ON storefront_brand_images, storefront_gallery_images FROM franquiliza_app")
    )
    db.execute(
        text("REVOKE UPDATE, DELETE ON storefront_brand_changes FROM franquiliza_app")
    )
    db.execute(
        text(
            "REVOKE INSERT, UPDATE, DELETE ON storefront_brand_import_keys FROM franquiliza_app"
        )
    )
    db.execute(text("""
        REVOKE INSERT, UPDATE, DELETE ON storefront_catalog_state, storefront_catalog_variants, storefront_catalog_fields
        FROM franquiliza_app
    """))
    db.execute(text("""
        GRANT INSERT (store_id, tenant_id, revision, requested_at),
              UPDATE (revision, requested_at)
        ON storefront_catalog_state TO franquiliza_app
    """))
    # A rolled-back worker can write canonical data without invalidating the
    # projection. Rebuild published snapshots when the release is activated.
    db.execute(text("""
        UPDATE storefront_catalog_state
        SET revision = gen_random_uuid()::text, requested_at = now()
        WHERE published_revision = revision
    """))
    # Canonical/source storage is imported by trusted workers, never mutated by API clients.
    for table in ERP_TABLES:
        if table not in (
            "erp_sync_streams",
            "erp_webhook_inbox",
            "erp_finance_entries",
        ):
            db.execute(
                text(f"REVOKE INSERT, UPDATE, DELETE ON {table} FROM franquiliza_app")
            )
    # Receiver can stamp receipt time, never change remote contracts or callback secrets.
    db.execute(
        text(
            "GRANT UPDATE(last_received_at) ON erp_webhook_subscriptions TO franquiliza_app"
        )
    )
    db.execute(text("REVOKE ALL ON erp_rate_limits FROM franquiliza_app"))
    # Callback health stores fixed counters only; API clients cannot delete history.
    db.execute(
        text("GRANT SELECT, INSERT ON erp_webhook_receipt_counters TO franquiliza_app")
    )
    db.execute(
        text(
            "GRANT UPDATE(count,last_received_at) ON erp_webhook_receipt_counters TO franquiliza_app"
        )
    )
    # OAuth runs in the API and shares the same egress throttle as the workers.
    db.execute(
        text("GRANT SELECT, INSERT, UPDATE ON erp_rate_limits TO franquiliza_app")
    )
    db.execute(text("REVOKE ALL ON alembic_version FROM franquiliza_app"))
    db.execute(text("REVOKE ALL ON erp_dataset_shares FROM franquiliza_app"))
    from .integrations.datasets import DATASET_VIEWS
    from .integrations.reporting import SALES_VIEW, RECEIPTS_VIEW

    for statement in DATASET_VIEWS:
        db.execute(text(statement))
    db.execute(
        text("""
        REVOKE INSERT, UPDATE, DELETE ON erp_dataset_routes, erp_party_sources, erp_product_sources, erp_visible_products,
            erp_visible_parties, crm_visible_customers, erp_shared_stream_checkpoints, erp_visible_streams
            FROM franquiliza_app
    """)
    )
    db.execute(
        text("""
        GRANT SELECT ON erp_dataset_routes, erp_party_sources, erp_product_sources, erp_visible_products, erp_visible_parties, crm_visible_customers,
            erp_shared_stream_checkpoints, erp_visible_streams TO franquiliza_app
    """)
    )

    db.execute(text(SALES_VIEW))
    db.execute(text(RECEIPTS_VIEW))
    db.execute(
        text(
            "GRANT SELECT ON erp_reporting_sales, erp_reporting_receipts TO franquiliza_app"
        )
    )


# Convert the original undated target once, preserving explicit monthly settings.
with Session.begin() as db:
    for target in db.scalars(
        select(Record).where(Record.kind == "target", Record.source_id == "monthly")
    ):
        store = db.get(Store, target.store_id)
        month = now().astimezone(ZoneInfo(store.timezone)).strftime("%Y-%m")
        existing = db.scalar(
            select(Record).where(
                Record.tenant_id == target.tenant_id,
                Record.store_id == target.store_id,
                Record.kind == "target",
                Record.source_id == month,
            )
        )
        target.source_id = ("legacy-monthly:" + target.id) if existing else month
        target.data = {**target.data, "month": month}
