"""legacy (frozen schema, safe adoption of existing installations)."""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        "CREATE TABLE IF NOT EXISTS tenants (\n\tid VARCHAR NOT NULL, \n\tname VARCHAR NOT NULL, \n\tmodules JSON NOT NULL, \n\tPRIMARY KEY (id)\n)"
    )
    op.execute(
        "CREATE TABLE IF NOT EXISTS stores (\n\tid VARCHAR NOT NULL, \n\ttenant_id VARCHAR NOT NULL, \n\tname VARCHAR NOT NULL, \n\tslug VARCHAR NOT NULL, \n\ttimezone VARCHAR NOT NULL, \n\tsettings JSON NOT NULL, \n\tPRIMARY KEY (id), \n\tUNIQUE (slug), \n\tFOREIGN KEY(tenant_id) REFERENCES tenants (id)\n)"
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_stores_tenant_id ON stores (tenant_id)")
    op.execute(
        "CREATE TABLE IF NOT EXISTS connections (\n\tid VARCHAR NOT NULL, \n\ttenant_id VARCHAR NOT NULL, \n\tstore_id VARCHAR NOT NULL, \n\tprovider VARCHAR NOT NULL, \n\tbranch_id VARCHAR NOT NULL, \n\tcredentials VARCHAR NOT NULL, \n\tpaused BOOLEAN NOT NULL, \n\tstatus VARCHAR NOT NULL, \n\tinterval_seconds INTEGER NOT NULL, \n\tcheckpoints JSON NOT NULL, \n\tlast_sync TIMESTAMP WITH TIME ZONE, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(store_id) REFERENCES stores (id), \n\tFOREIGN KEY(tenant_id) REFERENCES tenants (id)\n)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_connections_tenant_id ON connections (tenant_id)"
    )
    op.execute(
        "CREATE TABLE IF NOT EXISTS events (\n\tid VARCHAR NOT NULL, \n\ttenant_id VARCHAR NOT NULL, \n\tstore_id VARCHAR NOT NULL, \n\tsubject VARCHAR NOT NULL, \n\tkind VARCHAR NOT NULL, \n\tdata JSON NOT NULL, \n\tidempotency_key VARCHAR NOT NULL, \n\tcreated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(store_id) REFERENCES stores (id), \n\tUNIQUE (tenant_id, idempotency_key), \n\tFOREIGN KEY(tenant_id) REFERENCES tenants (id)\n)"
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_events_store_id ON events (store_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_events_tenant_id ON events (tenant_id)")
    op.execute(
        "CREATE TABLE IF NOT EXISTS memberships (\n\tid VARCHAR NOT NULL, \n\tsubject VARCHAR NOT NULL, \n\tname VARCHAR NOT NULL, \n\ttenant_id VARCHAR NOT NULL, \n\tstore_id VARCHAR, \n\trole VARCHAR NOT NULL, \n\tpermissions JSON NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(store_id) REFERENCES stores (id), \n\tFOREIGN KEY(tenant_id) REFERENCES tenants (id), \n\tUNIQUE (subject, tenant_id, store_id)\n)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_memberships_subject ON memberships (subject)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_memberships_tenant_id ON memberships (tenant_id)"
    )
    op.execute(
        "CREATE TABLE IF NOT EXISTS records (\n\tid VARCHAR NOT NULL, \n\ttenant_id VARCHAR NOT NULL, \n\tstore_id VARCHAR NOT NULL, \n\tkind VARCHAR NOT NULL, \n\tsource_id VARCHAR NOT NULL, \n\tdata JSON NOT NULL, \n\tupdated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(store_id) REFERENCES stores (id), \n\tFOREIGN KEY(tenant_id) REFERENCES tenants (id), \n\tUNIQUE (tenant_id, store_id, kind, source_id)\n)"
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_records_kind ON records (kind)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_records_store_id ON records (store_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_records_tenant_id ON records (tenant_id)")
    op.execute(
        "CREATE TABLE IF NOT EXISTS jobs (\n\tid VARCHAR NOT NULL, \n\tconnection_id VARCHAR NOT NULL, \n\tstatus VARCHAR NOT NULL, \n\tattempts INTEGER NOT NULL, \n\tavailable_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\tstarted_at TIMESTAMP WITH TIME ZONE, \n\tfinished_at TIMESTAMP WITH TIME ZONE, \n\trows INTEGER NOT NULL, \n\terror VARCHAR, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(connection_id) REFERENCES connections (id)\n)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_jobs_connection_id ON jobs (connection_id)"
    )
    op.execute(
        "CREATE TABLE IF NOT EXISTS oauth_states (\n\tid VARCHAR NOT NULL, \n\tconnection_id VARCHAR NOT NULL, \n\tcreated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(connection_id) REFERENCES connections (id)\n)"
    )


def downgrade():
    raise RuntimeError(
        "Restore a verified backup; destructive ERP downgrade is not automatic"
    )
