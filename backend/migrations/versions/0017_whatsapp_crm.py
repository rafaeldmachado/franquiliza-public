"""Add durable WhatsApp accounts, inbox, sends and delivery evidence."""

from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None

ROUTE_SQL = """
CREATE OR REPLACE FUNCTION crm_webhook_route(text, text, text)
RETURNS TABLE(id varchar, tenant_id varchar, store_id varchar)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public AS $$
    SELECT id, tenant_id, store_id FROM public.crm_channels
    WHERE provider = $1 AND account_id = $2
      AND (remote_id = $3 OR ($1 = 'meta' AND $3 IS NULL))
$$
"""


def upgrade():
    op.execute("""
        CREATE TABLE crm_channels (
            id VARCHAR NOT NULL,
            tenant_id VARCHAR NOT NULL,
            store_id VARCHAR NOT NULL,
            provider VARCHAR NOT NULL,
            remote_id VARCHAR NOT NULL,
            account_id VARCHAR NOT NULL,
            status VARCHAR NOT NULL,
            credentials VARCHAR NOT NULL,
            settings JSONB NOT NULL,
            PRIMARY KEY (id),
            FOREIGN KEY(store_id, tenant_id) REFERENCES stores (id, tenant_id),
            UNIQUE (id, tenant_id, store_id),
            UNIQUE (provider, remote_id),
            UNIQUE (tenant_id, store_id, provider)
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX uq_crm_meta_account ON crm_channels (account_id) WHERE provider = 'meta'
    """)
    op.execute("""
        CREATE TABLE crm_conversations (
            id VARCHAR NOT NULL,
            tenant_id VARCHAR NOT NULL,
            store_id VARCHAR NOT NULL,
            channel_id VARCHAR NOT NULL,
            recipient VARCHAR NOT NULL,
            phone VARCHAR,
            customer_id VARCHAR,
            assignee VARCHAR,
            last_at TIMESTAMP WITH TIME ZONE NOT NULL,
            last_inbound TIMESTAMP WITH TIME ZONE,
            last_reply TIMESTAMP WITH TIME ZONE,
            PRIMARY KEY (id),
            FOREIGN KEY(channel_id, tenant_id, store_id) REFERENCES crm_channels (id, tenant_id, store_id),
            UNIQUE (id, tenant_id, store_id, channel_id),
            UNIQUE (channel_id, recipient)
        )
    """)
    op.execute("""
        CREATE INDEX ix_crm_conversation_customer ON crm_conversations (tenant_id, store_id, customer_id)
    """)
    op.execute("""
        CREATE INDEX ix_crm_inbox ON crm_conversations (tenant_id, store_id, last_at)
    """)
    op.execute("""
        CREATE TABLE crm_messages (
            id VARCHAR NOT NULL,
            tenant_id VARCHAR NOT NULL,
            store_id VARCHAR NOT NULL,
            channel_id VARCHAR NOT NULL,
            conversation_id VARCHAR NOT NULL,
            remote_id VARCHAR,
            operation_id VARCHAR,
            direction VARCHAR NOT NULL,
            intent VARCHAR NOT NULL,
            status VARCHAR NOT NULL,
            body VARCHAR NOT NULL,
            actor VARCHAR,
            dedupe_key VARCHAR,
            customer_id VARCHAR,
            details JSONB NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL,
            PRIMARY KEY (id),
            FOREIGN KEY(conversation_id, tenant_id, store_id, channel_id) REFERENCES crm_conversations (id, tenant_id, store_id, channel_id),
            UNIQUE (channel_id, remote_id),
            UNIQUE (store_id, operation_id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_crm_contact_policy ON crm_messages (tenant_id, store_id, created_at)
    """)
    op.execute("""
        CREATE INDEX ix_crm_message_history ON crm_messages (conversation_id, created_at, id)
    """)
    op.execute("""
        CREATE INDEX ix_crm_tenant_contact_policy ON crm_messages (tenant_id, dedupe_key, created_at)
    """)
    op.execute("""
        CREATE TABLE crm_deliveries (
            channel_id VARCHAR NOT NULL,
            fingerprint VARCHAR NOT NULL,
            tenant_id VARCHAR NOT NULL,
            store_id VARCHAR NOT NULL,
            remote_id VARCHAR NOT NULL,
            status VARCHAR NOT NULL,
            at TIMESTAMP WITH TIME ZONE NOT NULL,
            pricing JSONB NOT NULL,
            PRIMARY KEY (channel_id, fingerprint),
            FOREIGN KEY(channel_id, tenant_id, store_id) REFERENCES crm_channels (id, tenant_id, store_id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_crm_delivery_message ON crm_deliveries (channel_id, remote_id)
    """)
    op.execute("""
        CREATE TABLE data_enrichment_accounts (
            tenant_id VARCHAR NOT NULL,
            enabled BOOLEAN NOT NULL,
            credentials VARCHAR NOT NULL,
            PRIMARY KEY (tenant_id),
            FOREIGN KEY(tenant_id) REFERENCES tenants (id)
        )
    """)
    op.execute("""
        CREATE TABLE data_enrichment_snapshots (
            tenant_id VARCHAR NOT NULL,
            identity_key VARCHAR NOT NULL,
            payload VARCHAR NOT NULL,
            query_id VARCHAR,
            last_success TIMESTAMP WITH TIME ZONE NOT NULL,
            PRIMARY KEY (tenant_id, identity_key),
            FOREIGN KEY(tenant_id) REFERENCES tenants (id)
        )
    """)
    op.execute("""
        CREATE TABLE data_enrichment_attempts (
            id VARCHAR NOT NULL,
            tenant_id VARCHAR NOT NULL,
            identity_key VARCHAR NOT NULL,
            operation_id VARCHAR NOT NULL,
            provider VARCHAR NOT NULL,
            dataset VARCHAR NOT NULL,
            started_at TIMESTAMP WITH TIME ZONE NOT NULL,
            status VARCHAR NOT NULL,
            billable BOOLEAN,
            query_id VARCHAR,
            PRIMARY KEY (id),
            UNIQUE (tenant_id, operation_id),
            FOREIGN KEY(tenant_id) REFERENCES tenants (id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_enrichment_attempt_time ON data_enrichment_attempts (tenant_id, started_at)
    """)
    op.execute("""
        CREATE INDEX ix_enrichment_identity ON data_enrichment_attempts (tenant_id, identity_key, started_at)
    """)
    for table in (
        "crm_channels",
        "crm_conversations",
        "crm_messages",
        "crm_deliveries",
        "data_enrichment_accounts",
        "data_enrichment_snapshots",
        "data_enrichment_attempts",
    ):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        scope = "tenant_id = current_setting('app.tenant_id', true)"
        if table in ("crm_channels", "crm_conversations", "crm_deliveries"):
            scope += " AND store_id = current_setting('app.store_id', true)"
        op.execute(
            f"CREATE POLICY isolation ON {table} USING ({scope}) WITH CHECK ({scope})"
        )
    op.execute(ROUTE_SQL)
    op.execute("REVOKE ALL ON FUNCTION crm_webhook_route(text,text,text) FROM PUBLIC")
    op.execute("""
        CREATE INDEX ix_crm_erp_customer_purchase
        ON erp_documents (connection_id, party_external_id, business_date DESC, id)
        WHERE kind = 'sales_order' AND status <> 'canceled' AND total > 0
    """)


def downgrade():
    raise RuntimeError("Restore a verified backup before downgrading CRM data")
