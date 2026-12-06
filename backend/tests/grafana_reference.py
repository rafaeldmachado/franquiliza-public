"""Execute exported Grafana SQL against masked legacy facts in PostgreSQL.

Only the clock, Grafana macros and schema are substituted. This oracle is
independent of canonical ingestion and the DuckDB report implementation.
"""

from collections import defaultdict
from datetime import datetime, date, time
from decimal import Decimal
import json
import re
from psycopg import sql
from psycopg.types.json import Jsonb
from app.bi.fixtures import DIRECTORY, read_fixture
from app.db import engine

TABLES = {
    "orders": "pedido",
    "order_history": "pedido",
    "items": "item",
    "products": "produto",
    "customers": "terceiro",
    "sellers": "representante",
    "receivables": "contareceber",
    "payables": "contapagar",
    "payment_schedules": "itempagamento",
    "bank_transactions": "transacaocontacorrente",
}
TYPES = {
    "integer",
    "bigint",
    "double precision",
    "boolean",
    "character varying",
    "text",
    "jsonb",
    "date",
}


def load_reference(connection):
    assert engine.url.database.endswith("_test")
    fixture = read_fixture()
    tables = defaultdict(list)
    for column in json.loads((DIRECTORY / "source-schema.json").read_text()):
        assert column["data_type"] in TYPES
        tables[column["table_name"]].append(column)
    connection.execute("DROP SCHEMA IF EXISTS grafana_reference CASCADE")
    connection.execute("CREATE SCHEMA grafana_reference")
    for name, columns in tables.items():
        fields = sql.SQL(",").join(
            sql.SQL("{} {}").format(
                sql.Identifier(c["column_name"]), sql.SQL(c["data_type"])
            )
            for c in columns
        )
        connection.execute(
            sql.SQL("CREATE TABLE grafana_reference.{} ({})").format(
                sql.Identifier(name), fields
            )
        )
    for resource, name in TABLES.items():
        columns = tables[name]
        with connection.cursor().copy(
            sql.SQL("COPY grafana_reference.{} ({}) FROM STDIN").format(
                sql.Identifier(name),
                sql.SQL(",").join(sql.Identifier(c["column_name"]) for c in columns),
            )
        ) as copy:
            for item in fixture["resources"][resource]:
                row = dict(item)
                if name == "pedido":
                    row["data_date"] = datetime.strptime(row["data"], "%d-%m-%Y").date()
                copy.write_row(
                    [
                        Jsonb(row[c["column_name"]])
                        if row.get(c["column_name"]) is not None
                        and c["data_type"] == "jsonb"
                        else row.get(c["column_name"])
                        for c in columns
                    ]
                )
    # Earlier bank rows retain the exported daily aggregate grain. Negative keys
    # are local oracle keys; no test calls these actual individual transactions.
    for n, row in enumerate(fixture["resources"]["bank_history"]):
        connection.execute(
            'INSERT INTO grafana_reference.transacaocontacorrente(id,"dataTransacao",valor) VALUES(%s,%s,%s)',
            (-n - 1, row["day"] + " 12:00:00", row["net"]),
        )
    connection.execute("SET search_path=grafana_reference,public")
    connection.execute("SET TIME ZONE 'America/Sao_Paulo'")
    return fixture


def run_reference(connection, fixture, entry):
    statement = entry["sql"].replace("public.", "grafana_reference.")
    captured = datetime.fromisoformat(fixture["manifest"]["captured_at"])
    stamp = "TIMESTAMPTZ '" + captured.isoformat() + "'"
    statement = re.sub(r"\bnow\(\)", stamp, statement, flags=re.I)
    statement = re.sub(r"\bcurrent_timestamp\b", stamp, statement, flags=re.I)
    statement = re.sub(
        r"\bcurrent_date\b",
        "DATE '" + captured.date().isoformat() + "'",
        statement,
        flags=re.I,
    )
    statement = re.sub(
        r"\blocaltime\b",
        "TIME '" + captured.time().isoformat() + "'",
        statement,
        flags=re.I,
    )
    replacements = {"${cooldown:raw}": "30", "${vendedora:raw}": "0"}
    for key in ("from", "to"):
        day = fixture["manifest"]["start" if key == "from" else "end"]
        instant = datetime.fromisoformat(
            day + ("T00:00:00-03:00" if key == "from" else "T23:59:59-03:00")
        )
        replacements["${__" + key + ":date:seconds}"] = str(int(instant.timestamp()))
        replacements["${__" + key + ":date:YYYY.MM.DD}"] = day.replace("-", ".")
    for key, value in replacements.items():
        statement = statement.replace(key, value)
    statement = re.sub(r"set time zone '[^']*';", "", statement, flags=re.I)
    cursor = connection.execute(statement)
    return [
        dict(zip([c.name for c in cursor.description], row, strict=True))
        for row in cursor.fetchall()
    ]


def json_values(value):
    if isinstance(value, (date, datetime, time, Decimal)):
        return str(value)
    raise TypeError(type(value).__name__)


if __name__ == "__main__":
    raw = engine.raw_connection()
    try:
        connection = raw.driver_connection
        fixture = load_reference(connection)
        result = []
        for entry in json.loads((DIRECTORY / "reference-queries.json").read_text()):
            data = run_reference(connection, fixture, entry)
            result.append(
                {**{k: v for k, v in entry.items() if k != "sql"}, "rows": data}
            )
            print(
                entry["dashboard"],
                entry["panel_id"],
                entry["ref"],
                len(data),
                flush=True,
            )
        with open("/tmp/franquiliza-grafana-oracle.json", "w") as target:
            json.dump(result, target, ensure_ascii=False, default=json_values)
    finally:
        raw.rollback()
        raw.close()
