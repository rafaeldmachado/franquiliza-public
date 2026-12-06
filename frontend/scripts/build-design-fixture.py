"""Build only masked aggregates for the local design workbench; never connects to an ERP."""

from pathlib import Path
from datetime import datetime, date, timedelta
from collections import defaultdict
from decimal import Decimal
import sys
import gzip, hashlib, json

root = Path(__file__).resolve().parents[2]
source = root / "backend/fixtures/grafana/retail-masked.json.gz"
raw = source.read_bytes()
fixture = json.loads(gzip.decompress(raw))
resources = fixture["resources"]
clock = date.fromisoformat(fixture["manifest"]["end"][:10])
orders = {str(o["id"]): o for o in resources["order_history"] + resources["orders"]}
rows = []
first = {}
for order in orders.values():
    if order["cancelado"]:
        continue
    day = datetime.strptime(order["data"], "%d-%m-%Y").date()
    amount = Decimal(str(order["valorLiquido"])) - Decimal(
        str(order["valorAdiantamento"])
    )
    customer = order.get("idCliente")
    rows.append((day, amount, order))
    if customer and customer != 1:
        first[customer] = min(first.get(customer, day), day)


def total(values):
    return round(float(sum(values, Decimal(0))), 2)


def period(start, end):
    selected = [row for row in rows if start <= row[0] <= end]
    days, sellers, customers = defaultdict(list), defaultdict(list), defaultdict(list)
    for day, amount, order in selected:
        days[day].append(amount)
        sellers[order.get("idRepresentante")].append(amount)
        if order.get("idCliente") in first:
            customers[order["idCliente"]].append((day, amount))
    cohort = {customer for customer, day in first.items() if day < start}
    returning = cohort.intersection(customers)
    daily = []
    current, cumulative = start, Decimal(0)
    while current <= end:
        value = sum(days[current], Decimal(0))
        cumulative += value
        daily.append(
            {
                "date": current.isoformat(),
                "revenue": round(float(value), 2),
                "cumulative": round(float(cumulative), 2),
            }
        )
        current += timedelta(days=1)
    count = len(selected)
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "revenue": total(amount for _, amount, _ in selected),
        "transactions": count,
        "ticket": total(amount for _, amount, _ in selected) / count if count else 0,
        "daily": daily,
        "sellers": sorted(
            [
                {
                    "label": f"Representante {seller}",
                    "revenue": total(values),
                    "transactions": len(values),
                }
                for seller, values in sellers.items()
            ],
            key=lambda v: -v["revenue"],
        ),
        "cohort": len(cohort),
        "returned": len(returning),
        "newCustomers": len(
            [customer for customer in customers if first[customer] >= start]
        ),
        "retention": round(len(returning) / len(cohort) * 100, 2) if cohort else None,
        "customers": sorted(
            [
                {
                    "name": f"Cliente {customer}",
                    "visits": len(values),
                    "revenue": total(amount for _, amount in values),
                    "lastPurchase": max(day for day, _ in values).isoformat(),
                    "cohort": first[customer].strftime("%Y-%m"),
                }
                for customer, values in customers.items()
            ],
            key=lambda v: -v["revenue"],
        )[:40],
    }


month = clock.replace(day=1)
last_month_end = month - timedelta(days=1)
week = clock - timedelta(days=clock.weekday())
three_month_start = date(
    clock.year if clock.month > 2 else clock.year - 1, (clock.month - 3) % 12 + 1, 1
)
ranges = {
    "this_month": (month, clock),
    "last_month": (last_month_end.replace(day=1), last_month_end),
    "this_week": (week, clock),
    "last_week": (week - timedelta(days=7), week - timedelta(days=1)),
    "this_year": (clock.replace(month=1, day=1), clock),
    "last_3_months": (three_month_start, clock),
    "detail_window": (date.fromisoformat(fixture["manifest"]["start"][:10]), clock),
}
periods = {name: period(*bounds) for name, bounds in ranges.items()}
hourly = []
cumulative = Decimal(0)
for hour in range(8, int(fixture["manifest"]["captured_at"][11:13]) + 1):
    cumulative += sum(
        (
            amount
            for day, amount, order in rows
            if day == clock and int(order["horario"][:2]) == hour
        ),
        Decimal(0),
    )
    hourly.append({"hour": f"{hour:02d}h", "value": round(float(cumulative), 2)})
output = {
    "source": "Grafana mascarado · snapshot local",
    "clock": clock.isoformat(),
    "sha256": hashlib.sha256(raw).hexdigest(),
    "periods": periods,
    "intraday": hourly,
    "missing": ["confirmed_cash_balance", "physical_inventory_balance", "sales_target"],
}
sys.path.insert(0, str(root / "backend"))
from app.bi.evidence import finance_reference, inventory_reference

bank = json.load(gzip.open(root / "backend/fixtures/grafana/bank-masked.json.gz"))
inventory = json.load(
    gzip.open(root / "backend/fixtures/grafana/inventory-masked.json.gz")
)
output["finance"] = finance_reference(bank, fixture, clock)
output["inventory"] = inventory_reference(
    inventory,
    fixture,
    date.fromisoformat(fixture["manifest"]["start"][:10]),
    datetime.fromisoformat(inventory["stock"][0]["observed_at"]).date(),
)
output["evidence_sha256"] = {
    name: hashlib.sha256(
        (root / f"backend/fixtures/grafana/{name}-masked.json.gz").read_bytes()
    ).hexdigest()
    for name in ["bank", "inventory"]
}
output["orderFacts"] = [
    {
        "day": day.isoformat(),
        "amount": round(float(amount), 2),
        "seller": f"Representante {order.get('idRepresentante')}",
        "customer": str(order.get("idCliente"))
        if order.get("idCliente") in first
        else None,
        "hour": order.get("horario", "12:00:00"),
    }
    for day, amount, order in rows
]
output["firstPurchases"] = {
    str(customer): day.isoformat() for customer, day in first.items()
}
output["missing"] = ["bank_reported_available_balance", "sales_target"]
path = root / "frontend/design-system/reference-data.json"
path.write_text(json.dumps(output, ensure_ascii=False, separators=(",", ":")) + "\n")
print(f"Wrote {path.relative_to(root)} ({path.stat().st_size} bytes)")
print(
    "Detail revenue:",
    periods["detail_window"]["revenue"],
    "transactions:",
    periods["detail_window"]["transactions"],
)
