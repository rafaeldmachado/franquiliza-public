"""Consume observed stock once at exact grade and SKU (or ERP model reference)."""

from collections import defaultdict
from datetime import timedelta
from math import ceil, floor

from .forecast import complete, pct, rounded
from .inputs import month, month_end


def inventory(evidence, context, assumptions, grades, base):
    product = evidence.products.get

    def stock_key(item, grade, identity):
        key = item.model if item and assumptions.reuse_mode == "model" else identity
        return grade, key or identity

    baseline = {
        stock_key(product(row.product), row.grade, row.product)
        for row in base
        if product(row.product) and row.grade.complete
    }
    family = context.collection(context.season)[0]
    inventory_groups = defaultdict(list)
    initial = defaultdict(float)
    for balance in evidence.balances:
        item = product(balance.product)
        if not item or item.grade not in grades or balance.available <= 0:
            continue
        key = stock_key(item, item.grade, item.id)
        amount = float(balance.available) * (1 - pct(assumptions.reserve))
        inventory_groups[key].append((item, amount))
        initial[item.grade] += amount

    remaining = {
        key: sum(amount for _, amount in items)
        for key, items in inventory_groups.items()
    }
    history = defaultdict(lambda: [0.0, 0.0])
    for sale in evidence.sales:
        key = stock_key(product(sale.product), sale.grade, sale.product)
        if key not in remaining:
            continue
        ratio = (sale.gross - sale.net) / sale.gross if sale.gross else 0
        bucket = int(ratio >= pct(assumptions.deep_discount)) if sale.gross else 0
        history[month(sale.day), key][bucket] += float(sale.pieces)

    planned = {promo.month: pct(promo.lift) for promo in assumptions.promotions}
    intervals = []
    cursor = month(context.as_of)
    while cursor < context.season_from:
        comparable = month(cursor, -12)
        close = month_end(cursor)
        # As-of is the end of the observed stock day. Only later days consume it.
        days = (close - max(context.as_of, cursor - timedelta(days=1))).days
        if days:
            intervals.append((cursor, comparable, days, close.day))
        cursor = month(cursor, 1)
    months = []
    for target, comparable, days, month_days in intervals:
        covered = complete(evidence, comparable, month_end(comparable))
        totals = {
            "month": target,
            "historical_month": comparable,
            "covered": covered,
            "regular": 0.0,
            "deep_discount_history": 0.0,
            "event": 0.0,
            "regular_consumed": 0.0,
            "event_consumed": 0.0,
        }
        for key, stock in remaining.items():
            if not covered:
                continue
            observed_regular, observed_deep = history[comparable, key]
            fraction = days / month_days
            regular = observed_regular * fraction
            # The planned promotion estimates incremental demand. Historical deep
            # markdown volumes are reported separately from the ordinary baseline.
            event = (
                (observed_regular + observed_deep) * fraction * planned.get(target, 0)
            )
            drawn_regular = min(stock, regular)
            drawn_event = min(stock - drawn_regular, event)
            remaining[key] = stock - drawn_regular - drawn_event
            for field, change in (
                ("regular", regular),
                ("deep_discount_history", observed_deep * fraction),
                ("event", event),
                ("regular_consumed", drawn_regular),
                ("event_consumed", drawn_event),
            ):
                totals[field] += change
        months.append(totals)

    credits = defaultdict(int)
    credit_evidence = defaultdict(list)
    unverified = any(not summary["covered"] for summary in months)
    for key, items in inventory_groups.items():
        grade = key[0]
        stock = sum(amount for _, amount in items)
        after = remaining[key]
        eligible = [
            (item, amount)
            for item, amount in items
            if grade.complete
            and key in baseline
            and context.collection(item.raw_collection)[0] == family
        ]
        # When a model group contains ineligible stock, charges consume eligible stock
        # first. A family mismatch must never move available units into eligible stock.
        after_eligible = max(0, sum(amount for _, amount in eligible) - (stock - after))
        credit = (
            floor(after_eligible * pct(assumptions.reuse) + 1e-9)
            if not unverified
            else 0
        )
        if credit:
            credits[grade] += credit
            credit_evidence[grade].append(
                {
                    "model": key[1],
                    "skus": sorted(item.sku for item, _ in eligible if item.sku),
                    "remaining": rounded(after_eligible),
                    "units": credit,
                }
            )

    planned_grades = []
    for key, row in grades.items():
        total = ceil(row["pieces"] + row["safety_units"] - 1e-9)
        credit = min(total, credits[key])
        needed = total - credit
        asp = (
            row["net"] / row["pieces"]
            if row["pieces"] and row["net"] is not None
            else None
        )
        planned_grades.append(
            {
                **row,
                "stock": rounded(initial[key]) if evidence.stock_date else None,
                "usable": credit,
                "eligible_stock": credits[key],
                "carryover": sorted(
                    credit_evidence[key], key=lambda item: item["model"]
                ),
                "target": total,
                "gap": needed,
                "gap_retail": rounded(needed * asp) if asp is not None else None,
            }
        )
    return planned_grades, {
        "stock_date": evidence.stock_date,
        "positions": len(evidence.balances),
        "reservations_unknown": sum(not b.reservation_known for b in evidence.balances),
        "months": months,
        "unverified_consumption": unverified,
        "gap": sum(row["gap"] for row in planned_grades),
        "usable": sum(row["usable"] for row in planned_grades),
        "target": sum(row["target"] for row in planned_grades),
    }
