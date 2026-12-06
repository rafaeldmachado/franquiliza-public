"""Scoped bank facts projected once per DuckDB generation; legacy aliases prevent duplication."""

FINANCE = """WITH scoped AS (
 SELECT t.id,t.account_id,t.external_reference,t.booked_on,t.signed_amount,t.status,t.category,t.observed_at,a.currency,s.fraction,a.attributes->>'history_basis' AS history_basis
 FROM erp_bank_transactions t JOIN erp_bank_account_allocations s ON s.account_id=t.account_id AND s.tenant_id=t.tenant_id
 JOIN erp_bank_accounts a ON a.id=t.account_id AND a.tenant_id=t.tenant_id
 WHERE s.tenant_id=:tenant AND s.store_id=:store AND a.account_type IN ('deposit','cash') AND t.status IN ('posted','confirmed','reconciled')
), days AS (
 SELECT account_id,currency,fraction,booked_on,sum(signed_amount) AS delta,max(observed_at) AS observed_at
 FROM scoped WHERE history_basis='owner_declared_whole_history'
 GROUP BY account_id,currency,fraction,booked_on
)
SELECT d.id,d.entry_type,d.direction,d.currency,d.amount,d.business_date,d.status,d.description,
 d.attributes->>'account_id',d.external_reference,d.updated_at
 FROM erp_finance_entries d WHERE d.tenant_id=:tenant AND d.store_id=:store
 AND NOT EXISTS (
 SELECT 1 FROM erp_bank_accounts a JOIN erp_bank_account_allocations s ON s.account_id=a.id AND s.tenant_id=a.tenant_id
 WHERE s.tenant_id=d.tenant_id AND s.store_id=d.store_id
 AND a.attributes->'legacy_account_ids' ? (d.attributes->>'account_id')
 AND d.entry_type IN ('bank_transaction','bank_daily_flow','bank_balance'))
UNION ALL
SELECT id,'bank_transaction',CASE WHEN signed_amount>=0 THEN 'incoming' ELSE 'outgoing' END,currency,
 abs(signed_amount)*fraction,booked_on,status,coalesce(category,'Movimento bancário'),account_id,external_reference,observed_at FROM scoped
UNION ALL
SELECT b.id,'bank_balance','none',a.currency,b.amount*s.fraction,timezone(:timezone,b.as_of)::date,
 CASE WHEN b.confirmed THEN 'confirmed' ELSE 'reconstructed' END,
 'Saldo escriturado',b.account_id,b.external_reference,b.observed_at
 FROM erp_bank_balances b JOIN erp_bank_account_allocations s ON s.account_id=b.account_id AND s.tenant_id=b.tenant_id
 JOIN erp_bank_accounts a ON a.id=b.account_id AND a.tenant_id=b.tenant_id
 WHERE s.tenant_id=:tenant AND s.store_id=:store AND a.account_type IN ('deposit','cash') AND b.kind='booked' AND b.position='closing'
 AND (b.confirmed OR b.attributes->>'basis'='complete_transaction_history')
UNION ALL
SELECT account_id||':'||booked_on::text,'bank_balance_reconstruction','none',currency,
 sum(delta) OVER(PARTITION BY account_id ORDER BY booked_on ROWS UNBOUNDED PRECEDING)*fraction,
 booked_on,'reconstructed','Histórico completo; saldo inicial zero',account_id,booked_on::text,observed_at FROM days
"""
