"""Rank real catalog variants and explicitly quoted candidates against one set of gaps."""

from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from math import floor

from fastapi import HTTPException

from .forecast import pct, prices, rounded, units
from .taxonomy import normalize


def valid_sku(code):
    # Do not export spreadsheet formulas or transform exact SKU identifiers.
    return not code.startswith(("=", "+", "-", "@")) and not any(
        ord(ch) < 32 for ch in code
    )


def cents(value):
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def candidates(evidence, context, assumptions, entries, base, grades):
    by_sku = defaultdict(list)
    by_product = defaultdict(list)
    by_model = defaultdict(list)
    for product in evidence.products.values():
        if product.sku:
            by_sku[product.sku].append(product)
    for row in base:
        by_product[row.product].append(row)
        product = evidence.products.get(row.product)
        if product and product.model:
            by_model[row.grade.key, product.model].append(row)

    grade_max = defaultdict(float)
    for (grade, _), sales in by_model.items():
        grade_max[grade] = max(grade_max[grade], units(sales))

    issues = []
    result = []
    goals = {tuple(row["grade"]): row for row in grades}
    for entry in entries:
        if not valid_sku(entry.sku):
            issues.append(
                {
                    "sku": entry.sku,
                    "message": "Código incompatível com a exportação CSV.",
                }
            )
            continue
        matches = by_sku[entry.sku]
        item = matches[0] if len(matches) == 1 else None
        comparisons = by_sku.get(entry.compare_sku, [])
        comparable = comparisons[0] if len(comparisons) == 1 else None
        reference = item or comparable
        issue = None
        if len(matches) > 1 or (entry.compare_sku and comparable is None):
            issue = "SKU ou comparável ausente ou ambíguo no catálogo."
        elif item and not item.candidate:
            issue = "O produto não é uma variante de venda elegível."
        elif not item and (not entry.name or not comparable):
            issue = "Informe a descrição e um SKU comparável para o item de lista."
        elif item and comparable and item.grade != comparable.grade:
            issue = "O SKU comparável precisa ter a mesma categoria, tamanho, gênero e unidade."
        elif (
            not reference
            or not reference.grade.complete
            or reference.grade.key not in goals
        ):
            issue = "Sem necessidade calculada para esta grade completa."
        if issue:
            issues.append({"sku": entry.sku, "message": issue})
            continue
        grade = reference.grade.key
        model = (
            normalize(entry.model)
            if not item and entry.model
            else (item.model if item else entry.sku)
        )
        sales = by_product.get((item or reference).id, [])
        sales = [sale for sale in sales if sale.grade.key == grade]
        similarity = "sku" if item and sales else "none"
        if comparable:
            sales = [row for row in by_product[comparable.id] if row.grade.key == grade]
            similarity = "manual"
            if not sales:
                issues.append(
                    {
                        "sku": entry.sku,
                        "message": "O SKU comparável escolhido não tem vendas no período-base e na mesma grade.",
                    }
                )
                continue
        elif not sales and model:
            sales = by_model.get((grade, model), [])
            similarity = "model" if sales else "none"
        sold = units(sales)
        history_gross, history_discount, _ = prices(sales)
        gross = (
            entry.price
            if entry.price is not None
            else (float(item.price) if item and item.price is not None else None)
        )
        price_source = (
            "quote"
            if entry.price is not None
            else ("catalog" if gross is not None else None)
        )
        if gross is None and history_gross is not None:
            gross = history_gross * (1 + pct(assumptions.inflation))
            price_source = "historical"
        discount = (
            pct(assumptions.discount)
            if assumptions.discount is not None
            else history_discount
        )
        if discount is None:
            grade_forecast = goals[grade]
            if grade_forecast["gross"]:
                discount = 1 - grade_forecast["net"] / grade_forecast["gross"]
        net = (
            gross * (1 - discount)
            if gross is not None and discount is not None
            else None
        )
        cost = (
            cents(entry.cost)
            if entry.cost is not None
            else (cents(item.cost) if item and item.cost is not None else None)
        )
        margin = (net - float(cost)) / net if cost is not None and net else None
        result.append(
            {
                "sku": entry.sku,
                "name": item.name if item else entry.name,
                "grade": grade,
                "model": model,
                "origin": "catalog" if item else "quote",
                "similarity": similarity,
                "evidence": sorted(
                    {
                        evidence.products[sale.product].sku
                        for sale in sales
                        if sale.product in evidence.products
                        and evidence.products[sale.product].sku
                    }
                ),
                "comparable_units": rounded(sold),
                "comparable_orders": len({row.order for row in sales}),
                "maximum": entry.maximum,
                "cost": float(cost) if cost is not None else None,
                "cost_source": "quote"
                if entry.cost is not None
                else ("reference" if cost is not None else None),
                "price": rounded(net),
                "price_source": price_source,
                "margin": rounded(margin),
                "sellability_score": rounded(min(1, sold / grade_max[grade]))
                if grade_max[grade]
                else None,
                "margin_score": rounded(max(0, min(1, margin)))
                if margin is not None
                else None,
                "price_score": None,
            }
        )

    max_prices = defaultdict(float)
    for row in result:
        max_prices[row["grade"]] = max(max_prices[row["grade"]], row["price"] or 0)
    for row in result:
        ceiling = max_prices[row["grade"]]
        if ceiling and row["price"] is not None:
            row["price_score"] = rounded(row["price"] / ceiling)
    weights = (
        assumptions.sellability_weight,
        assumptions.margin_weight,
        assumptions.price_weight,
        assumptions.variety_weight,
    )
    counts = allocate(result, goals, weights, assumptions.budget)
    for row in result:
        row["quantity"] = counts.get(row["sku"], 0)
        row["score"] = rounded(score(row, weights, False))
        row["first_score"] = rounded(score(row, weights, True))
    season = context.collection(context.season)
    suggestions = [
        {"sku": item.sku, "name": item.name, "grade": item.grade.key}
        for item in evidence.products.values()
        if item.candidate
        and item.grade.key in goals
        and item.grade.complete
        and len(by_sku[item.sku]) == 1
        and valid_sku(item.sku)
        and context.collection(item.raw_collection) == season
    ]
    return {
        "rows": sorted(result, key=lambda row: (-row["first_score"], row["sku"])),
        "issues": issues,
        "suggestions": sorted(suggestions, key=lambda row: (row["grade"], row["sku"]))[
            :200
        ],
        "suggestion_count": len(suggestions),
    }


def score(row, weights, new_model):
    values = (
        row["sellability_score"],
        row["margin_score"],
        row["price_score"],
        int(new_model),
    )
    return sum(
        (value or 0) * weight for value, weight in zip(values, weights, strict=True)
    ) / (sum(weights) or 1)


def allocate(rows, goals, weights, budget):
    gaps = {key: info["gap"] for key, info in goals.items()}
    counts = {}
    models = set()
    left = cents(budget) if budget is not None else None
    costs = {
        row["sku"]: cents(row["cost"]) if row["cost"] is not None else None
        for row in rows
    }
    while True:
        eligible = []
        for row in rows:
            sku = row["sku"]
            capacity = min(gaps[row["grade"]], row["maximum"] - counts.get(sku, 0))
            cost = costs[sku]
            if left is not None:
                if cost is None:
                    continue
                if cost:
                    capacity = min(capacity, floor(left / cost))
            if capacity > 0:
                new_model = row["model"] not in models
                eligible.append(
                    (-score(row, weights, new_model), sku, capacity, row, new_model)
                )
        if not eligible:
            return counts
        _, sku, capacity, row, new_model = min(eligible)
        quantity = 1 if new_model and weights[3] else capacity
        counts[sku] = counts.get(sku, 0) + quantity
        gaps[row["grade"]] -= quantity
        models.add(row["model"])
        if left is not None:
            left -= quantity * costs[sku]


def review_lines(plan, quantities, budget):
    rows = {row["sku"]: row for row in plan["selection"]["rows"]}
    gaps = {tuple(row["grade"]): row["gap"] for row in plan["grades"]}
    known_cost = Decimal(0)
    lines = []
    for sku, count in sorted(quantities.items()):
        if not count:
            continue
        row = rows.get(sku)
        if row is None or count > row["maximum"] or count > gaps[tuple(row["grade"])]:
            raise HTTPException(
                422,
                "As quantidades excedem o limite do item ou a necessidade da grade.",
            )
        if row["cost"] is not None:
            known_cost += count * cents(row["cost"])
        elif budget is not None:
            raise HTTPException(
                422,
                "Todos os itens do pedido precisam de custo para usar um orçamento.",
            )
        gaps[tuple(row["grade"])] -= count
        lines.append({**row, "quantity": count})
    if not lines:
        raise HTTPException(422, "Inclua ao menos um item no rascunho.")
    if budget is not None and known_cost > cents(budget):
        raise HTTPException(422, "As quantidades excedem o orçamento.")
    return lines, {
        "known_cost": float(known_cost),
        "unknown_cost_units": sum(
            row["quantity"] for row in lines if row["cost"] is None
        ),
        "unallocated_units": sum(gaps.values()),
        "units": sum(row["quantity"] for row in lines),
    }
