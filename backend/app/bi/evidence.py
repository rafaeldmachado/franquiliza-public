"""Deterministic reference calculations from observed bank/stock facts.

Reported snapshots, daily maxima and reconstructed positions retain separate bases.
No bank call, journal posting or reconciliation is performed by these functions.
"""

from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal
from statistics import median
from zoneinfo import ZoneInfo

D = lambda value: Decimal(str(value))
ZERO = Decimal(0)
POLICY = {
    "max_age_days": 180,
    "max_cover_days": 180,
    "new_item_days": 30,
    "demand_days": 90,
}


def day(value):
    if not value:
        return None
    for pattern in ("%d-%m-%Y %H:%M:%S", "%d-%m-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(value)[:19], pattern).date()
        except ValueError:
            pass
    return datetime.fromisoformat(str(value)).date()


def inventory_reference(inventory, original, start, end, policy=None):
    policy = {**POLICY, **(policy or {})}
    aliases = inventory.get("normalization", {}).get("unit_aliases", {})
    products = {row["id"]: row for row in inventory["products"]}
    positions = {
        row["product_id"]: D(row["quantity"])
        for row in inventory["stock"]
        if row["product_id"]
    }
    observed = datetime.fromisoformat(inventory["stock"][0]["observed_at"]).astimezone(
        ZoneInfo("America/Sao_Paulo")
    )
    observed_day = observed.date()
    receipts = defaultdict(list)
    changes = defaultdict(list)
    for kind, sign in [("receipts", 1), ("outbound", -1)]:
        for row in inventory[kind]:
            if row["cancelado"] or row["product_id"] not in products:
                continue
            when = day(row["data"])
            if not when or when > observed_day:
                continue
            product = products[row["product_id"]]
            if (
                product["unit"]
                and row["unit"]
                and product["unit"] != aliases.get(row["unit"], row["unit"])
            ):
                continue
            quantity = D(row["quantity"] or 0)
            changes[row["product_id"]].append((when, quantity * sign))
            if sign > 0 and quantity > 0:
                receipts[row["product_id"]].append((when, quantity))
    for layers in receipts.values():
        layers.sort(reverse=True)
    orders = {
        row["id"]: row
        for row in original["resources"]["order_history"]
        + original["resources"]["orders"]
    }
    demand = defaultdict(list)
    for item in original["resources"]["items"]:
        order = orders.get(item.get("idPedido"))
        if order and not order["cancelado"] and item.get("quantidade") is not None:
            demand[item["idProduto"]].append(
                (day(order["data"]), D(item["quantidade"]))
            )

    def summarize(as_of):
        totals = {
            name: ZERO for name in ["healthy", "old", "slow", "excess", "unknown"]
        }
        positive_value = ZERO
        negative = 0
        unknown_cost = 0
        reference_value = ZERO
        positive = 0
        details = []
        for product_id, anchor in positions.items():
            product = products.get(product_id)
            if not product:
                unknown_cost += 1
                continue
            quantity = anchor - sum(
                (
                    delta
                    for when, delta in changes[product_id]
                    if as_of < when <= observed_day
                ),
                ZERO,
            )
            cost = product["reference_cost"]
            if cost is None:
                if quantity:
                    unknown_cost += 1
                continue
            cost = D(cost)
            reference_value += quantity * cost
            if quantity < 0:
                negative += 1
            if quantity <= 0:
                continue
            positive += 1
            value = quantity * cost
            positive_value += value
            remaining = quantity
            weighted_age = ZERO
            for received, units in receipts[product_id]:
                if received > as_of:
                    continue
                taken = min(remaining, units)
                weighted_age += taken * (as_of - received).days
                remaining -= taken
                if remaining <= 0:
                    break
            age = float(weighted_age / quantity) if remaining <= 0 else None
            units = sum(
                (
                    qty
                    for when, qty in demand[product_id]
                    if as_of - timedelta(days=policy["demand_days"] - 1)
                    <= when
                    <= as_of
                ),
                ZERO,
            )
            cover = (
                float(quantity * policy["demand_days"] / units) if units > 0 else None
            )
            bucket = (
                "unknown"
                if age is None
                else "old"
                if age > policy["max_age_days"]
                else "slow"
                if units <= 0 and age > policy["new_item_days"]
                else "excess"
                if cover is not None
                and cover > policy["max_cover_days"]
                and age > policy["new_item_days"]
                else "healthy"
            )
            totals[bucket] += value
            if as_of == observed_day:
                details.append(
                    {
                        "product": str(product_id),
                        "quantity": float(quantity),
                        "unit": product["unit"],
                        "value": round(float(value), 2),
                        "age": round(age, 1) if age is not None else None,
                        "cover": round(cover, 1) if cover is not None else None,
                        "bucket": bucket,
                    }
                )
        return {
            "date": as_of.isoformat(),
            "basis": "observed_sku_snapshot"
            if as_of == observed_day
            else "ledger_reconstruction_unreconciled",
            "health": round(float(totals["healthy"] / positive_value * 100), 2)
            if positive_value
            else None,
            "positive_value": round(float(positive_value), 2),
            "reference_value": None
            if unknown_cost
            else round(float(reference_value), 2),
            "positions": len(positions),
            "positive_positions": positive,
            "negative_positions": negative,
            "unknown_cost_positions": unknown_cost,
            "buckets": {key: round(float(value), 2) for key, value in totals.items()},
            "top": sorted(details, key=lambda row: -row["value"])[:25],
        }

    current = summarize(observed_day)
    daily = []
    cursor = start
    while cursor <= min(end, observed_day):
        daily.append(summarize(cursor))
        cursor += timedelta(days=1)
    maximums = defaultdict(Decimal)
    for row in inventory["history"]:
        maximums[row["day"]] += int(D(row["quantity"]) > 0)
    return {
        "observed_at": observed.isoformat(),
        "current": current,
        "daily": daily,
        "policy": policy,
        "group_daily_max": [
            {"date": key, "groups": int(value)}
            for key, value in sorted(maximums.items())
        ],
        "coverage": {
            "snapshot_grain": "sku",
            "history_statistic": "daily_max_positive_physical",
            "historical_positions": "unreconciled_ledger_reconstruction",
            "valuation": "current_reference_cost; historical valuations are estimates",
            "age": "FIFO estimate; incomplete receipt layers stay unknown",
        },
    }


def finance_reference(bank, original, today):
    daily = defaultdict(lambda: {"incoming": ZERO, "outgoing": ZERO})
    balance = ZERO
    for row in bank["transactions"]:
        amount = D(row["signed_amount"])
        balance += amount
        daily[row["day"][:10]]["incoming" if amount >= 0 else "outgoing"] += abs(amount)
    running = ZERO
    series = []
    for key, values in sorted(daily.items()):
        running += values["incoming"] - values["outgoing"]
        series.append(
            {
                "date": key,
                "incoming": round(float(values["incoming"]), 2),
                "outgoing": round(float(values["outgoing"]), 2),
                "balance": round(float(running), 2),
            }
        )
    if not bank["coverage"].get("complete_from_account_opening"):
        balance = None
    receivables = {row["id"]: row for row in original["resources"]["receivables"]}
    ap = defaultdict(Decimal)
    ar = defaultdict(Decimal)
    pending_ap = ZERO
    pending_customer_ar = ZERO
    for title in original["resources"]["payables"]:
        if not title["baixada"]:
            due = day(title["dataVencimento"])
            if due:
                ap[due] += D(title["valor"])
                pending_ap += D(title["valor"])
    for title in receivables.values():
        if title.get("valorBaixado") is not None:
            outstanding = max(ZERO, D(title["valor"]) - D(title["valorBaixado"]))
            pending_customer_ar += outstanding
            due = day(title["dataVencimento"])
            if due:
                ar[due] += outstanding
    future_card = ZERO
    mix = defaultdict(Decimal)
    mix_gross = ZERO
    for payment in original["resources"]["payment_schedules"]:
        due = day(payment["data"])
        title = receivables.get(payment["idContaReceber"])
        if payment["tipo"] == "cartao" and due and due > today:
            amount = D(payment["valorLiquido"])
            ar[due] += amount
            future_card += amount
        issued = day(title["dataEmissao"]) if title else None
        if issued and due and today - timedelta(days=90) <= issued <= today:
            gross = D(payment["valorBruto"] or 0)
            mix_gross += gross
            if payment["tipo"] in ("cartao", "dinheiro", "pix", "transferencia"):
                mix[max(0, (due - issued).days)] += D(payment["valorLiquido"] or 0)
    orders = {
        row["id"]: row
        for row in original["resources"]["order_history"]
        + original["resources"]["orders"]
    }
    sales = defaultdict(Decimal)
    for order in orders.values():
        if not order["cancelado"]:
            sales[day(order["data"])] += D(order["valorLiquido"]) - D(
                order["valorAdiantamento"]
            )
    projected = defaultdict(Decimal)
    for offset in range(1, 8):
        target = today + timedelta(days=offset)
        baseline = D(
            median([sales[target - timedelta(days=7 * w)] for w in range(1, 9)])
        )
        if mix_gross > 0:
            for lag, net in mix.items():
                settled = target + timedelta(days=lag)
                if settled <= today + timedelta(days=7):
                    projected[settled] += baseline * net / mix_gross
    exposures = []
    base = balance
    with_sales = balance
    for offset in range(1, 8):
        target = today + timedelta(days=offset)
        delta = ar[target] - ap[target]
        if base is not None:
            base += delta
            with_sales += delta + projected[target]
        exposures.append(
            {
                "date": target.isoformat(),
                "receivable": round(float(ar[target]), 2),
                "payable": round(float(ap[target]), 2),
                "without_sales": round(float(base), 2) if base is not None else None,
                "with_sales": round(float(with_sales), 2)
                if with_sales is not None
                else None,
                "projected_settlement": round(float(projected[target]), 2),
            }
        )
    unknown_customer_balances = sum(
        1
        for title in receivables.values()
        if not title["baixada"] and title.get("valorBaixado") is None
    )
    unknown_payable_balances = sum(
        1
        for title in original["resources"]["payables"]
        if not title["baixada"] and title.get("valorBaixado") is None
    )
    return {
        "as_of": today.isoformat(),
        "basis": "booked_balance_from_owner_declared_complete_history",
        "available_balance": None,
        "booked_balance": round(float(balance), 2) if balance is not None else None,
        "transactions": len(bank["transactions"]),
        "daily": series,
        "exposure": exposures,
        "agenda": [
            {
                "date": d.isoformat(),
                "receivable": round(float(ar[d]), 2),
                "payable": round(float(ap[d]), 2),
            }
            for d in sorted(set(ar) | set(ap))
        ],
        "lowest_without_sales": min(row["without_sales"] for row in exposures)
        if balance is not None
        else None,
        "lowest_with_sales": min(row["with_sales"] for row in exposures)
        if balance is not None
        else None,
        "receivables": round(float(pending_customer_ar + future_card), 2),
        "payables": round(float(pending_ap), 2),
        "working_capital": round(
            float(balance + pending_customer_ar + future_card - pending_ap), 2
        )
        if balance is not None
        and not unknown_customer_balances
        and not unknown_payable_balances
        else None,
        "contractual_working_capital": round(
            float(balance + pending_customer_ar + future_card - pending_ap), 2
        )
        if balance is not None
        else None,
        "unknown_customer_balances": unknown_customer_balances,
        "unknown_payable_balances": unknown_payable_balances,
        "projection_basis": "median of prior 8 matching weekdays; observed net tender/settlement-lag mix; no new credit-card sales treated as immediate cash",
        "obligation_basis": "open contractual payable principal; known customer remainder plus future net card schedules; not bank-reconciled",
    }
