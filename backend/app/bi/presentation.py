"""Typed presentation primitives; exact values remain Decimal until JSON serialization."""

from datetime import date, datetime
from decimal import Decimal


def serializable(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: serializable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [serializable(item) for item in value]
    return value


def rows(con, sql, params=None):
    cursor = con.execute(sql, params or [])
    columns = [column[0] for column in cursor.description]
    return [dict(zip(columns, values, strict=True)) for values in cursor.fetchall()]


def one(con, sql, params=None):
    return rows(con, sql, params)[0]


def metric(key, label, value, format="number", context="", previous=None):
    change = None
    if value is not None and previous is not None and previous > 0:
        change = (value - previous) / previous
    return {
        "id": key,
        "label": label,
        "value": value,
        "format": format,
        "context": context,
        "previous": previous,
        "change": change,
    }


def column(key, label, format="text"):
    return {"key": key, "label": label, "format": format}


def table(key, title, columns, items, request=None, description=""):
    next_offset = None
    if request is not None:
        if len(items) > request.limit:
            next_offset = request.offset + request.limit
        items = items[: request.limit]
    return {
        "id": key,
        "title": title,
        "columns": columns,
        "rows": items,
        "next_offset": next_offset,
        "description": description,
    }


def chart(key, title, items, series, format="money", description=""):
    # Missing observations remain gaps. Forecasts and actuals have different horizons.
    return {
        "id": key,
        "title": title,
        "format": format,
        "description": description,
        "series": [{"key": field, "label": label} for field, label in series],
        "points": [
            {
                "key": str(item["label"]),
                "label": str(item["label"]),
                "values": {field: item.get(field) for field, _ in series},
            }
            for item in items
        ],
    }


def report(metrics=(), charts=(), tables=(), notes=(), actions=()):
    return {
        "metrics": list(metrics),
        "charts": list(charts),
        "tables": list(tables),
        "notes": list(notes),
        "actions": list(actions),
    }
