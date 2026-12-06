"""Bank observations and grain-aware inventory statistics; frozen, additive DDL."""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        "ALTER TABLE stores ADD CONSTRAINT uq_store_tenant UNIQUE (id,tenant_id)"
    )
    op.execute(
        "ALTER TABLE erp_payments ADD CONSTRAINT uq_bank_payment_scope UNIQUE (id,tenant_id)"
    )
    op.execute(
        "ALTER TABLE erp_payment_components ADD CONSTRAINT uq_bank_component_scope UNIQUE (id,tenant_id)"
    )
    op.execute(
        "ALTER TABLE erp_payments ADD CONSTRAINT uq_bank_payment_store_scope UNIQUE (id,store_id,tenant_id)"
    )
    op.execute(
        "ALTER TABLE erp_payment_components ADD CONSTRAINT uq_bank_component_store_scope UNIQUE (id,store_id,tenant_id)"
    )
    op.execute(
        "\nCREATE TABLE erp_bank_accounts (\n\tid VARCHAR NOT NULL, \n\ttenant_id VARCHAR NOT NULL, \n\tprovider VARCHAR NOT NULL, \n\texternal_reference VARCHAR, \n\tlabel VARCHAR NOT NULL, \n\tcurrency VARCHAR(3) NOT NULL, \n\taccount_type VARCHAR NOT NULL, \n\tattributes JSONB NOT NULL, \n\tPRIMARY KEY (id), \n\tUNIQUE (id, tenant_id), \n\tFOREIGN KEY(tenant_id) REFERENCES tenants (id)\n)\n\n"
    )
    op.execute(
        "CREATE INDEX ix_erp_bank_accounts_tenant_id ON erp_bank_accounts (tenant_id)"
    )
    op.execute(
        "\nCREATE TABLE erp_bank_account_allocations (\n\tid VARCHAR NOT NULL, \n\ttenant_id VARCHAR NOT NULL, \n\taccount_id VARCHAR NOT NULL, \n\tstore_id VARCHAR NOT NULL, \n\tfraction NUMERIC(12, 10) NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(account_id, tenant_id) REFERENCES erp_bank_accounts (id, tenant_id), \n\tFOREIGN KEY(store_id, tenant_id) REFERENCES stores (id, tenant_id), \n\tUNIQUE (account_id, store_id), \n\tUNIQUE (account_id, store_id, tenant_id), \n\tCHECK (fraction > 0 AND fraction <= 1), \n\tFOREIGN KEY(tenant_id) REFERENCES tenants (id)\n)\n\n"
    )
    op.execute(
        "CREATE INDEX ix_erp_bank_account_allocations_account_id ON erp_bank_account_allocations (account_id)"
    )
    op.execute(
        "CREATE INDEX ix_erp_bank_account_allocations_store_id ON erp_bank_account_allocations (store_id)"
    )
    op.execute(
        "CREATE INDEX ix_erp_bank_account_allocations_tenant_id ON erp_bank_account_allocations (tenant_id)"
    )
    op.execute(
        "\nCREATE TABLE erp_bank_balances (\n\tid VARCHAR NOT NULL, \n\ttenant_id VARCHAR NOT NULL, \n\taccount_id VARCHAR NOT NULL, \n\tas_of TIMESTAMP WITH TIME ZONE NOT NULL, \n\tkind VARCHAR NOT NULL, \n\tamount NUMERIC(28, 8) NOT NULL, \n\tposition VARCHAR NOT NULL, \n\tincludes_credit_limit BOOLEAN, \n\tconfirmed BOOLEAN NOT NULL, \n\texternal_reference VARCHAR NOT NULL, \n\tobserved_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\tattributes JSONB NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(account_id, tenant_id) REFERENCES erp_bank_accounts (id, tenant_id), \n\tUNIQUE (account_id, as_of, kind, external_reference), \n\tFOREIGN KEY(tenant_id) REFERENCES tenants (id)\n)\n\n"
    )
    op.execute(
        "CREATE INDEX ix_bank_balance_asof ON erp_bank_balances (account_id, as_of)"
    )
    op.execute(
        "CREATE INDEX ix_erp_bank_balances_tenant_id ON erp_bank_balances (tenant_id)"
    )
    op.execute(
        "\nCREATE TABLE erp_bank_statements (\n\tid VARCHAR NOT NULL, \n\ttenant_id VARCHAR NOT NULL, \n\taccount_id VARCHAR NOT NULL, \n\tcontent_hash VARCHAR NOT NULL, \n\tcoverage_start DATE NOT NULL, \n\tcoverage_end DATE NOT NULL, \n\tcomplete BOOLEAN NOT NULL, \n\tobserved_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\tpayload JSONB NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(account_id, tenant_id) REFERENCES erp_bank_accounts (id, tenant_id), \n\tUNIQUE (account_id, content_hash), \n\tUNIQUE (id, account_id, tenant_id), \n\tCHECK (coverage_end >= coverage_start), \n\tFOREIGN KEY(tenant_id) REFERENCES tenants (id)\n)\n\n"
    )
    op.execute(
        "CREATE INDEX ix_erp_bank_statements_account_id ON erp_bank_statements (account_id)"
    )
    op.execute(
        "CREATE INDEX ix_erp_bank_statements_tenant_id ON erp_bank_statements (tenant_id)"
    )
    op.execute(
        "\nCREATE TABLE erp_bank_transactions (\n\tid VARCHAR NOT NULL, \n\ttenant_id VARCHAR NOT NULL, \n\taccount_id VARCHAR NOT NULL, \n\tstatement_id VARCHAR NOT NULL, \n\texternal_reference VARCHAR NOT NULL, \n\tbooked_on DATE NOT NULL, \n\tvalue_on DATE, \n\tsigned_amount NUMERIC(28, 8) NOT NULL, \n\tstatus VARCHAR NOT NULL, \n\tcategory VARCHAR, \n\treversal_of_id VARCHAR, \n\tattributes JSONB NOT NULL, \n\tobserved_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(account_id, tenant_id) REFERENCES erp_bank_accounts (id, tenant_id), \n\tFOREIGN KEY(statement_id, account_id, tenant_id) REFERENCES erp_bank_statements (id, account_id, tenant_id), \n\tUNIQUE (account_id, external_reference), \n\tUNIQUE (id, tenant_id), \n\tUNIQUE (id, account_id, tenant_id), \n\tFOREIGN KEY(reversal_of_id, account_id, tenant_id) REFERENCES erp_bank_transactions (id, account_id, tenant_id), \n\tFOREIGN KEY(tenant_id) REFERENCES tenants (id), \n\tFOREIGN KEY(reversal_of_id) REFERENCES erp_bank_transactions (id)\n)\n\n"
    )
    op.execute(
        "CREATE INDEX ix_bank_transaction_date ON erp_bank_transactions (account_id, booked_on, id)"
    )
    op.execute(
        "CREATE INDEX ix_erp_bank_transactions_tenant_id ON erp_bank_transactions (tenant_id)"
    )
    op.execute(
        '\nCREATE TABLE erp_inventory_aggregates (\n\tlocation_external_id VARCHAR NOT NULL, \n\tgrain_key VARCHAR NOT NULL, \n\tdimensions JSONB NOT NULL, \n\tas_of DATE NOT NULL, \n\tstatistic VARCHAR NOT NULL, \n\tquantity_kind VARCHAR NOT NULL, \n\tquantity NUMERIC(28, 8) NOT NULL, \n\tunit VARCHAR, \n\tid VARCHAR NOT NULL, \n\tattributes JSONB NOT NULL, \n\t"references" JSONB NOT NULL, \n\tupdated_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\ttenant_id VARCHAR NOT NULL, \n\tstore_id VARCHAR NOT NULL, \n\tconnection_id VARCHAR NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(id) REFERENCES erp_source_records (id), \n\tFOREIGN KEY(tenant_id) REFERENCES tenants (id), \n\tFOREIGN KEY(store_id) REFERENCES stores (id), \n\tFOREIGN KEY(connection_id) REFERENCES connections (id), \n\tCONSTRAINT fk_erp_inventory_aggregates_scope FOREIGN KEY(connection_id, tenant_id, store_id) REFERENCES connections (id, tenant_id, store_id), \n\tCONSTRAINT fk_erp_inventory_aggregates_source FOREIGN KEY(id, connection_id) REFERENCES erp_source_records (id, connection_id)\n)\n\n'
    )
    op.execute(
        "CREATE INDEX ix_erp_inventory_aggregates_connection_id ON erp_inventory_aggregates (connection_id)"
    )
    op.execute(
        "CREATE INDEX ix_erp_inventory_aggregates_store_id ON erp_inventory_aggregates (store_id)"
    )
    op.execute(
        "CREATE INDEX ix_erp_inventory_aggregates_tenant_id ON erp_inventory_aggregates (tenant_id)"
    )
    op.execute(
        "CREATE INDEX ix_inventory_aggregate_date ON erp_inventory_aggregates (connection_id, as_of, grain_key)"
    )
    op.execute(
        "\nCREATE TABLE erp_bank_reconciliations (\n\tid VARCHAR NOT NULL, \n\ttenant_id VARCHAR NOT NULL, \n\tstore_id VARCHAR NOT NULL, \n\taccount_id VARCHAR NOT NULL, \n\ttransaction_id VARCHAR NOT NULL, \n\tpayment_id VARCHAR, \n\tpayment_component_id VARCHAR, \n\tamount NUMERIC(28, 8) NOT NULL, \n\tstatus VARCHAR NOT NULL, \n\tmethod VARCHAR NOT NULL, \n\tconfirmed_by VARCHAR, \n\tconfirmed_at TIMESTAMP WITH TIME ZONE, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(transaction_id, account_id, tenant_id) REFERENCES erp_bank_transactions (id, account_id, tenant_id), \n\tFOREIGN KEY(account_id, store_id, tenant_id) REFERENCES erp_bank_account_allocations (account_id, store_id, tenant_id), \n\tFOREIGN KEY(payment_id, store_id, tenant_id) REFERENCES erp_payments (id, store_id, tenant_id), \n\tFOREIGN KEY(payment_component_id, store_id, tenant_id) REFERENCES erp_payment_components (id, store_id, tenant_id), \n\tUNIQUE (transaction_id, payment_id), \n\tUNIQUE (transaction_id, payment_component_id), \n\tCHECK ((payment_id IS NULL) <> (payment_component_id IS NULL)), \n\tCHECK (amount > 0), \n\tCHECK (status <> 'confirmed' OR (confirmed_by IS NOT NULL AND confirmed_at IS NOT NULL)), \n\tFOREIGN KEY(tenant_id) REFERENCES tenants (id)\n)\n\n"
    )
    op.execute(
        "CREATE INDEX ix_erp_bank_reconciliations_account_id ON erp_bank_reconciliations (account_id)"
    )
    op.execute(
        "CREATE INDEX ix_erp_bank_reconciliations_store_id ON erp_bank_reconciliations (store_id)"
    )
    op.execute(
        "CREATE INDEX ix_erp_bank_reconciliations_tenant_id ON erp_bank_reconciliations (tenant_id)"
    )
    op.execute(
        "CREATE INDEX ix_erp_bank_reconciliations_transaction_id ON erp_bank_reconciliations (transaction_id)"
    )


def downgrade():
    raise RuntimeError(
        "Restore a verified backup; destructive downgrade is not automatic"
    )
