"""Read the same scoped Varejonline product, purchase and fiscal data as ERP sync."""

from collections import Counter, defaultdict
from decimal import Decimal

from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import array

from ..db import Connection
from ..erp_models import Document, DocumentLine, SourceRecord
from ..integrations.datasets import VisibleProduct as Product
from ..integrations.datasets import VisibleProductSource as ProductSource
from ..integrations.mapping import ident
from .inputs import decimal_text, number, unit


def scoped(model, access, connection_id=None):
    filters = [model.tenant_id == access.tenant_id, model.store_id == access.store_id]
    if connection_id is not None:
        filters.append(model.connection_id == connection_id)
    return filters


def connections(db, access):
    return db.scalars(
        select(Connection)
        .where(
            *scoped(Connection, access),
            Connection.provider == "varejonline",
            Connection.branch_id != "",
        )
        .order_by(Connection.branch_id, Connection.id)
    ).all()


def catalog_matches(db, access, connection_id, codes, code_type):
    if not codes:
        return {}
    fields = {
        "external_id": (ProductSource.external_id,),
        "sku": (
            Product.sku,
            ProductSource.payload["codigoInterno"].astext,
            ProductSource.payload["codigoSistema"].astext,
        ),
        "barcode": (Product.barcode,),
    }[code_type]
    predicates = [field.in_(codes) for field in fields]
    if code_type == "barcode":
        predicates.append(
            Product.attributes["additional_barcodes"].has_any(array(sorted(codes)))
        )
    result = defaultdict(list)
    for product, source in db.execute(
        select(Product, ProductSource)
        .join(ProductSource, Product.id == ProductSource.id)
        .where(
            *scoped(Product, access, connection_id),
            *scoped(ProductSource, access, connection_id),
            ProductSource.mapping_error.is_(None),
            ProductSource.resource == "products",
            Product.is_parent.is_not(True),
            or_(*predicates),
        )
        .order_by(Product.name, ProductSource.external_id)
    ):
        entry = {
            "product_id": source.external_id,
            "code": product.sku or product.barcode or source.external_id,
            "name": product.name,
            "unit": unit(product.unit),
        }
        additional = product.attributes.get("additional_barcodes")
        identifiers = {
            "external_id": (source.external_id,),
            "sku": (
                product.sku,
                source.payload.get("codigoInterno"),
                source.payload.get("codigoSistema"),
            ),
            "barcode": (
                product.barcode,
                *(additional if isinstance(additional, list) else []),
            ),
        }[code_type]
        for code in {str(value) for value in identifiers if value is not None} & codes:
            result[code].append(entry)
    return result


def order_documents(access, connection):
    return (
        select(Document, SourceRecord)
        .join(SourceRecord, Document.id == SourceRecord.id)
        .where(
            *scoped(Document, access, connection.id),
            *scoped(SourceRecord, access, connection.id),
            Document.kind == "purchase_order",
            Document.direction == "inbound",
            Document.location_external_id == connection.branch_id,
            Document.status != "canceled",
            SourceRecord.resource == "purchase_orders",
            SourceRecord.mapping_error.is_(None),
        )
    )


def purchase_items(db, access, connection, document):
    lines = db.scalars(
        select(DocumentLine)
        .where(
            *scoped(DocumentLine, access, connection.id),
            DocumentLine.document_id == document.id,
        )
        .order_by(DocumentLine.line_key)
        .limit(1001)
    ).all()
    matches = catalog_matches(
        db,
        access,
        connection.id,
        {line.product_external_id for line in lines if line.product_external_id},
        "external_id",
    )
    items = []
    if not 1 <= len(lines) <= 1000:
        raise ValueError("O pedido deve conter entre 1 e 1.000 itens.")
    measures = {}
    for line in lines:
        found = matches.get(line.product_external_id, [])
        measure = unit(line.unit)
        if not found or not measure or measure.isdecimal() or line.quantity is None:
            raise ValueError(
                "O pedido tem produto ou unidade sem correspondência no ERP."
            )
        if measures.setdefault(line.product_external_id, measure) != measure:
            raise ValueError(
                "O mesmo produto aparece no pedido com unidades diferentes."
            )
        items.append(
            {
                **found[0],
                "unit": measure,
                "quantity": number(decimal_text(line.quantity)),
            }
        )
    return items


def receipt_evidence(db, access, connection, keys):
    if not keys or connection is None:
        return {}
    invoices = defaultdict(list)
    for fiscal, source in db.execute(
        select(Document, SourceRecord)
        .join(SourceRecord, Document.id == SourceRecord.id)
        .where(
            *scoped(Document, access, connection.id),
            *scoped(SourceRecord, access, connection.id),
            Document.kind == "goods_invoice",
            Document.location_external_id == connection.branch_id,
            Document.direction == "inbound",
            Document.status == "authorized",
            Document.fiscal_key.in_(keys),
            SourceRecord.resource == "goods_invoices",
            SourceRecord.mapping_error.is_(None),
        )
    ):
        invoices[fiscal.fiscal_key].append(source.external_id)
    fiscal_by_id = {ids[0]: key for key, ids in invoices.items() if len(ids) == 1}
    if not fiscal_by_id:
        return {}
    references = Document.references["fiscal_documents"]
    candidates = defaultdict(list)
    for movement, source in db.execute(
        select(Document, SourceRecord)
        .join(SourceRecord, Document.id == SourceRecord.id)
        .where(
            *scoped(Document, access, connection.id),
            *scoped(SourceRecord, access, connection.id),
            Document.kind == "inbound_movement",
            Document.direction == "inbound",
            Document.operation == "COMPRA",
            Document.location_external_id == connection.branch_id,
            Document.status == "recorded",
            SourceRecord.resource == "inbound_movements",
            SourceRecord.mapping_error.is_(None),
            or_(
                *(
                    references.contains(
                        [{"idNotaFiscal": value, "tipoNotaFiscal": "MERCADORIA"}]
                    )
                    for identifier in fiscal_by_id
                    for value in (
                        [identifier, int(identifier)]
                        if identifier.isdecimal()
                        else [identifier]
                    )
                )
            ),
        )
    ):
        linked = movement.references["fiscal_documents"]
        for link in linked:
            key = (
                fiscal_by_id.get(ident(link.get("idNotaFiscal")))
                if isinstance(link, dict)
                else None
            )
            if key and link.get("tipoNotaFiscal") == "MERCADORIA":
                candidates[key].append((movement, source, linked))

    # A movement attached to several fiscal documents does not attribute its lines
    # to this NF-e individually. Multiple candidate movements remain ambiguous.
    matches = {
        key: records[0][:2]
        for key, records in candidates.items()
        if len(records) == 1
        and len(records[0][2]) == 1
        and records[0][2][0].get("status") in (None, "EMITIDO")
        and all(
            isinstance(records[0][1].payload.get(bucket), list)
            for bucket in ("itensDisponiveis", "itensIndisponiveis")
        )
    }
    if not matches:
        return {}
    lines = defaultdict(list)
    for line in db.scalars(
        select(DocumentLine).where(
            *scoped(DocumentLine, access, connection.id),
            DocumentLine.document_id.in_(
                [movement.id for movement, _ in matches.values()]
            ),
            DocumentLine.attributes["source_bucket"].astext.in_(
                ("itensDisponiveis", "itensIndisponiveis")
            ),
        )
    ):
        lines[line.document_id].append(line)
    result = {}
    for key, (movement, source) in matches.items():
        stock_rows = lines[movement.id]
        if not stock_rows or any(
            not line.product_external_id
            or not unit(line.unit)
            or line.quantity is None
            or line.quantity <= 0
            for line in stock_rows
        ):
            continue
        amounts = Counter()
        for line in stock_rows:
            amounts[line.product_external_id, unit(line.unit)] += line.quantity
        result[key] = (
            {
                "external_id": source.external_id,
                "date": movement.business_date,
                "observed_at": source.observed_at,
            },
            amounts,
        )
    return result


def posting_comparison(invoice, accepted, unmapped, evidence, products):
    if not evidence:
        return {
            "status": "unverified",
            "reason": "Sem entrada de compra atribuível à chave da NF-e.",
            "rows": [],
        }
    receipt, posted = evidence
    if not invoice["closed"] or unmapped:
        return {
            "status": "unverified",
            "receipt": receipt,
            "rows": [],
            "reason": "Conclua a conferência e resolva os itens sem vínculo para comparar o lançamento.",
        }
    expected_units, actual_units = defaultdict(set), defaultdict(set)
    for product, measure in accepted:
        expected_units[product].add(measure)
    for product, measure in posted:
        actual_units[product].add(measure)
    conflicting = {
        product
        for product in expected_units.keys() & actual_units.keys()
        if expected_units[product] != actual_units[product]
    }
    rows = []
    for key in sorted(accepted.keys() | posted.keys()):
        product, measure = key
        label = products.get(
            key,
            {
                "product_id": product,
                "code": product,
                "name": f"Produto ERP {product}",
                "unit": measure,
            },
        )
        actual = posted.get(key, Decimal(0))
        expected = accepted.get(key, Decimal(0))
        rows.append(
            {
                **label,
                "posted": decimal_text(actual),
                "accepted": decimal_text(expected),
                "status": "unverified"
                if product in conflicting
                else "match"
                if actual == expected
                else "mismatch",
            }
        )
    status = (
        "mismatch"
        if any(row["status"] == "mismatch" for row in rows)
        else "unverified"
        if conflicting
        else "match"
    )
    return {
        "status": status,
        "receipt": receipt,
        "rows": rows,
        "reason": "A unidade lançada no ERP difere da unidade conferida."
        if conflicting
        else None,
    }
