from .inputs import MAX_COLUMNS, number, unit
from .source import catalog_matches


def sheet_preview(db, access, connection, sheets, rows, columns, code_type):
    if not rows or not any(rows[0]):
        return {
            "sheets": sheets,
            "headers": [],
            "sample": [],
            "items": [],
            "issues": [
                {"message": "A primeira linha deve conter os nomes das colunas."}
            ],
        }
    width = min(MAX_COLUMNS, max(len(row) for row in rows))
    headers = [*rows[0], *([None] * width)][:width]
    preview = {
        "sheets": sheets,
        "headers": headers,
        "sample": rows[1:6],
        "items": [],
        "issues": [],
    }
    selected = [index for index in columns if index is not None]
    if len(selected) != 3:
        preview["issues"].append(
            {"message": "Mapeie as colunas de produto, quantidade e unidade."}
        )
        return preview
    if len(set(selected)) != 3 or any(index >= width for index in selected):
        preview["issues"].append(
            {"message": "Selecione três colunas diferentes e válidas."}
        )
        return preview

    code_column, quantity_column, unit_column = columns
    entries = []
    for row_number, row in enumerate(rows[1:], 2):
        if not any(row):
            continue
        row = [*row, *([""] * width)]
        code, count, measure = row[code_column], row[quantity_column], row[unit_column]
        measure = unit(measure)
        if (
            not code
            or not measure
            or len(code) > 160
            or len(measure) > 30
            or measure.isdecimal()
        ):
            preview["issues"].append(
                {
                    "row": row_number,
                    "message": "Confira o código e a unidade do produto.",
                }
            )
            continue
        try:
            count = number(count)
        except ValueError:
            preview["issues"].append(
                {
                    "row": row_number,
                    "message": "Informe uma quantidade positiva em números, sem separador de milhar.",
                }
            )
            continue
        entries.append((row_number, code, count, measure))

    products = catalog_matches(
        db, access, connection.id, {entry[1] for entry in entries}, code_type
    )
    product_units = {}
    for row_number, code, count, measure in entries:
        candidates = products.get(code, [])
        if len(candidates) != 1:
            issue = (
                "Código ambíguo no catálogo."
                if candidates
                else "Produto sem correspondência no catálogo."
            )
            preview["issues"].append({"row": row_number, "message": issue})
            continue
        product = candidates[0]
        if product_units.setdefault(product["product_id"], measure) != measure:
            preview["issues"].append(
                {
                    "row": row_number,
                    "message": "O mesmo produto aparece com unidades diferentes.",
                }
            )
            continue
        preview["items"].append(
            {**product, "unit": measure, "quantity": count, "row": row_number}
        )

    if not entries and not preview["issues"]:
        preview["issues"].append({"message": "A planilha não contém itens."})
    return preview
