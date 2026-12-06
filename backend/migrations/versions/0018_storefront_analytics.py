"""Add bounded, store-scoped public storefront analytics."""

from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE storefront_visits (
            tenant_id varchar NOT NULL,
            store_id varchar NOT NULL,
            id uuid NOT NULL,
            started_at timestamptz NOT NULL,
            revoked boolean NOT NULL DEFAULT false,
            batch_count smallint NOT NULL DEFAULT 0,
            geo_status varchar(20) NOT NULL,
            country varchar(2),
            region varchar(80),
            city varchar(80),
            PRIMARY KEY (tenant_id, store_id, id),
            FOREIGN KEY (store_id, tenant_id) REFERENCES stores(id, tenant_id) ON DELETE CASCADE
        )
    """)
    op.execute("CREATE INDEX ix_storefront_visits_report ON storefront_visits (tenant_id, store_id, started_at) WHERE NOT revoked")
    op.execute("CREATE INDEX ix_storefront_visits_retention ON storefront_visits (started_at)")
    op.execute("CREATE INDEX ix_storefront_visits_pending_geo ON storefront_visits (started_at) WHERE geo_status = 'pending'")
    op.execute("""
        CREATE TABLE storefront_activity (
            tenant_id varchar NOT NULL,
            store_id varchar NOT NULL,
            visit_id uuid NOT NULL,
            seq smallint NOT NULL CHECK (seq BETWEEN 1 AND 120),
            kind varchar(32) NOT NULL,
            elapsed_ms integer NOT NULL,
            active_ms integer NOT NULL,
            data jsonb NOT NULL,
            export_day date,
            PRIMARY KEY (tenant_id, store_id, visit_id, seq),
            FOREIGN KEY (tenant_id, store_id, visit_id)
                REFERENCES storefront_visits (tenant_id, store_id, id) ON DELETE CASCADE
        )
    """)
    op.execute("CREATE INDEX ix_storefront_activity_export ON storefront_activity (export_day, kind) WHERE export_day IS NOT NULL")
    op.execute("""
        CREATE TABLE storefront_analytics_limits (
            bucket varchar NOT NULL,
            period timestamptz NOT NULL,
            count integer NOT NULL,
            PRIMARY KEY (bucket, period)
        )
    """)
    op.execute("CREATE INDEX ix_storefront_analytics_limit_period ON storefront_analytics_limits (period)")
    op.execute("""
        CREATE TABLE storefront_analytics_exports (
            day date NOT NULL,
            kind varchar(32) NOT NULL,
            status varchar(12) NOT NULL,
            PRIMARY KEY (day, kind)
        )
    """)
    for table in ("storefront_visits", "storefront_activity"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        scope = "tenant_id = current_setting('app.tenant_id', true) AND store_id = current_setting('app.store_id', true)"
        op.execute(f"CREATE POLICY storefront_analytics_scope ON {table} USING ({scope}) WITH CHECK ({scope})")


def downgrade():
    raise RuntimeError("Restore a verified backup before downgrading storefront analytics data")
