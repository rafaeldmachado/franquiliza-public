"""erp_core (frozen schema, safe adoption of existing installations)."""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        "ALTER TABLE connections ADD COLUMN config JSON NOT NULL DEFAULT '{}'::json"
    )
    op.execute("ALTER TABLE jobs ADD COLUMN resource VARCHAR NOT NULL DEFAULT ''")
    op.execute("ALTER TABLE jobs ADD COLUMN lease_until TIMESTAMPTZ")
    op.execute(
        "WITH ranked AS (SELECT id, row_number() OVER (PARTITION BY connection_id,resource ORDER BY available_at,id) AS n FROM jobs WHERE status IN ('pending','running')) UPDATE jobs SET status='failed',error='superseded_by_migration' FROM ranked WHERE jobs.id=ranked.id AND ranked.n>1"
    )
    op.execute(
        "UPDATE jobs SET status='pending' WHERE status='running' AND lease_until IS NULL"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_erp_active_job ON jobs(connection_id,resource) WHERE status IN ('pending','running')"
    )
    op.execute("CREATE INDEX ix_erp_job_claim ON jobs(status,available_at,lease_until)")
    op.execute(
        "ALTER TABLE connections ADD CONSTRAINT uq_connection_scope UNIQUE (id,tenant_id,store_id)"
    )
    op.execute(
        "CREATE TABLE IF NOT EXISTS erp_rate_limits (\n\tid VARCHAR NOT NULL, \n\tnext_request_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\tblocked_until TIMESTAMP WITH TIME ZONE, \n\tPRIMARY KEY (id)\n)"
    )
    op.execute(
        "CREATE TABLE IF NOT EXISTS erp_source_records (\n\tid VARCHAR NOT NULL, \n\tresource VARCHAR NOT NULL, \n\texternal_id VARCHAR NOT NULL, \n\tpayload JSONB NOT NULL, \n\tpayload_hash VARCHAR NOT NULL, \n\tsource_updated_at TIMESTAMP WITH TIME ZONE, \n\tobserved_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\tschema_version INTEGER NOT NULL, \n\tmapping_version INTEGER NOT NULL, \n\tmapping_error VARCHAR, \n\ttenant_id VARCHAR NOT NULL, \n\tstore_id VARCHAR NOT NULL, \n\tconnection_id VARCHAR NOT NULL, \n\tPRIMARY KEY (id), \n\tUNIQUE (connection_id, resource, external_id), \n\tCONSTRAINT uq_source_connection UNIQUE (id, connection_id), \n\tFOREIGN KEY(tenant_id) REFERENCES tenants (id), \n\tFOREIGN KEY(store_id) REFERENCES stores (id), \n\tFOREIGN KEY(connection_id) REFERENCES connections (id), \n\tCONSTRAINT fk_erp_source_records_scope FOREIGN KEY(connection_id, tenant_id, store_id) REFERENCES connections (id, tenant_id, store_id)\n)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_source_records_connection_id ON erp_source_records (connection_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_source_records_store_id ON erp_source_records (store_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_source_records_tenant_id ON erp_source_records (tenant_id)"
    )
    op.execute(
        'CREATE TABLE IF NOT EXISTS erp_sync_streams (\n\tid VARCHAR NOT NULL, \n\tresource VARCHAR NOT NULL, \n\twatermark TIMESTAMP WITH TIME ZONE, \n\tcycle_started_at TIMESTAMP WITH TIME ZONE, \n\tcursor JSONB NOT NULL, \n\t"offset" INTEGER NOT NULL, \n\tstatus VARCHAR NOT NULL, \n\tnext_poll_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\tlast_success_at TIMESTAMP WITH TIME ZONE, \n\trows INTEGER NOT NULL, \n\terror VARCHAR, \n\tlast_page_hash VARCHAR, \n\tquarantine_count INTEGER NOT NULL, \n\ttenant_id VARCHAR NOT NULL, \n\tstore_id VARCHAR NOT NULL, \n\tconnection_id VARCHAR NOT NULL, \n\tPRIMARY KEY (id), \n\tUNIQUE (connection_id, resource), \n\tFOREIGN KEY(tenant_id) REFERENCES tenants (id), \n\tFOREIGN KEY(store_id) REFERENCES stores (id), \n\tFOREIGN KEY(connection_id) REFERENCES connections (id), \n\tCONSTRAINT fk_erp_sync_streams_scope FOREIGN KEY(connection_id, tenant_id, store_id) REFERENCES connections (id, tenant_id, store_id)\n)'
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_sync_streams_connection_id ON erp_sync_streams (connection_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_sync_streams_next_poll_at ON erp_sync_streams (next_poll_at)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_sync_streams_store_id ON erp_sync_streams (store_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_sync_streams_tenant_id ON erp_sync_streams (tenant_id)"
    )
    op.execute(
        "CREATE TABLE IF NOT EXISTS erp_documents (\n\tkind VARCHAR NOT NULL, \n\toperation VARCHAR, \n\tdirection VARCHAR NOT NULL, \n\tstatus VARCHAR NOT NULL, \n\tsource_status VARCHAR, \n\tnumber VARCHAR, \n\tbusiness_date DATE, \n\toccurred_at TIMESTAMP WITH TIME ZONE, \n\tcurrency VARCHAR(3) NOT NULL, \n\ttotal NUMERIC(28, 8), \n\tdiscount NUMERIC(28, 8), \n\ttax NUMERIC(28, 8), \n\tparty_external_id VARCHAR, \n\tlocation_external_id VARCHAR, \n\tfiscal_key VARCHAR, \n\tid VARCHAR NOT NULL, \n\tattributes JSONB NOT NULL, \n\t\"references\" JSONB NOT NULL, \n\tupdated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\ttenant_id VARCHAR NOT NULL, \n\tstore_id VARCHAR NOT NULL, \n\tconnection_id VARCHAR NOT NULL, \n\tPRIMARY KEY (id), \n\tCHECK (direction IN ('inbound','outbound','none')), \n\tFOREIGN KEY(id) REFERENCES erp_source_records (id), \n\tFOREIGN KEY(tenant_id) REFERENCES tenants (id), \n\tFOREIGN KEY(store_id) REFERENCES stores (id), \n\tFOREIGN KEY(connection_id) REFERENCES connections (id), \n\tCONSTRAINT fk_erp_documents_scope FOREIGN KEY(connection_id, tenant_id, store_id) REFERENCES connections (id, tenant_id, store_id), \n\tCONSTRAINT fk_erp_documents_source FOREIGN KEY(id, connection_id) REFERENCES erp_source_records (id, connection_id), \n\tCONSTRAINT uq_erp_documents_connection UNIQUE (id, connection_id)\n)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_documents_connection_id ON erp_documents (connection_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_documents_fiscal_key ON erp_documents (fiscal_key)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_documents_kind ON erp_documents (kind)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_documents_party_external_id ON erp_documents (party_external_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_documents_scope_kind_date ON erp_documents (tenant_id, store_id, kind, business_date, id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_documents_store_id ON erp_documents (store_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_documents_tenant_id ON erp_documents (tenant_id)"
    )
    op.execute(
        'CREATE TABLE IF NOT EXISTS erp_inventory_balances (\n\tproduct_external_id VARCHAR NOT NULL, \n\tlocation_external_id VARCHAR NOT NULL, \n\tbalance_type VARCHAR NOT NULL, \n\tas_of DATE, \n\ton_hand NUMERIC(28, 8), \n\treserved NUMERIC(28, 8), \n\tin_transit NUMERIC(28, 8), \n\tavailable NUMERIC(28, 8), \n\tminimum NUMERIC(28, 8), \n\tmaximum NUMERIC(28, 8), \n\tid VARCHAR NOT NULL, \n\tattributes JSONB NOT NULL, \n\t"references" JSONB NOT NULL, \n\tupdated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\ttenant_id VARCHAR NOT NULL, \n\tstore_id VARCHAR NOT NULL, \n\tconnection_id VARCHAR NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(id) REFERENCES erp_source_records (id), \n\tFOREIGN KEY(tenant_id) REFERENCES tenants (id), \n\tFOREIGN KEY(store_id) REFERENCES stores (id), \n\tFOREIGN KEY(connection_id) REFERENCES connections (id), \n\tCONSTRAINT fk_erp_inventory_balances_scope FOREIGN KEY(connection_id, tenant_id, store_id) REFERENCES connections (id, tenant_id, store_id), \n\tCONSTRAINT fk_erp_inventory_balances_source FOREIGN KEY(id, connection_id) REFERENCES erp_source_records (id, connection_id)\n)'
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_balance_product_location ON erp_inventory_balances (connection_id, product_external_id, location_external_id, as_of)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_inventory_balances_connection_id ON erp_inventory_balances (connection_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_inventory_balances_store_id ON erp_inventory_balances (store_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_inventory_balances_tenant_id ON erp_inventory_balances (tenant_id)"
    )
    op.execute(
        'CREATE TABLE IF NOT EXISTS erp_locations (\n\tname VARCHAR NOT NULL, \n\ttax_id VARCHAR, \n\tlocation_type VARCHAR NOT NULL, \n\tid VARCHAR NOT NULL, \n\tattributes JSONB NOT NULL, \n\t"references" JSONB NOT NULL, \n\tupdated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\ttenant_id VARCHAR NOT NULL, \n\tstore_id VARCHAR NOT NULL, \n\tconnection_id VARCHAR NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(id) REFERENCES erp_source_records (id), \n\tFOREIGN KEY(tenant_id) REFERENCES tenants (id), \n\tFOREIGN KEY(store_id) REFERENCES stores (id), \n\tFOREIGN KEY(connection_id) REFERENCES connections (id), \n\tCONSTRAINT fk_erp_locations_scope FOREIGN KEY(connection_id, tenant_id, store_id) REFERENCES connections (id, tenant_id, store_id), \n\tCONSTRAINT fk_erp_locations_source FOREIGN KEY(id, connection_id) REFERENCES erp_source_records (id, connection_id)\n)'
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_locations_connection_id ON erp_locations (connection_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_locations_store_id ON erp_locations (store_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_locations_tenant_id ON erp_locations (tenant_id)"
    )
    op.execute(
        "CREATE TABLE IF NOT EXISTS erp_obligations (\n\tdirection VARCHAR NOT NULL, \n\tparty_external_id VARCHAR, \n\tlocation_external_id VARCHAR, \n\tdocument_number VARCHAR, \n\tinstallment_number INTEGER, \n\tinstallment_count INTEGER, \n\tissued_on DATE, \n\tdue_date DATE, \n\tcurrency VARCHAR(3) NOT NULL, \n\tprincipal NUMERIC(28, 8) NOT NULL, \n\tsettled_amount NUMERIC(28, 8), \n\toutstanding NUMERIC(28, 8), \n\tstatus VARCHAR NOT NULL, \n\tid VARCHAR NOT NULL, \n\tattributes JSONB NOT NULL, \n\t\"references\" JSONB NOT NULL, \n\tupdated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\ttenant_id VARCHAR NOT NULL, \n\tstore_id VARCHAR NOT NULL, \n\tconnection_id VARCHAR NOT NULL, \n\tPRIMARY KEY (id), \n\tCHECK (direction IN ('receivable','payable')), \n\tFOREIGN KEY(id) REFERENCES erp_source_records (id), \n\tFOREIGN KEY(tenant_id) REFERENCES tenants (id), \n\tFOREIGN KEY(store_id) REFERENCES stores (id), \n\tFOREIGN KEY(connection_id) REFERENCES connections (id), \n\tCONSTRAINT fk_erp_obligations_scope FOREIGN KEY(connection_id, tenant_id, store_id) REFERENCES connections (id, tenant_id, store_id), \n\tCONSTRAINT fk_erp_obligations_source FOREIGN KEY(id, connection_id) REFERENCES erp_source_records (id, connection_id), \n\tCONSTRAINT uq_erp_obligations_connection UNIQUE (id, connection_id)\n)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_obligation_due ON erp_obligations (tenant_id, store_id, direction, due_date, id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_obligations_connection_id ON erp_obligations (connection_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_obligations_store_id ON erp_obligations (store_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_obligations_tenant_id ON erp_obligations (tenant_id)"
    )
    op.execute(
        'CREATE TABLE IF NOT EXISTS erp_parties (\n\tname VARCHAR NOT NULL, \n\ttax_id VARCHAR, \n\troles JSONB NOT NULL, \n\tid VARCHAR NOT NULL, \n\tattributes JSONB NOT NULL, \n\t"references" JSONB NOT NULL, \n\tupdated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\ttenant_id VARCHAR NOT NULL, \n\tstore_id VARCHAR NOT NULL, \n\tconnection_id VARCHAR NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(id) REFERENCES erp_source_records (id), \n\tFOREIGN KEY(tenant_id) REFERENCES tenants (id), \n\tFOREIGN KEY(store_id) REFERENCES stores (id), \n\tFOREIGN KEY(connection_id) REFERENCES connections (id), \n\tCONSTRAINT fk_erp_parties_scope FOREIGN KEY(connection_id, tenant_id, store_id) REFERENCES connections (id, tenant_id, store_id), \n\tCONSTRAINT fk_erp_parties_source FOREIGN KEY(id, connection_id) REFERENCES erp_source_records (id, connection_id)\n)'
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_parties_connection_id ON erp_parties (connection_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_parties_store_id ON erp_parties (store_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_parties_tax_id ON erp_parties (tax_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_parties_tenant_id ON erp_parties (tenant_id)"
    )
    op.execute(
        "CREATE TABLE IF NOT EXISTS erp_payments (\n\tdirection VARCHAR NOT NULL, \n\tcurrency VARCHAR(3) NOT NULL, \n\tamount NUMERIC(28, 8) NOT NULL, \n\toccurred_at TIMESTAMP WITH TIME ZONE, \n\tstatus VARCHAR NOT NULL, \n\tmethod VARCHAR, \n\taccount_external_id VARCHAR, \n\tparty_external_id VARCHAR, \n\tid VARCHAR NOT NULL, \n\tattributes JSONB NOT NULL, \n\t\"references\" JSONB NOT NULL, \n\tupdated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\ttenant_id VARCHAR NOT NULL, \n\tstore_id VARCHAR NOT NULL, \n\tconnection_id VARCHAR NOT NULL, \n\tPRIMARY KEY (id), \n\tCHECK (direction IN ('incoming','outgoing')), \n\tFOREIGN KEY(id) REFERENCES erp_source_records (id), \n\tFOREIGN KEY(tenant_id) REFERENCES tenants (id), \n\tFOREIGN KEY(store_id) REFERENCES stores (id), \n\tFOREIGN KEY(connection_id) REFERENCES connections (id), \n\tCONSTRAINT fk_erp_payments_scope FOREIGN KEY(connection_id, tenant_id, store_id) REFERENCES connections (id, tenant_id, store_id), \n\tCONSTRAINT fk_erp_payments_source FOREIGN KEY(id, connection_id) REFERENCES erp_source_records (id, connection_id), \n\tCONSTRAINT uq_erp_payments_connection UNIQUE (id, connection_id)\n)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_payments_connection_id ON erp_payments (connection_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_payments_store_id ON erp_payments (store_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_payments_tenant_id ON erp_payments (tenant_id)"
    )
    op.execute(
        'CREATE TABLE IF NOT EXISTS erp_prices (\n\tproduct_external_id VARCHAR NOT NULL, \n\tprice_list_external_id VARCHAR NOT NULL, \n\tcurrency VARCHAR(3) NOT NULL, \n\tamount NUMERIC(28, 8), \n\tactive BOOLEAN, \n\tid VARCHAR NOT NULL, \n\tattributes JSONB NOT NULL, \n\t"references" JSONB NOT NULL, \n\tupdated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\ttenant_id VARCHAR NOT NULL, \n\tstore_id VARCHAR NOT NULL, \n\tconnection_id VARCHAR NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(id) REFERENCES erp_source_records (id), \n\tFOREIGN KEY(tenant_id) REFERENCES tenants (id), \n\tFOREIGN KEY(store_id) REFERENCES stores (id), \n\tFOREIGN KEY(connection_id) REFERENCES connections (id), \n\tCONSTRAINT fk_erp_prices_scope FOREIGN KEY(connection_id, tenant_id, store_id) REFERENCES connections (id, tenant_id, store_id), \n\tCONSTRAINT fk_erp_prices_source FOREIGN KEY(id, connection_id) REFERENCES erp_source_records (id, connection_id)\n)'
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_prices_connection_id ON erp_prices (connection_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_prices_product_external_id ON erp_prices (product_external_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_prices_store_id ON erp_prices (store_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_prices_tenant_id ON erp_prices (tenant_id)"
    )
    op.execute(
        'CREATE TABLE IF NOT EXISTS erp_products (\n\tname VARCHAR NOT NULL, \n\tsku VARCHAR, \n\tbarcode VARCHAR, \n\tunit VARCHAR, \n\tactive BOOLEAN, \n\tstock_control VARCHAR, \n\tparent_external_id VARCHAR, \n\tid VARCHAR NOT NULL, \n\tattributes JSONB NOT NULL, \n\t"references" JSONB NOT NULL, \n\tupdated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\ttenant_id VARCHAR NOT NULL, \n\tstore_id VARCHAR NOT NULL, \n\tconnection_id VARCHAR NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(id) REFERENCES erp_source_records (id), \n\tFOREIGN KEY(tenant_id) REFERENCES tenants (id), \n\tFOREIGN KEY(store_id) REFERENCES stores (id), \n\tFOREIGN KEY(connection_id) REFERENCES connections (id), \n\tCONSTRAINT fk_erp_products_scope FOREIGN KEY(connection_id, tenant_id, store_id) REFERENCES connections (id, tenant_id, store_id), \n\tCONSTRAINT fk_erp_products_source FOREIGN KEY(id, connection_id) REFERENCES erp_source_records (id, connection_id)\n)'
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_products_barcode ON erp_products (barcode)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_products_connection_id ON erp_products (connection_id)"
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_erp_products_sku ON erp_products (sku)")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_products_store_id ON erp_products (store_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_products_tenant_id ON erp_products (tenant_id)"
    )
    op.execute(
        'CREATE TABLE IF NOT EXISTS erp_reservations (\n\tproduct_external_id VARCHAR NOT NULL, \n\tlocation_external_id VARCHAR NOT NULL, \n\tquantity NUMERIC(28, 8) NOT NULL, \n\tactive BOOLEAN NOT NULL, \n\tdeleted BOOLEAN NOT NULL, \n\texpires_at TIMESTAMP WITH TIME ZONE, \n\tid VARCHAR NOT NULL, \n\tattributes JSONB NOT NULL, \n\t"references" JSONB NOT NULL, \n\tupdated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\ttenant_id VARCHAR NOT NULL, \n\tstore_id VARCHAR NOT NULL, \n\tconnection_id VARCHAR NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(id) REFERENCES erp_source_records (id), \n\tFOREIGN KEY(tenant_id) REFERENCES tenants (id), \n\tFOREIGN KEY(store_id) REFERENCES stores (id), \n\tFOREIGN KEY(connection_id) REFERENCES connections (id), \n\tCONSTRAINT fk_erp_reservations_scope FOREIGN KEY(connection_id, tenant_id, store_id) REFERENCES connections (id, tenant_id, store_id), \n\tCONSTRAINT fk_erp_reservations_source FOREIGN KEY(id, connection_id) REFERENCES erp_source_records (id, connection_id)\n)'
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_reservations_connection_id ON erp_reservations (connection_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_reservations_store_id ON erp_reservations (store_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_reservations_tenant_id ON erp_reservations (tenant_id)"
    )
    op.execute(
        "CREATE TABLE IF NOT EXISTS erp_source_revisions (\n\tid VARCHAR NOT NULL, \n\tsource_id VARCHAR NOT NULL, \n\tpayload_hash VARCHAR NOT NULL, \n\tpayload JSONB NOT NULL, \n\tobserved_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\ttenant_id VARCHAR NOT NULL, \n\tstore_id VARCHAR NOT NULL, \n\tconnection_id VARCHAR NOT NULL, \n\tPRIMARY KEY (id), \n\tUNIQUE (source_id, payload_hash), \n\tFOREIGN KEY(source_id) REFERENCES erp_source_records (id), \n\tFOREIGN KEY(tenant_id) REFERENCES tenants (id), \n\tFOREIGN KEY(store_id) REFERENCES stores (id), \n\tFOREIGN KEY(connection_id) REFERENCES connections (id), \n\tCONSTRAINT fk_erp_source_revisions_scope FOREIGN KEY(connection_id, tenant_id, store_id) REFERENCES connections (id, tenant_id, store_id), \n\tCONSTRAINT fk_revision_source_connection FOREIGN KEY(source_id, connection_id) REFERENCES erp_source_records (id, connection_id)\n)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_source_revisions_connection_id ON erp_source_revisions (connection_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_source_revisions_source_id ON erp_source_revisions (source_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_source_revisions_store_id ON erp_source_revisions (store_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_source_revisions_tenant_id ON erp_source_revisions (tenant_id)"
    )
    op.execute(
        'CREATE TABLE IF NOT EXISTS erp_document_lines (\n\tid VARCHAR NOT NULL, \n\tdocument_id VARCHAR NOT NULL, \n\tline_key VARCHAR NOT NULL, \n\tproduct_external_id VARCHAR, \n\tdescription VARCHAR, \n\tunit VARCHAR, \n\tquantity NUMERIC(28, 8), \n\tunit_price NUMERIC(28, 8), \n\ttotal NUMERIC(28, 8), \n\tdiscount NUMERIC(28, 8), \n\tcost NUMERIC(28, 8), \n\tseller_external_id VARCHAR, \n\tattributes JSONB NOT NULL, \n\t"references" JSONB NOT NULL, \n\ttenant_id VARCHAR NOT NULL, \n\tstore_id VARCHAR NOT NULL, \n\tconnection_id VARCHAR NOT NULL, \n\tPRIMARY KEY (id), \n\tUNIQUE (document_id, line_key), \n\tFOREIGN KEY(document_id) REFERENCES erp_documents (id) ON DELETE CASCADE, \n\tFOREIGN KEY(tenant_id) REFERENCES tenants (id), \n\tFOREIGN KEY(store_id) REFERENCES stores (id), \n\tFOREIGN KEY(connection_id) REFERENCES connections (id), \n\tCONSTRAINT fk_erp_document_lines_scope FOREIGN KEY(connection_id, tenant_id, store_id) REFERENCES connections (id, tenant_id, store_id), \n\tCONSTRAINT fk_line_document_connection FOREIGN KEY(document_id, connection_id) REFERENCES erp_documents (id, connection_id) ON DELETE CASCADE\n)'
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_document_lines_connection_id ON erp_document_lines (connection_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_document_lines_document_id ON erp_document_lines (document_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_document_lines_product_external_id ON erp_document_lines (product_external_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_document_lines_seller_external_id ON erp_document_lines (seller_external_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_document_lines_store_id ON erp_document_lines (store_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_document_lines_tenant_id ON erp_document_lines (tenant_id)"
    )
    op.execute(
        "CREATE TABLE IF NOT EXISTS erp_settlements (\n\tid VARCHAR NOT NULL, \n\tobligation_id VARCHAR NOT NULL, \n\tsettled_on DATE, \n\tamount NUMERIC(28, 8), \n\tpayment_id VARCHAR, \n\tprincipal_amount NUMERIC(28, 8), \n\tinterest_amount NUMERIC(28, 8), \n\tdiscount_amount NUMERIC(28, 8), \n\tfee_amount NUMERIC(28, 8), \n\tcomposition JSONB NOT NULL, \n\tattributes JSONB NOT NULL, \n\ttenant_id VARCHAR NOT NULL, \n\tstore_id VARCHAR NOT NULL, \n\tconnection_id VARCHAR NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(obligation_id) REFERENCES erp_obligations (id) ON DELETE CASCADE, \n\tFOREIGN KEY(payment_id) REFERENCES erp_payments (id), \n\tFOREIGN KEY(tenant_id) REFERENCES tenants (id), \n\tFOREIGN KEY(store_id) REFERENCES stores (id), \n\tFOREIGN KEY(connection_id) REFERENCES connections (id), \n\tCONSTRAINT fk_erp_settlements_scope FOREIGN KEY(connection_id, tenant_id, store_id) REFERENCES connections (id, tenant_id, store_id), \n\tCONSTRAINT fk_settlement_obligation_connection FOREIGN KEY(obligation_id, connection_id) REFERENCES erp_obligations (id, connection_id) ON DELETE CASCADE, \n\tCONSTRAINT fk_settlement_payment_connection FOREIGN KEY(payment_id, connection_id) REFERENCES erp_payments (id, connection_id)\n)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_settlements_connection_id ON erp_settlements (connection_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_settlements_obligation_id ON erp_settlements (obligation_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_settlements_payment_id ON erp_settlements (payment_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_settlements_store_id ON erp_settlements (store_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_settlements_tenant_id ON erp_settlements (tenant_id)"
    )

    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_erp_return_inbound_reference ON erp_documents (connection_id, ((\"references\"['inbound_movement']) ->> 'external_id')) WHERE kind = 'sales_return'"
    )


def downgrade():
    raise RuntimeError(
        "Restore a verified backup; destructive ERP downgrade is not automatic"
    )
