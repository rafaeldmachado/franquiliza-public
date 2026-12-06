"""Bounded, scoped webhook ingress counters; no request payloads or secrets."""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        "CREATE INDEX ix_erp_job_last_started ON jobs (connection_id, started_at DESC, id DESC) WHERE started_at IS NOT NULL"
    )
    op.execute(
        "\nCREATE TABLE erp_webhook_receipt_counters (\n\tsubscription_id VARCHAR NOT NULL, \n\toutcome VARCHAR(40) NOT NULL, \n\thttp_status INTEGER NOT NULL, \n\tcount BIGINT NOT NULL, \n\tfirst_received_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\tlast_received_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\ttenant_id VARCHAR NOT NULL, \n\tstore_id VARCHAR NOT NULL, \n\tconnection_id VARCHAR NOT NULL, \n\tPRIMARY KEY (subscription_id, outcome), \n\tCONSTRAINT fk_webhook_counter_subscription FOREIGN KEY(subscription_id, connection_id) REFERENCES erp_webhook_subscriptions (id, connection_id), \n\tFOREIGN KEY(tenant_id) REFERENCES tenants (id), \n\tFOREIGN KEY(store_id) REFERENCES stores (id), \n\tFOREIGN KEY(connection_id) REFERENCES connections (id), \n\tCONSTRAINT fk_erp_webhook_receipt_counters_scope FOREIGN KEY(connection_id, tenant_id, store_id) REFERENCES connections (id, tenant_id, store_id)\n)\n\n"
    )
    op.execute(
        "CREATE INDEX ix_erp_webhook_receipt_counters_connection_id ON erp_webhook_receipt_counters (connection_id)"
    )
    op.execute(
        "CREATE INDEX ix_erp_webhook_receipt_counters_store_id ON erp_webhook_receipt_counters (store_id)"
    )
    op.execute(
        "CREATE INDEX ix_erp_webhook_receipt_counters_tenant_id ON erp_webhook_receipt_counters (tenant_id)"
    )


def downgrade():
    raise RuntimeError(
        "Restore a verified backup; destructive downgrade is not automatic"
    )
