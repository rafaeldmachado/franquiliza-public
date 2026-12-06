"""Canonical SQL for pi-server Grafana panel families; scope is always bound by the API.

No hard-coded legacy person names or numeric IDs are copied.
"""

SCOPED = """WITH scoped AS (
 SELECT * FROM erp_reporting_sales WHERE tenant_id=:tenant AND store_id=:store
 AND business_date BETWEEN :since AND :until AND NOT canceled
) """

QUERIES = {
    "overview": SCOPED
    + """SELECT count(*) AS transactions,sum(legacy_bi_net) AS legacy_bi_net,
  sum(commercial_net) AS commercial_net,sum(units) AS units,
  sum(legacy_bi_net)/nullif(count(*),0) AS ticket,
  sum(units)/nullif(count(*),0) AS units_per_transaction,
  sum(legacy_bi_net)/nullif(sum(units),0) AS average_unit_price,
  count(*) FILTER(WHERE customer_external_id IS NOT NULL AND upper(coalesce(customer_name,'')) NOT IN ('','DIVERSOS'))::numeric/nullif(count(*),0) AS registration_rate,
  sum(cost_total) AS cost_total,sum(card_fees) AS card_fees,
  sum(item_discount) AS item_discount,sum(order_discount_allocated) AS order_discount_allocated
 FROM scoped""",
    "daily": SCOPED
    + """SELECT business_date,sum(legacy_bi_net) AS legacy_bi_net,sum(commercial_net) AS commercial_net,
  sum(sum(legacy_bi_net)) OVER(ORDER BY business_date) AS cumulative FROM scoped GROUP BY business_date ORDER BY business_date""",
    "intraday": SCOPED
    + """, hourly AS (
 SELECT business_date,extract(hour FROM occurred_at AT TIME ZONE 'America/Sao_Paulo')::int AS hour,sum(legacy_bi_net) AS value
 FROM scoped GROUP BY 1,2
), grid AS (
 SELECT day.business_date,h.hour FROM (SELECT DISTINCT business_date FROM scoped) day CROSS JOIN generate_series(0,23) h(hour)
) SELECT g.business_date,g.hour,coalesce(h.value,0) AS value,
 sum(coalesce(h.value,0)) OVER(PARTITION BY g.business_date ORDER BY g.hour) AS cumulative
 FROM grid g LEFT JOIN hourly h ON h.business_date=g.business_date AND h.hour=g.hour ORDER BY g.business_date,g.hour
""",
    "monthly": SCOPED
    + """, daily AS (
 SELECT date_trunc('month',business_date)::date AS month,extract(day FROM business_date)::int AS day,sum(legacy_bi_net) AS value
 FROM scoped GROUP BY 1,2
) SELECT month,day,value,sum(value) OVER(PARTITION BY month ORDER BY day) AS cumulative FROM daily ORDER BY month,day
""",
    "same_day_month": SCOPED
    + """SELECT date_trunc('month',business_date)::date AS month,sum(legacy_bi_net) AS value
 FROM scoped WHERE extract(day FROM business_date)<=extract(day FROM CAST(:until AS date)) GROUP BY month ORDER BY month""",
    "sellers": SCOPED
    + """SELECT connection_id,seller_external_id,max(seller_name) AS seller_name,
  count(*) AS transactions,sum(legacy_bi_net) AS value,sum(units) AS units,
  sum(legacy_bi_net)/nullif(count(*),0) AS ticket,sum(units)/nullif(count(*),0) AS units_per_transaction
 FROM scoped GROUP BY connection_id,seller_external_id ORDER BY value DESC NULLS LAST""",
    "seller_daily": SCOPED
    + """SELECT connection_id,seller_external_id,business_date,sum(legacy_bi_net) AS value,
  sum(sum(legacy_bi_net)) OVER(PARTITION BY connection_id,seller_external_id ORDER BY business_date) AS cumulative
 FROM scoped GROUP BY connection_id,seller_external_id,business_date ORDER BY connection_id,seller_external_id,business_date""",
    "customers": SCOPED
    + """,rfm AS (
 SELECT connection_id,customer_external_id,max(customer_name) AS customer_name,
  CAST(:until AS date)-max(business_date) AS recency_days,count(*) AS frequency,sum(legacy_bi_net) AS spend,
  sum(legacy_bi_net)/nullif(count(*),0) AS ticket,
  (max(business_date)-min(business_date))::numeric/nullif(count(*)-1,0) AS average_days_between_purchases
 FROM scoped WHERE customer_external_id IS NOT NULL AND upper(coalesce(customer_name,'')) NOT IN ('','DIVERSOS')
 GROUP BY connection_id,customer_external_id
 ) SELECT *,percent_rank() OVER(ORDER BY frequency,spend) AS frequency_spend_percentile,
 percent_rank() OVER(ORDER BY ticket) AS ticket_percentile FROM rfm ORDER BY spend DESC NULLS LAST""",
    "cohorts": SCOPED
    + """,first_purchase AS (
 SELECT connection_id,customer_external_id,min(business_date) AS first_date FROM erp_reporting_sales
 WHERE tenant_id=:tenant AND store_id=:store AND NOT canceled AND customer_external_id IS NOT NULL
 AND upper(coalesce(customer_name,'')) NOT IN ('','DIVERSOS') GROUP BY connection_id,customer_external_id
 ) SELECT date_trunc('month',f.first_date)::date AS first_month,
 ((extract(year FROM s.business_date)-extract(year FROM f.first_date))*12+extract(month FROM s.business_date)-extract(month FROM f.first_date))::int AS months_since_first,
 count(DISTINCT (s.connection_id,s.customer_external_id)) AS customers,count(*) AS purchases,sum(s.legacy_bi_net) AS value
 FROM scoped s JOIN first_purchase f ON f.connection_id=s.connection_id AND f.customer_external_id=s.customer_external_id
 GROUP BY first_month,months_since_first ORDER BY first_month,months_since_first""",
    "receipts": """SELECT method,kind,scheduled_on,installment_number,installment_count,
 sum(gross) AS gross,sum(net) AS net,sum(fee) AS fees FROM erp_reporting_receipts
 WHERE tenant_id=:tenant AND store_id=:store AND scheduled_on BETWEEN :since AND :until
 GROUP BY method,kind,scheduled_on,installment_number,installment_count ORDER BY scheduled_on,method""",
    "pacing": SCOPED
    + """, hourly AS (
 SELECT business_date,extract(hour FROM occurred_at AT TIME ZONE 'America/Sao_Paulo')::int AS hour,sum(legacy_bi_net) AS value FROM scoped GROUP BY 1,2
), grid AS (
 SELECT day.business_date,h.hour FROM (SELECT DISTINCT business_date FROM scoped) day CROSS JOIN generate_series(0,23) h(hour)
), running AS (
 SELECT g.business_date,g.hour,sum(coalesce(h.value,0)) OVER(PARTITION BY g.business_date ORDER BY g.hour) AS value
 FROM grid g LEFT JOIN hourly h ON h.business_date=g.business_date AND h.hour=g.hour
) SELECT hour,max(value) FILTER(WHERE business_date=CAST(:until AS date)) AS selected_day,
 max(value) FILTER(WHERE business_date<CAST(:until AS date)) AS best_prior_day,
 max(value) FILTER(WHERE business_date<CAST(:until AS date) AND extract(isodow FROM business_date)=extract(isodow FROM CAST(:until AS date))) AS best_same_weekday
 FROM running GROUP BY hour ORDER BY hour
""",
}
