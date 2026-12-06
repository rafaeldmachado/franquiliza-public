"""Build bounded, per-SKU stock health once with each atomic analytical generation."""

from .evidence import POLICY


def materialize_inventory(con, configured=None, currency="BRL"):
    policy = {**POLICY, **(configured or {})}
    for key in POLICY:
        if not isinstance(policy[key], int) or not 1 <= policy[key] <= 3650:
            raise ValueError("Invalid inventory health policy")
    con.execute(
        "CREATE TABLE bi_inventory_unit_aliases(source VARCHAR, target VARCHAR)"
    )
    aliases = policy.get("unit_aliases", {})
    if len(aliases) > 100 or any(
        not isinstance(k, str) or not isinstance(v, str) or len(k) > 32 or len(v) > 32
        for k, v in aliases.items()
    ):
        raise ValueError("Invalid unit aliases")
    if aliases:
        con.executemany(
            "INSERT INTO bi_inventory_unit_aliases VALUES (?,?)", list(aliases.items())
        )
    con.execute(
        "CREATE TABLE bi_inventory_policy(max_age INTEGER,max_cover INTEGER,new_days INTEGER,demand_days INTEGER,currency VARCHAR)"
    )
    con.execute(
        "INSERT INTO bi_inventory_policy VALUES (?,?,?,?,?)",
        [
            policy["max_age_days"],
            policy["max_cover_days"],
            policy["new_item_days"],
            policy["demand_days"],
            currency,
        ],
    )
    con.execute("""CREATE TABLE bi_stock_health AS WITH positions AS (
        SELECT * EXCLUDE(position) FROM (
          SELECT i.*,p.name,p.sku,p.unit,p.reference_cost,
          row_number() OVER(PARTITION BY i.connection_id,i.product_id,i.location_id
              ORDER BY coalesce(i.as_of,i.observed_on) DESC,CASE WHEN i.kind='operational_current' THEN 0 ELSE 1 END,i.id DESC) AS position
          FROM bi_inventory i LEFT JOIN bi_products p ON p.external_id=i.product_id AND p.connection_id=i.connection_id AND p.resource='products'
        ) ranked WHERE position=1
      ), receipts AS (
        SELECT l.*,sum(l.quantity) OVER(PARTITION BY l.connection_id,l.product_id,l.location_id
          ORDER BY l.day DESC,l.id DESC ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS newer
        FROM bi_lines l LEFT JOIN bi_inventory_unit_aliases unit_alias ON unit_alias.source=l.unit JOIN positions p ON p.connection_id=l.connection_id AND p.product_id=l.product_id AND p.location_id=l.location_id
        WHERE l.kind='inbound_movement' AND NOT l.canceled AND l.quantity>0
          AND l.day<=coalesce(p.as_of,p.observed_on) AND (l.unit IS NULL OR l.unit='' OR coalesce(unit_alias.target,l.unit)=p.unit)
      ), layers AS (
        SELECT p.id,sum(greatest(0,least(r.quantity,p.on_hand-coalesce(r.newer,0)))) AS traced,
          sum(greatest(0,least(r.quantity,p.on_hand-coalesce(r.newer,0)))*date_diff('day',r.day,coalesce(p.as_of,p.observed_on))) AS weighted_age
        FROM positions p JOIN receipts r ON r.connection_id=p.connection_id AND r.product_id=p.product_id AND r.location_id=p.location_id
        WHERE p.on_hand>0 GROUP BY p.id
      ), demand AS (
        SELECT p.id,sum(l.quantity) AS units
        FROM positions p CROSS JOIN bi_inventory_policy policy
        JOIN bi_lines l ON l.connection_id=p.connection_id AND l.product_id=p.product_id
        JOIN bi_sales s ON s.id=l.document_id AND NOT s.canceled
        LEFT JOIN bi_inventory_unit_aliases unit_alias ON unit_alias.source=l.unit
        WHERE coalesce(unit_alias.target,l.unit)=p.unit AND l.day BETWEEN coalesce(p.as_of,p.observed_on)-policy.demand_days+1 AND coalesce(p.as_of,p.observed_on)
        GROUP BY p.id
      ), evidence AS (
        SELECT p.*,policy.currency AS cost_currency,coalesce(d.units,0) AS demand_units,
          CASE WHEN layers.traced>=p.on_hand AND p.on_hand>0 THEN layers.weighted_age/p.on_hand END AS age_days,
          CASE WHEN d.units>0 THEN p.on_hand*policy.demand_days/d.units END AS cover_days
        FROM positions p CROSS JOIN bi_inventory_policy policy LEFT JOIN demand d ON d.id=p.id LEFT JOIN layers ON layers.id=p.id
      ) SELECT e.*,greatest(0,on_hand)*reference_cost AS positive_value,
        CASE WHEN on_hand<=0 THEN 'nonpositive' WHEN reference_cost IS NULL OR age_days IS NULL THEN 'unknown'
             WHEN age_days>policy.max_age THEN 'old'
             WHEN demand_units<=0 AND age_days>policy.new_days THEN 'slow'
             WHEN cover_days>policy.max_cover AND age_days>policy.new_days THEN 'excess' ELSE 'healthy' END AS health_bucket
        FROM evidence e CROSS JOIN bi_inventory_policy policy""")
