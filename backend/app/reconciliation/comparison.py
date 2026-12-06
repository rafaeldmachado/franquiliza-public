from collections import Counter
from datetime import date, timedelta
from decimal import Decimal, localcontext

from .inputs import decimal_text

UNMAPPED_PREFIX = "unmapped:"


def totals(lines):
    result = Counter()
    with localcontext() as context:
        context.prec = 56
        for item in lines:
            quantity = Decimal(item["quantity"]) * Decimal(item.get("factor", "1"))
            result[item["product_id"], item["unit"]] += quantity
    return result


def quantities(expected, observed, complete):
    if expected is None:
        return "unverified"
    if observed > expected:
        return "excess"
    if observed < expected:
        return "short" if complete else "pending"
    return "match"


def invoice_comparison(invoice, parcels):
    billed = totals(
        {**item, **item["mapping"]} for item in invoice["items"] if item["mapping"]
    )
    counted = totals(item for parcel in parcels for item in parcel["items"])
    accepted = totals(
        item
        for parcel in parcels
        if parcel["status"] == "accepted"
        for item in parcel["items"]
    )
    unmapped = [item for item in invoice["items"] if not item["mapping"]]
    return billed, counted, accepted, unmapped


def invoice_rows(invoice, billed, counted, accepted, unmapped, products):
    unidentified_counts = any(key[0].startswith(UNMAPPED_PREFIX) for key in counted)
    return [
        {
            **products[product, measure],
            "billed": decimal_text(billed[product, measure]),
            "counted": decimal_text(counted[product, measure]),
            "accepted": decimal_text(accepted[product, measure]),
            "count_status": quantities(
                None
                if (
                    product.startswith(UNMAPPED_PREFIX)
                    or (unmapped and (product, measure) not in billed)
                    or (
                        unidentified_counts
                        and counted[product, measure] < billed[product, measure]
                    )
                )
                else billed[product, measure],
                counted[product, measure],
                invoice["closed"],
            ),
            "acceptance_status": quantities(
                None
                if (
                    product.startswith(UNMAPPED_PREFIX)
                    or (unmapped and (product, measure) not in billed)
                )
                else billed[product, measure],
                accepted[product, measure],
                invoice["closed"],
            ),
        }
        for product, measure in sorted(billed.keys() | counted.keys())
    ]


def order_rows(order, billed, counted, accepted, unmapped, products):
    ordered = totals(order["items"])
    return [
        {
            **products[key],
            "ordered": decimal_text(ordered[key]),
            "billed": decimal_text(billed[key]),
            "counted": decimal_text(counted[key]),
            "accepted": decimal_text(accepted[key]),
            "pending": decimal_text(max(Decimal(0), ordered[key] - accepted[key])),
            "billing_status": quantities(
                None
                if key[0].startswith(UNMAPPED_PREFIX)
                or (unmapped and billed[key] <= ordered[key])
                else ordered[key],
                billed[key],
                order["closed"],
            ),
            "fulfillment_status": quantities(
                None if key[0].startswith(UNMAPPED_PREFIX) else ordered[key],
                accepted[key],
                order["closed"],
            ),
        }
        for key in sorted(ordered.keys() | billed.keys() | counted.keys())
    ]


def payment_comparison(invoice):
    schedule = invoice["installments"]
    terms = invoice["terms"]
    if not schedule or not terms:
        return {
            "status": "unverified",
            "issues": [
                message
                for missing, message in (
                    (not schedule, "A NF-e não informa parcelas."),
                    (not terms, "As condições acordadas ainda não foram cadastradas."),
                )
                if missing
            ],
        }

    issues = []
    missing = []
    expected = terms["installments"]
    if expected and len(expected) != len(schedule):
        issues.append("O número de parcelas é diferente do acordado.")
    # The agreed rows are entered chronologically. With no due dates, use
    # distinct installment numbers when only amounts are being compared.
    complete_dates = all(item["due"] for item in schedule)
    numbers = [item["number"] for item in schedule]
    unique_numbers = all(
        number and number.isascii() and number.isdecimal() for number in numbers
    )
    unique_numbers = unique_numbers and len({int(number) for number in numbers}) == len(
        schedule
    )
    checks_dates = any(item["due"] or item["days"] is not None for item in expected)
    if complete_dates:
        schedule = sorted(schedule, key=lambda row: (row["due"], row["number"] or ""))
    elif unique_numbers:
        schedule = sorted(schedule, key=lambda row: int(row["number"]))
    if checks_dates and not complete_dates:
        missing.append("A NF-e tem parcelas sem vencimento.")
    if complete_dates or unique_numbers or len(schedule) == 1:
        for index, (agreed, actual) in enumerate(zip(expected, schedule), 1):
            due = agreed["due"]
            if agreed["days"] is not None:
                if not invoice["issued"]:
                    missing.append("A data de emissão não está disponível.")
                else:
                    try:
                        due = (
                            date.fromisoformat(invoice["issued"])
                            + timedelta(days=agreed["days"])
                        ).isoformat()
                    except OverflowError:
                        missing.append(
                            "O prazo não produz uma data de vencimento válida."
                        )
            if due and actual["due"] and due != actual["due"]:
                issues.append(f"Vencimento diferente na parcela {index}.")
            if agreed["amount"] and actual["amount"] is None:
                missing.append(f"Valor ausente na parcela {index}.")
            elif agreed["amount"] and Decimal(agreed["amount"]) != Decimal(
                actual["amount"]
            ):
                issues.append(f"Valor diferente na parcela {index}.")
    elif any(item["amount"] is not None for item in expected):
        missing.append(
            "A NF-e não identifica a ordem das parcelas para comparar os valores."
        )
    if terms["total"] is not None:
        if any(item["amount"] is None for item in schedule):
            missing.append("Faltam valores para conferir o total das parcelas.")
        elif sum(Decimal(item["amount"]) for item in schedule) != Decimal(
            terms["total"]
        ):
            issues.append("O total das parcelas é diferente do acordado.")
    return {
        "status": "mismatch" if issues else "unverified" if missing else "match",
        "issues": list(dict.fromkeys(issues + missing)),
    }
