"""Calendar comparables, observed customer cohorts and safety-stock evidence."""

from collections import defaultdict
from math import sqrt

from .inputs import month, month_end

MIN_ORDERS = 5
LOOKBACK_DAYS = 365
COHORTS = ("new", "returning", "indeterminate", "anonymous")


def pct(value):
    return value / 100


def rounded(value):
    return round(value, 6) if value is not None else None


def units(rows):
    return sum(float(row.pieces) for row in rows)


def prices(rows):
    priced = [row for row in rows if row.gross is not None]
    priced_units = units(priced)
    if not priced_units:
        return None, None, 0
    gross = sum(float(row.gross) for row in priced)
    net = sum(float(row.net) for row in priced)
    return gross / priced_units, (gross - net) / gross if gross else 0, priced_units


def by_grade(rows):
    grouped = defaultdict(list)
    for row in rows:
        grouped[row.grade].append(row)
    return grouped


def by_cohort(rows, evidence, start):
    grouped = {name: [] for name in COHORTS}
    sufficient = (
        evidence.history_start
        and (start - evidence.history_start).days >= LOOKBACK_DAYS
    )
    for row in rows:
        first = evidence.first_purchases.get(row.customer)
        if row.customer is None:
            name = "anonymous"
        elif first is not None and first < start:
            name = "returning"
        else:
            name = "new" if first is not None and sufficient else "indeterminate"
        grouped[name].append(row)
    return grouped


def cohort_result(rows, name, assumptions, fallback, sparse):
    customers = len({row.customer for row in rows if row.customer is not None})
    orders = len({row.order for row in rows})
    pieces = units(rows)
    gross_unit, observed_discount, priced_units = prices(rows)
    price_source = "cohort" if gross_unit is not None else None
    if (
        orders
        and (sparse or orders < MIN_ORDERS or gross_unit is None)
        and fallback[0] is not None
    ):
        gross_unit, observed_discount = fallback
        price_source = "exact_grade"
    frequency = orders / customers if customers else None
    basket = pieces / orders if orders else None
    growth = {
        "new": assumptions.new_growth,
        "returning": assumptions.returning_growth,
        "indeterminate": 0,
        "anonymous": assumptions.anonymous_growth,
    }[name]
    # Anonymous orders are an observed fallback count, not customer identities.
    projected_orders = (
        orders * (1 + pct(growth)) * (1 + pct(assumptions.frequency_growth))
    )
    projected_units = (
        projected_orders * (basket or 0) * (1 + pct(assumptions.basket_growth))
    )
    discount = (
        pct(assumptions.discount)
        if assumptions.discount is not None
        else observed_discount
    )
    projected_unit_price = (
        gross_unit * (1 + pct(assumptions.inflation))
        if gross_unit is not None
        else None
    )
    gross = (
        projected_units * projected_unit_price
        if projected_unit_price is not None
        else None
    )
    return {
        "customers": customers if name != "anonymous" else None,
        "orders": orders,
        "pieces": rounded(pieces),
        "frequency": rounded(frequency),
        "basket": rounded(basket),
        "gross_unit": rounded(gross_unit),
        "priced_units": rounded(priced_units),
        "discount": rounded(discount),
        "price_source": price_source,
        "projected_customers": rounded(customers * (1 + pct(growth)))
        if name != "anonymous"
        else None,
        "projected_orders": rounded(projected_orders),
        "projected_units": rounded(projected_units),
        "gross": rounded(gross) if projected_units else 0,
        "net": rounded(gross * (1 - discount))
        if gross is not None and discount is not None
        else (None if projected_units else 0),
    }


def aggregate(rows, key, weight=1):
    values = [row[key] for row in rows]
    return rounded(sum(values) * weight) if None not in values else None


def complete(evidence, start, end):
    return bool(
        evidence.history_start
        and evidence.history_through
        and evidence.history_start <= start
        and evidence.history_through >= end
    )


def history(evidence, context):
    family, vintage = context.collection(context.comparable_collection)
    collections = {
        item.id: context.collection(item.raw_collection)
        for item in evidence.products.values()
    }
    periods = []
    for offset in range(3):
        start = month(context.comparable_from, -12 * offset)
        end = month_end(month(start, context.months - 1))
        code = (family, vintage - offset if vintage is not None else None)
        covered = complete(evidence, start, end)
        rows = (
            [
                row
                for row in evidence.sales
                if start <= row.day <= end and collections.get(row.product) == code
            ]
            if covered
            else []
        )
        periods.append((start, end, covered, rows))
    return periods


def forecast(evidence, context, assumptions):
    periods = history(evidence, context)
    start, end, covered, base = periods[0]
    # Exact grade only. Older sections remain separately visible and cannot
    # silently contribute current trend or leak into a held-out prediction.
    grades = [by_grade(rows) for _, _, _, rows in periods]
    baseline = sorted(grades[0])
    result = {}
    for grade in baseline:
        rows = grades[0][grade]
        observed = len({row.order for row in rows})
        sparse = observed < MIN_ORDERS
        prior = grades[1].get(grade, [])
        raw_prices = prices(rows + prior if sparse else rows)
        own = {
            key: cohort_result(lines, key, assumptions, raw_prices[:2], sparse)
            for key, lines in by_cohort(rows, evidence, start).items()
        }
        inputs = list(own.values())
        weight = 1
        if sparse and prior:
            previous = by_cohort(prior, evidence, periods[1][0])
            inputs += [
                cohort_result(lines, key, assumptions, raw_prices[:2], True)
                for key, lines in previous.items()
            ]
            weight = 0.5
        projected = aggregate(inputs, "projected_units", weight)
        fit = []
        for current in range(2):
            if not (periods[current][2] and periods[current + 1][2]):
                continue
            actual_rows = grades[current].get(grade, [])
            predicted_rows = grades[current + 1].get(grade, [])
            if len({row.order for row in actual_rows + predicted_rows}) < MIN_ORDERS:
                continue
            fit.append(
                {
                    "from": periods[current][0],
                    "actual": rounded(units(actual_rows)),
                    "predicted": rounded(units(predicted_rows)),
                }
            )
        rmse = (
            sqrt(sum((row["actual"] - row["predicted"]) ** 2 for row in fit) / len(fit))
            if len(fit) >= 2
            else None
        )
        result[grade] = {
            "grade": grade.key,
            "orders": observed,
            "historical": rounded(units(rows)),
            "cohorts": own,
            "pieces": projected,
            "gross": aggregate(inputs, "gross", weight),
            "net": aggregate(inputs, "net", weight),
            "fit": fit,
            "rmse": rounded(rmse),
            "baseline": "blended_exact_grade"
            if weight < 1
            else ("sparse_exact_grade" if sparse else "exact_grade"),
            "safety_units": rounded(
                rmse if rmse is not None else projected * pct(assumptions.buffer)
            ),
            "buffer_basis": "rmse" if rmse is not None else "scenario",
        }
    overall = {
        key: cohort_result(lines, key, assumptions, (None, None), False)
        for key, lines in by_cohort(base, evidence, start).items()
    }
    return (
        result,
        base,
        {
            "from": start,
            "through": end,
            "covered": covered,
            "cohorts": overall,
            "history_start": evidence.history_start,
            "history_through": evidence.history_through,
            "lookback_days": max(0, (start - evidence.history_start).days)
            if evidence.history_start
            else None,
            "required_lookback_days": LOOKBACK_DAYS,
            "identity_coverage": rounded(
                sum(row["pieces"] for key, row in overall.items() if key != "anonymous")
                / units(base)
            )
            if base
            else None,
            "priced_coverage": rounded(prices(base)[2] / units(base)) if base else None,
            "pieces": aggregate(list(result.values()), "pieces") if base else None,
            "gross": aggregate(list(result.values()), "gross") if base else None,
            "net": aggregate(list(result.values()), "net") if base else None,
            "periods": [
                {
                    "from": beginning,
                    "through": ending,
                    "covered": full,
                    "pieces": rounded(units(rows)) if full else None,
                }
                for beginning, ending, full, rows in periods
            ],
            "unlinked_returns": evidence.unlinked_returns,
            "returned_units": rounded(float(evidence.returned_units)),
        },
    )


def monthly_history(evidence, context):
    found = defaultdict(lambda: [0.0, set()])
    labels = defaultdict(lambda: {"products": 0, "sales": 0.0})
    for product in evidence.products.values():
        labels[product.raw_collection]["products"] += 1
    for row in evidence.sales:
        item = evidence.products.get(row.product)
        label = item.raw_collection if item else ""
        labels[label]["sales"] += float(row.pieces)
        if context.collection(label) not in (
            context.collection(context.season),
            context.collection(context.comparable_collection),
        ):
            continue
        key = (month(row.day), label, row.grade.key, item.model if item else "")
        found[key][0] += float(row.pieces)
        if item and item.sku:
            found[key][1].add(item.sku)
    combinations = sorted(found, key=lambda k: (-k[0].toordinal(), -found[k][0], k[1:]))
    return {
        "labels": [
            {
                "raw": label,
                "family": context.collection(label)[0],
                "year": context.collection(label)[1],
                "products": labels[label]["products"],
                "sales": rounded(labels[label]["sales"]),
            }
            for label in sorted(labels, key=lambda k: (-labels[k]["sales"], k))
        ],
        "count": len(combinations),
        "rows": [
            {
                "month": day,
                "collection": label,
                "grade": grade,
                "model": model,
                "skus": sorted(found[day, label, grade, model][1]),
                "pieces": rounded(found[day, label, grade, model][0]),
            }
            for day, label, grade, model in combinations[:2500]
        ],
    }
