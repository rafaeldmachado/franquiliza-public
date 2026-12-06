"""Webhook inbox and consumer-compatible canonical projections."""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE erp_products ADD COLUMN reference VARCHAR")
    op.execute(
        "ALTER TABLE erp_products ADD COLUMN offering_type VARCHAR DEFAULT 'good' NOT NULL"
    )
    op.execute(
        "ALTER TABLE erp_products ADD COLUMN tracking_mode VARCHAR DEFAULT 'unknown' NOT NULL"
    )
    op.execute(
        "ALTER TABLE erp_products ADD COLUMN variant_attributes JSONB DEFAULT '{}' NOT NULL"
    )
    op.execute(
        "ALTER TABLE erp_products ADD COLUMN classifications JSONB DEFAULT '[]' NOT NULL"
    )
    op.execute("ALTER TABLE erp_products ADD COLUMN saleable BOOLEAN")
    op.execute("ALTER TABLE erp_products ADD COLUMN is_parent BOOLEAN")
    op.execute(
        "ALTER TABLE erp_products ADD COLUMN created_at TIMESTAMP WITH TIME ZONE"
    )
    op.execute(
        "CREATE TABLE erp_finance_entries (\n\tid VARCHAR NOT NULL, \n\ttenant_id VARCHAR NOT NULL, \n\tstore_id VARCHAR NOT NULL, \n\tentry_type VARCHAR NOT NULL, \n\tdirection VARCHAR NOT NULL, \n\tcurrency VARCHAR(3) NOT NULL, \n\tamount NUMERIC(28, 8) NOT NULL, \n\tbusiness_date DATE NOT NULL, \n\tdescription VARCHAR NOT NULL, \n\tstatus VARCHAR NOT NULL, \n\texternal_reference VARCHAR, \n\tattributes JSONB NOT NULL, \n\tupdated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(tenant_id) REFERENCES tenants (id), \n\tFOREIGN KEY(store_id) REFERENCES stores (id)\n)"
    )
    op.execute(
        "CREATE INDEX ix_erp_finance_entries_business_date ON erp_finance_entries (business_date)"
    )
    op.execute(
        "CREATE INDEX ix_erp_finance_entries_store_id ON erp_finance_entries (store_id)"
    )
    op.execute(
        "CREATE INDEX ix_erp_finance_entries_tenant_id ON erp_finance_entries (tenant_id)"
    )
    op.execute(
        "CREATE TABLE erp_webhook_subscriptions (\n\tid VARCHAR NOT NULL, \n\tevent VARCHAR NOT NULL, \n\tremote_id VARCHAR, \n\tsecret_hash VARCHAR NOT NULL, \n\tencrypted_secret VARCHAR NOT NULL, \n\tcallback_base VARCHAR NOT NULL, \n\tstatus VARCHAR NOT NULL, \n\tavailable_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\tattempts INTEGER NOT NULL, \n\terror VARCHAR, \n\tregistered_at TIMESTAMP WITH TIME ZONE, \n\tlast_received_at TIMESTAMP WITH TIME ZONE, \n\ttenant_id VARCHAR NOT NULL, \n\tstore_id VARCHAR NOT NULL, \n\tconnection_id VARCHAR NOT NULL, \n\tPRIMARY KEY (id), \n\tUNIQUE (connection_id, event), \n\tFOREIGN KEY(tenant_id) REFERENCES tenants (id), \n\tFOREIGN KEY(store_id) REFERENCES stores (id), \n\tFOREIGN KEY(connection_id) REFERENCES connections (id), \n\tCONSTRAINT fk_erp_webhook_subscriptions_scope FOREIGN KEY(connection_id, tenant_id, store_id) REFERENCES connections (id, tenant_id, store_id), \n\tCONSTRAINT uq_webhook_subscription_connection UNIQUE (id, connection_id)\n)"
    )
    op.execute(
        "CREATE INDEX ix_erp_webhook_subscriptions_connection_id ON erp_webhook_subscriptions (connection_id)"
    )
    op.execute(
        "CREATE INDEX ix_erp_webhook_subscriptions_remote_id ON erp_webhook_subscriptions (remote_id)"
    )
    op.execute(
        "CREATE INDEX ix_erp_webhook_subscriptions_status ON erp_webhook_subscriptions (status)"
    )
    op.execute(
        "CREATE INDEX ix_erp_webhook_subscriptions_store_id ON erp_webhook_subscriptions (store_id)"
    )
    op.execute(
        "CREATE INDEX ix_erp_webhook_subscriptions_tenant_id ON erp_webhook_subscriptions (tenant_id)"
    )
    op.execute(
        'CREATE TABLE erp_price_lists (\n\tname VARCHAR NOT NULL, \n\tactive BOOLEAN NOT NULL, \n\tavailable BOOLEAN NOT NULL, \n\tdeleted BOOLEAN NOT NULL, \n\tpromotional BOOLEAN NOT NULL, \n\tpermanent BOOLEAN NOT NULL, \n\tpriority INTEGER NOT NULL, \n\tvalid_from TIMESTAMP WITH TIME ZONE, \n\tvalid_until TIMESTAMP WITH TIME ZONE, \n\tlocation_ids JSONB NOT NULL, \n\tcustomer_classes JSONB NOT NULL, \n\tid VARCHAR NOT NULL, \n\tattributes JSONB NOT NULL, \n\t"references" JSONB NOT NULL, \n\tupdated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\ttenant_id VARCHAR NOT NULL, \n\tstore_id VARCHAR NOT NULL, \n\tconnection_id VARCHAR NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(id) REFERENCES erp_source_records (id), \n\tFOREIGN KEY(tenant_id) REFERENCES tenants (id), \n\tFOREIGN KEY(store_id) REFERENCES stores (id), \n\tFOREIGN KEY(connection_id) REFERENCES connections (id), \n\tCONSTRAINT fk_erp_price_lists_scope FOREIGN KEY(connection_id, tenant_id, store_id) REFERENCES connections (id, tenant_id, store_id), \n\tCONSTRAINT fk_erp_price_lists_source FOREIGN KEY(id, connection_id) REFERENCES erp_source_records (id, connection_id)\n)'
    )
    op.execute(
        "CREATE INDEX ix_erp_price_lists_connection_id ON erp_price_lists (connection_id)"
    )
    op.execute("CREATE INDEX ix_erp_price_lists_store_id ON erp_price_lists (store_id)")
    op.execute(
        "CREATE INDEX ix_erp_price_lists_tenant_id ON erp_price_lists (tenant_id)"
    )
    op.execute(
        'CREATE TABLE erp_pricing_rules (\n\trule_type VARCHAR NOT NULL, \n\tname VARCHAR NOT NULL, \n\tactive BOOLEAN, \n\tvalid_from TIMESTAMP WITH TIME ZONE, \n\tvalid_until TIMESTAMP WITH TIME ZONE, \n\tdefinition JSONB NOT NULL, \n\tid VARCHAR NOT NULL, \n\tattributes JSONB NOT NULL, \n\t"references" JSONB NOT NULL, \n\tupdated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\ttenant_id VARCHAR NOT NULL, \n\tstore_id VARCHAR NOT NULL, \n\tconnection_id VARCHAR NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(id) REFERENCES erp_source_records (id), \n\tFOREIGN KEY(tenant_id) REFERENCES tenants (id), \n\tFOREIGN KEY(store_id) REFERENCES stores (id), \n\tFOREIGN KEY(connection_id) REFERENCES connections (id), \n\tCONSTRAINT fk_erp_pricing_rules_scope FOREIGN KEY(connection_id, tenant_id, store_id) REFERENCES connections (id, tenant_id, store_id), \n\tCONSTRAINT fk_erp_pricing_rules_source FOREIGN KEY(id, connection_id) REFERENCES erp_source_records (id, connection_id)\n)'
    )
    op.execute(
        "CREATE INDEX ix_erp_pricing_rules_connection_id ON erp_pricing_rules (connection_id)"
    )
    op.execute(
        "CREATE INDEX ix_erp_pricing_rules_store_id ON erp_pricing_rules (store_id)"
    )
    op.execute(
        "CREATE INDEX ix_erp_pricing_rules_tenant_id ON erp_pricing_rules (tenant_id)"
    )
    op.execute(
        "CREATE TABLE erp_webhook_inbox (\n\tid VARCHAR NOT NULL, \n\tsubscription_id VARCHAR NOT NULL, \n\tobject_path VARCHAR NOT NULL, \n\tevent_type VARCHAR NOT NULL, \n\tpayload JSONB NOT NULL, \n\tgeneration INTEGER NOT NULL, \n\tprocessed_generation INTEGER NOT NULL, \n\tstatus VARCHAR NOT NULL, \n\tattempts INTEGER NOT NULL, \n\tavailable_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\tlease_until TIMESTAMP WITH TIME ZONE, \n\treceived_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\tprocessed_at TIMESTAMP WITH TIME ZONE, \n\terror VARCHAR, \n\ttenant_id VARCHAR NOT NULL, \n\tstore_id VARCHAR NOT NULL, \n\tconnection_id VARCHAR NOT NULL, \n\tPRIMARY KEY (id), \n\tUNIQUE (subscription_id, object_path, event_type), \n\tFOREIGN KEY(subscription_id) REFERENCES erp_webhook_subscriptions (id), \n\tFOREIGN KEY(tenant_id) REFERENCES tenants (id), \n\tFOREIGN KEY(store_id) REFERENCES stores (id), \n\tFOREIGN KEY(connection_id) REFERENCES connections (id), \n\tCONSTRAINT fk_erp_webhook_inbox_scope FOREIGN KEY(connection_id, tenant_id, store_id) REFERENCES connections (id, tenant_id, store_id), \n\tCONSTRAINT fk_webhook_inbox_connection FOREIGN KEY(subscription_id, connection_id) REFERENCES erp_webhook_subscriptions (id, connection_id)\n)"
    )
    op.execute(
        "CREATE INDEX ix_erp_webhook_inbox_connection_id ON erp_webhook_inbox (connection_id)"
    )
    op.execute(
        "CREATE INDEX ix_erp_webhook_inbox_store_id ON erp_webhook_inbox (store_id)"
    )
    op.execute(
        "CREATE INDEX ix_erp_webhook_inbox_subscription_id ON erp_webhook_inbox (subscription_id)"
    )
    op.execute(
        "CREATE INDEX ix_erp_webhook_inbox_tenant_id ON erp_webhook_inbox (tenant_id)"
    )
    op.execute(
        "CREATE INDEX ix_webhook_inbox_claim ON erp_webhook_inbox (status, available_at, lease_until)"
    )
    op.execute(
        'CREATE TABLE erp_payment_components (\n\tid VARCHAR NOT NULL, \n\tobligation_id VARCHAR NOT NULL, \n\tcomponent_key VARCHAR NOT NULL, \n\tkind VARCHAR NOT NULL, \n\tmethod VARCHAR NOT NULL, \n\tgross NUMERIC(28, 8), \n\tnet NUMERIC(28, 8), \n\tscheduled_on DATE, \n\tinstallment_number INTEGER, \n\tinstallment_count INTEGER, \n\t"references" JSONB NOT NULL, \n\tattributes JSONB NOT NULL, \n\ttenant_id VARCHAR NOT NULL, \n\tstore_id VARCHAR NOT NULL, \n\tconnection_id VARCHAR NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(obligation_id) REFERENCES erp_obligations (id) ON DELETE CASCADE, \n\tFOREIGN KEY(tenant_id) REFERENCES tenants (id), \n\tFOREIGN KEY(store_id) REFERENCES stores (id), \n\tFOREIGN KEY(connection_id) REFERENCES connections (id), \n\tCONSTRAINT fk_erp_payment_components_scope FOREIGN KEY(connection_id, tenant_id, store_id) REFERENCES connections (id, tenant_id, store_id), \n\tCONSTRAINT fk_component_obligation_connection FOREIGN KEY(obligation_id, connection_id) REFERENCES erp_obligations (id, connection_id) ON DELETE CASCADE\n)'
    )
    op.execute(
        "CREATE INDEX ix_erp_payment_components_connection_id ON erp_payment_components (connection_id)"
    )
    op.execute(
        "CREATE INDEX ix_erp_payment_components_obligation_id ON erp_payment_components (obligation_id)"
    )
    op.execute(
        "CREATE INDEX ix_erp_payment_components_store_id ON erp_payment_components (store_id)"
    )
    op.execute(
        "CREATE INDEX ix_erp_payment_components_tenant_id ON erp_payment_components (tenant_id)"
    )
    op.execute("CREATE INDEX ix_erp_products_reference ON erp_products (reference)")
    op.execute(
        "CREATE INDEX ix_erp_products_offering_type ON erp_products (offering_type)"
    )
    op.execute(
        "CREATE INDEX ix_obligation_provision ON erp_obligations (connection_id, ((\"references\" -> 'provision') ->> 'external_id'))"
    )


def downgrade():
    raise RuntimeError(
        "Restore a verified backup; destructive downgrade is not automatic"
    )
