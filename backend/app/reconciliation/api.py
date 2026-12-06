from collections import Counter, defaultdict
from datetime import date
from decimal import localcontext
import re
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, StringConstraints, model_validator
from sqlalchemy import or_, select
from starlette.concurrency import run_in_threadpool

from ..auth import authorize, identity, store_access
from ..db import Record, now, tenant_session
from ..erp_models import Document, Location, SourceRecord
from ..integrations.storage import digest
from ..operations import audit, lock_store
from .comparison import (
    UNMAPPED_PREFIX,
    invoice_comparison,
    invoice_rows,
    order_rows,
    payment_comparison,
)
from .imports import sheet_preview
from .inputs import (
    MAX_COLUMNS,
    MAX_ITEMS,
    MAX_UPLOAD,
    number,
    parse_nfe,
    read_sheet,
    unit,
)
from .source import (
    catalog_matches,
    connections,
    order_documents,
    posting_comparison,
    purchase_items,
    receipt_evidence,
    scoped,
)

router = APIRouter(prefix="/api/v1/stores/{store_id}/receiving", tags=["receiving"])
ORDER, INVOICE, PARCEL = "receiving_order", "receiving_invoice", "receiving_parcel"
Code = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)
]
Measure = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)
]
CodeType = Literal["sku", "barcode", "external_id"]
Column = Annotated[int | None, Query(ge=0, lt=MAX_COLUMNS)]


class MappingInput(BaseModel):
    product_id: Code | None = None
    factor: Measure | None = None


class CountItem(BaseModel):
    product_id: Code | None = None
    code: Code | None = None
    unit: Measure
    quantity: Measure

    @model_validator(mode="after")
    def check_identifier(self):
        if bool(self.product_id) == bool(self.code):
            raise ValueError(
                "Identifique o produto do catálogo ou informe o código observado."
            )
        return self


class ParcelInput(BaseModel):
    label: Code
    items: list[CountItem] = Field(min_length=1, max_length=MAX_ITEMS)
    replaces: Code | None = None
    version: int | None = Field(default=None, ge=1)


class Decision(BaseModel):
    status: Literal["flagged", "rejected", "accepted"]
    reason: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = (
        ""
    )
    version: int = Field(ge=1)


class Closing(BaseModel):
    closed: bool


class AgreedInstallment(BaseModel):
    due: date | None = None
    days: int | None = Field(default=None, ge=0, le=3650)
    amount: Measure | None = None

    @model_validator(mode="after")
    def check_terms(self):
        if (self.due and self.days is not None) or (
            self.due is None and self.days is None and self.amount is None
        ):
            raise ValueError("Use uma data ou um prazo e/ou informe um valor.")
        return self


class TermsInput(BaseModel):
    installments: list[AgreedInstallment] = Field(default_factory=list, max_length=120)
    total: Measure | None = None


def problem(message, status=422):
    return HTTPException(status, message)


def read_access(store_id, claims=Depends(identity)):
    access, grants = store_access(claims, store_id)
    if "receiving:read" not in grants:
        raise problem("Sem permissão para esta ação", 403)
    return access, grants


def write_access(store_id, claims=Depends(identity)):
    return authorize(claims, store_id, "receiving:write")


def terms_access(store_id, claims=Depends(identity)):
    return authorize(claims, store_id, "receiving:terms")


def records(access, kind):
    return select(Record).where(*scoped(Record, access), Record.kind == kind)


def require_record(db, access, kind, identifier):
    record = db.scalar(records(access, kind).where(Record.id == identifier))
    if not record:
        raise problem("Registro de recebimento não encontrado.", 404)
    return record


def require_connection(db, access, identifier):
    connection = next(
        (item for item in connections(db, access) if item.id == identifier), None
    )
    if connection is None:
        raise problem("Conexão Varejonline da loja não encontrada.", 404)
    return connection


def child_records(db, access, kind, parent, field):
    return db.scalars(
        records(access, kind)
        .where(Record.data[field].as_string() == parent)
        .order_by(Record.updated_at, Record.id)
    ).all()


def order_invoice(db, access, order_id, invoice_id):
    order = require_record(db, access, ORDER, order_id)
    invoice = require_record(db, access, INVOICE, invoice_id)
    if invoice.data["order_id"] != order.id:
        raise problem("NF-e não encontrada neste pedido.", 404)
    return order, invoice


def require_open(*records):
    if any(record.data["closed"] for record in records):
        raise problem("Reabra a conferência para registrar alterações.", 409)


def create_record(db, access, kind, source_id, data):
    record = Record(
        tenant_id=access.tenant_id,
        store_id=access.store_id,
        kind=kind,
        source_id=source_id,
        data=data,
    )
    db.add(record)
    db.flush()
    event = {"record_id": record.id}
    if kind == PARCEL:
        event.update(
            invoice_id=data["invoice_id"], version=data["version"], items=data["items"]
        )
    audit(db, access, kind + ".created", event)
    return record


def update_record(db, access, record, action, values):
    data = {**record.data, **values}
    if record.data != data:
        record.data = data
        record.updated_at = now()
        event = {"record_id": record.id}
        if record.kind == PARCEL:
            event.update(invoice_id=data["invoice_id"], **values)
        audit(db, access, record.kind + "." + action, event)


async def read_upload(request):
    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > MAX_UPLOAD:
            raise problem("O arquivo deve ter até 4 MB.", 413)
        content.extend(chunk)
    return bytes(content)


def checked(function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except ValueError as exc:
        raise problem(str(exc)) from exc


@router.get("/orders")
def list_orders(
    q: Annotated[str, Query(max_length=160)] = "", auth=Depends(read_access)
):
    access, _ = auth
    with tenant_session(access) as db:
        query = records(access, ORDER)
        if q.strip():
            query = query.where(
                Record.data["reference"]
                .as_string()
                .icontains(q.strip(), autoescape=True)
            )
        history = db.scalars(
            query.order_by(Record.updated_at.desc(), Record.id).limit(50)
        ).all()
        return [
            {
                "id": order.id,
                "reference": order.data["reference"],
                "closed": order.data["closed"],
                "origin": order.data["origin"],
            }
            for order in history
        ]


@router.get("/sources")
def list_sources(auth=Depends(read_access)):
    access, _ = auth
    with tenant_session(access) as db:
        return [
            {
                "id": connection.id,
                "branch": connection.branch_id,
                "status": connection.status,
                "last_sync": connection.last_sync,
            }
            for connection in connections(db, access)
        ]


@router.get("/sources/{connection_id}/orders")
def source_orders(
    connection_id,
    q: Annotated[str, Query(max_length=160)] = "",
    auth=Depends(read_access),
):
    access, _ = auth
    with tenant_session(access) as db:
        connection = require_connection(db, access, connection_id)
        query = order_documents(access, connection)
        if q.strip():
            query = query.where(
                or_(
                    Document.number.icontains(q.strip(), autoescape=True),
                    SourceRecord.external_id == q.strip(),
                    SourceRecord.payload["referenciaPedidoFornecedor"].astext.icontains(
                        q.strip(), autoescape=True
                    ),
                )
            )
        return [
            {
                "id": row.id,
                "external_id": source.external_id,
                "number": row.number or source.external_id,
                "date": row.business_date,
                "status": row.source_status,
                "supplier": (source.payload.get("fornecedor") or {}).get("nome"),
            }
            for row, source in db.execute(
                query.order_by(
                    Document.business_date.desc().nulls_last(), Document.id
                ).limit(50)
            )
        ]


@router.get("/sources/{connection_id}/products")
def source_products(
    connection_id, code: Code, code_type: CodeType = "sku", auth=Depends(read_access)
):
    access, _ = auth
    with tenant_session(access) as db:
        connection = require_connection(db, access, connection_id)
        return catalog_matches(db, access, connection.id, {code}, code_type).get(
            code, []
        )[:50]


def save_order(
    db, access, connection, source_id, reference, origin, items, supplier=None
):
    existing = db.scalar(records(access, ORDER).where(Record.source_id == source_id))
    if existing:
        if origin == "spreadsheet" and existing.data["items"] != items:
            raise problem(
                "Já existe um pedido com esta referência e outros itens.", 409
            )
        return {"id": existing.id}
    order = create_record(
        db,
        access,
        ORDER,
        source_id,
        {
            "reference": reference,
            "origin": origin,
            "connection_id": connection.id,
            "items": items,
            "closed": False,
            "supplier": supplier,
        },
    )
    return {"id": order.id}


@router.post("/sources/{connection_id}/orders/{document_id}")
def select_order(connection_id, document_id, access=Depends(write_access)):
    with tenant_session(access, write=True) as db:
        lock_store(db, access)
        connection = require_connection(db, access, connection_id)
        selected = db.execute(
            order_documents(access, connection).where(Document.id == document_id)
        ).one_or_none()
        if not selected:
            raise problem("Pedido de compra não encontrado na loja.", 404)
        document, source = selected
        supplier = (source.payload.get("fornecedor") or {}).get("documento")
        return save_order(
            db,
            access,
            connection,
            f"erp:{connection.id}:{source.external_id}",
            document.number or source.external_id,
            "varejonline",
            checked(purchase_items, db, access, connection, document),
            supplier,
        )


def process_sheet(
    access, connection_id, content, sheet, columns, code_type, reference=None
):
    sheets, rows = checked(read_sheet, content, sheet)
    with tenant_session(access, write=reference is not None) as db:
        if reference is not None:
            lock_store(db, access)
        connection = require_connection(db, access, connection_id)
        preview = sheet_preview(
            db, access, connection, sheets, rows, columns, code_type
        )
        if reference is None:
            return preview
        if preview["issues"]:
            raise problem("Revise os problemas de mapeamento antes de importar.")
        items = [
            {key: value for key, value in item.items() if key != "row"}
            for item in preview["items"]
        ]
        return save_order(
            db,
            access,
            connection,
            f"sheet:{connection.id}:{reference.casefold()}",
            reference,
            "spreadsheet",
            items,
        )


@router.post("/sources/{connection_id}/sheet/preview")
async def preview_sheet(
    request: Request,
    connection_id,
    sheet: Annotated[int, Query(ge=0, le=1999)] = 0,
    code: Column = None,
    quantity: Column = None,
    unit_column: Column = None,
    code_type: CodeType = "sku",
    access=Depends(write_access),
):
    return await run_in_threadpool(
        process_sheet,
        access,
        connection_id,
        await read_upload(request),
        sheet,
        (code, quantity, unit_column),
        code_type,
    )


@router.post("/sources/{connection_id}/sheet")
async def save_sheet(
    request: Request,
    connection_id,
    reference: Code,
    sheet: Annotated[int, Query(ge=0, le=1999)] = 0,
    code: Column = None,
    quantity: Column = None,
    unit_column: Column = None,
    code_type: CodeType = "sku",
    access=Depends(write_access),
):
    return await run_in_threadpool(
        process_sheet,
        access,
        connection_id,
        await read_upload(request),
        sheet,
        (code, quantity, unit_column),
        code_type,
        reference,
    )


def order_products(order):
    return {item["product_id"]: item for item in order.data["items"]}


def product_unit(product, ordered):
    return ordered.get(product["product_id"], product)["unit"]


def document_id(value):
    return re.sub(r"[^A-Z0-9]", "", str(value or "").upper())


def import_invoice(access, order_id, content):
    invoice = checked(parse_nfe, content)
    content_hash = digest(invoice)
    with tenant_session(access, write=True) as db:
        lock_store(db, access)
        order = require_record(db, access, ORDER, order_id)
        existing = db.scalar(
            records(access, INVOICE).where(Record.source_id == invoice["key"])
        )
        if existing:
            if existing.data["order_id"] != order.id:
                raise problem(
                    "Esta chave de NF-e já está vinculada a outro pedido da loja.", 409
                )
            if existing.data["content_hash"] != content_hash:
                raise problem(
                    "A chave já foi importada com dados diferentes. Confira o XML.", 409
                )
            return {"id": existing.id, "duplicate": True}

        require_open(order)
        connection = require_connection(db, access, order.data["connection_id"])
        location = db.scalar(
            select(Location)
            .join(SourceRecord, SourceRecord.id == Location.id)
            .where(
                *scoped(Location, access, connection.id),
                *scoped(SourceRecord, access, connection.id),
                SourceRecord.resource == "branches",
                SourceRecord.external_id == connection.branch_id,
                SourceRecord.mapping_error.is_(None),
            )
        )
        recipient = document_id(location.tax_id) if location else ""
        supplier = document_id(order.data["supplier"])
        if recipient and document_id(invoice["recipient"]) != recipient:
            raise problem("O destinatário da NF-e é diferente da loja selecionada.")
        if supplier and document_id(invoice["issuer"]) != supplier:
            raise problem("O emitente da NF-e é diferente do fornecedor do pedido.")
        ordered = order_products(order)
        candidates = catalog_matches(
            db,
            access,
            connection.id,
            {item["barcode"] for item in invoice["items"] if item["barcode"]},
            "barcode",
        )
        for item in invoice["items"]:
            matches = candidates.get(item["barcode"], [])
            item["mapping"] = None
            item["mapping_issue"] = "ambiguous" if matches else "unmapped"
            if len(matches) == 1:
                product = matches[0]
                measure = product_unit(product, ordered)
                if measure and product["unit"] == measure == item["unit"]:
                    item["mapping"] = {**product, "factor": "1"}
                    item["mapping_issue"] = None
                else:
                    item["mapping_issue"] = "unit"
        record = create_record(
            db,
            access,
            INVOICE,
            invoice["key"],
            {
                **invoice,
                "content_hash": content_hash,
                "order_id": order.id,
                "closed": False,
                "terms": None,
            },
        )
        return {"id": record.id, "duplicate": False}


@router.post("/orders/{order_id}/invoices")
async def upload_invoice(request: Request, order_id, access=Depends(write_access)):
    return await run_in_threadpool(
        import_invoice, access, order_id, await read_upload(request)
    )


@router.put("/orders/{order_id}/invoices/{invoice_id}/items/{line_id}")
def set_mapping(
    order_id, invoice_id, line_id, body: MappingInput, access=Depends(write_access)
):
    with tenant_session(access, write=True) as db:
        lock_store(db, access)
        order, invoice = order_invoice(db, access, order_id, invoice_id)
        require_open(order, invoice)
        items = invoice.data["items"]
        item = next((item for item in items if item["line"] == line_id), None)
        if item is None:
            raise problem("Item da NF-e não encontrado.", 404)
        mapping = None
        if body.product_id:
            candidates = catalog_matches(
                db,
                access,
                order.data["connection_id"],
                {body.product_id},
                "external_id",
            ).get(body.product_id, [])
            if len(candidates) != 1:
                raise problem("Selecione um produto do catálogo da loja.")
            product = candidates[0]
            measure = product_unit(product, order_products(order))
            if not measure:
                raise problem("O produto não tem uma unidade cadastrada.")
            if item["unit"] != measure and not body.factor:
                raise problem(
                    "Informe quantas unidades de conferência equivalem a uma unidade da NF-e."
                )
            factor = checked(number, body.factor or "1")
            if item["unit"] == measure and factor != "1":
                raise problem("Unidades iguais devem usar fator 1.")
            mapping = {**product, "unit": measure, "factor": factor}
        updated = {
            **item,
            "mapping": mapping,
            "mapping_issue": None if mapping else "unmapped",
        }
        update_record(
            db,
            access,
            invoice,
            "mapped",
            {
                "items": [
                    updated if entry["line"] == line_id else entry for entry in items
                ],
            },
        )
        return {"id": invoice.id}


def parcel_items(db, access, order, body):
    ordered = order_products(order)
    matches = catalog_matches(
        db,
        access,
        order.data["connection_id"],
        {item.product_id for item in body.items if item.product_id},
        "external_id",
    )
    items = []
    seen = set()
    for item in body.items:
        measure = unit(item.unit)
        if item.product_id:
            candidates = matches.get(item.product_id, [])
            if len(candidates) != 1:
                raise problem("Selecione um produto do catálogo da loja.")
            product = {
                "product_id": item.product_id,
                "code": candidates[0]["code"],
                "name": candidates[0]["name"],
            }
            if product_unit(candidates[0], ordered) != measure:
                raise problem("Registre a contagem na unidade indicada para o produto.")
        else:
            product = {
                "product_id": UNMAPPED_PREFIX + item.code,
                "code": item.code,
                "name": "Produto sem vínculo",
            }
        key = product["product_id"], measure
        if key in seen:
            raise problem(
                "Some as quantidades do mesmo produto e unidade antes de salvar."
            )
        seen.add(key)
        items.append(
            {**product, "unit": measure, "quantity": checked(number, item.quantity)}
        )
    return sorted(items, key=lambda item: (item["product_id"], item["unit"]))


@router.post("/orders/{order_id}/invoices/{invoice_id}/parcels")
def save_parcel(order_id, invoice_id, body: ParcelInput, access=Depends(write_access)):
    with tenant_session(access, write=True) as db:
        lock_store(db, access)
        order, invoice = order_invoice(db, access, order_id, invoice_id)
        source_id = f"{invoice.id}:{body.label.casefold()}"
        existing = db.scalar(
            records(access, PARCEL).where(Record.source_id == source_id)
        )
        items = parcel_items(db, access, order, body)
        if existing and existing.data["items"] == items:
            return {"id": existing.id}
        require_open(order, invoice)
        if existing:
            if existing.id != body.replaces or existing.data["version"] != body.version:
                raise problem(
                    "Já há uma contagem para este volume. Atualize antes de corrigi-la.",
                    409,
                )
            if existing.data["status"] not in ("counted", "flagged"):
                raise problem("Este volume já recebeu uma decisão final.", 409)
            update_record(
                db,
                access,
                existing,
                "recounted",
                {
                    "items": items,
                    "version": body.version + 1,
                },
            )
            return {"id": existing.id}
        if body.replaces:
            raise problem(
                "O identificador do volume deve ser mantido na recontagem.", 409
            )
        parcel = create_record(
            db,
            access,
            PARCEL,
            source_id,
            {
                "order_id": order.id,
                "invoice_id": invoice.id,
                "label": body.label,
                "items": items,
                "status": "counted",
                "reason": "",
                "version": 1,
            },
        )
        return {"id": parcel.id}


@router.put("/orders/{order_id}/invoices/{invoice_id}/parcels/{parcel_id}")
def decide_parcel(
    order_id, invoice_id, parcel_id, body: Decision, access=Depends(write_access)
):
    with tenant_session(access, write=True) as db:
        lock_store(db, access)
        order, invoice = order_invoice(db, access, order_id, invoice_id)
        parcel = require_record(db, access, PARCEL, parcel_id)
        if parcel.data["invoice_id"] != invoice.id:
            raise problem("Volume não encontrado nesta NF-e.", 404)
        if (
            parcel.data["status"] == body.status
            and parcel.data["reason"] == body.reason
        ):
            return {"id": parcel.id}
        require_open(order, invoice)
        if parcel.data["version"] != body.version:
            raise problem("O volume foi atualizado. Recarregue a conferência.", 409)
        if parcel.data["status"] in ("accepted", "rejected"):
            raise problem("Este volume já recebeu uma decisão final.", 409)
        if body.status in ("flagged", "rejected") and not body.reason:
            raise problem("Informe o motivo da pendência ou recusa.")
        if body.status == "accepted" and any(
            item["product_id"].startswith(UNMAPPED_PREFIX)
            for item in parcel.data["items"]
        ):
            raise problem(
                "Resolva os produtos sem vínculo com uma recontagem antes de aceitar."
            )
        update_record(
            db,
            access,
            parcel,
            body.status,
            {
                "status": body.status,
                "reason": body.reason,
                "version": body.version + 1,
            },
        )
        return {"id": parcel.id}


@router.put("/orders/{order_id}/invoices/{invoice_id}/state")
def close_invoice(order_id, invoice_id, body: Closing, access=Depends(write_access)):
    with tenant_session(access, write=True) as db:
        lock_store(db, access)
        order, invoice = order_invoice(db, access, order_id, invoice_id)
        if invoice.data["closed"] == body.closed:
            return {"id": invoice.id}
        require_open(order)
        if body.closed and any(
            row.data["status"] in ("counted", "flagged")
            for row in child_records(db, access, PARCEL, invoice.id, "invoice_id")
        ):
            raise problem(
                "Decida todos os volumes contados ou sinalizados antes de concluir a NF-e.",
                409,
            )
        update_record(
            db,
            access,
            invoice,
            "closed" if body.closed else "reopened",
            {"closed": body.closed},
        )
        return {"id": invoice.id}


@router.put("/orders/{order_id}/state")
def close_order(order_id, body: Closing, access=Depends(write_access)):
    with tenant_session(access, write=True) as db:
        lock_store(db, access)
        order = require_record(db, access, ORDER, order_id)
        if body.closed and any(
            not row.data["closed"]
            for row in child_records(db, access, INVOICE, order.id, "order_id")
        ):
            raise problem(
                "Conclua a conferência das notas fiscais antes de encerrar o pedido.",
                409,
            )
        update_record(
            db,
            access,
            order,
            "closed" if body.closed else "reopened",
            {"closed": body.closed},
        )
        return {"id": order.id}


@router.put("/orders/{order_id}/invoices/{invoice_id}/terms")
def set_terms(order_id, invoice_id, body: TermsInput, access=Depends(terms_access)):
    installments = [
        {
            "due": item.due.isoformat() if item.due else None,
            "days": item.days,
            "amount": checked(number, item.amount, zero=True, scale=2)
            if item.amount
            else None,
        }
        for item in body.installments
    ]
    total = checked(number, body.total, zero=True, scale=2) if body.total else None
    terms = (
        {"installments": installments, "total": total}
        if installments or total is not None
        else None
    )
    with tenant_session(access, write=True) as db:
        lock_store(db, access)
        _, invoice = order_invoice(db, access, order_id, invoice_id)
        update_record(db, access, invoice, "terms_updated", {"terms": terms})
        return {"id": invoice.id}


@router.get("/orders/{order_id}")
def order_detail(order_id, auth=Depends(read_access)):
    access, grants = auth
    with localcontext() as context, tenant_session(access, repeatable_read=True) as db:
        context.prec = 56
        order = require_record(db, access, ORDER, order_id)
        invoices = child_records(db, access, INVOICE, order.id, "order_id")
        parcels = defaultdict(list)
        for parcel in child_records(db, access, PARCEL, order.id, "order_id"):
            parcels[parcel.data["invoice_id"]].append(
                {
                    "id": parcel.id,
                    "updated_at": parcel.updated_at,
                    **parcel.data,
                }
            )
        connection = next(
            (
                item
                for item in connections(db, access)
                if item.id == order.data["connection_id"]
            ),
            None,
        )
        evidence = receipt_evidence(
            db, access, connection, {row.source_id for row in invoices}
        )
        all_billed, all_counted, all_accepted = Counter(), Counter(), Counter()
        products = {
            (item["product_id"], item["unit"]): item for item in order.data["items"]
        }
        notes = []
        unmapped_count = 0
        for record in invoices:
            invoice = record.data
            volumes = parcels[record.id]
            billed, counted, accepted, unmapped = invoice_comparison(invoice, volumes)
            for item in (
                *(item["mapping"] for item in invoice["items"] if item["mapping"]),
                *(item for parcel in volumes for item in parcel["items"]),
            ):
                products.setdefault((item["product_id"], item["unit"]), item)
            all_billed.update(billed)
            all_counted.update(counted)
            all_accepted.update(accepted)
            unmapped_count += len(unmapped)
            detail = {
                "id": record.id,
                "key": invoice["key"],
                "closed": invoice["closed"],
                "number": invoice["number"],
                "issued": invoice["issued"],
                "items": invoice["items"],
                "parcels": volumes,
                "rows": invoice_rows(
                    invoice, billed, counted, accepted, unmapped, products
                ),
                "posting": posting_comparison(
                    invoice,
                    accepted,
                    unmapped,
                    evidence.get(record.source_id),
                    products,
                ),
            }
            if "receiving:terms" in grants:
                detail.update(
                    total=invoice["total"],
                    installments=invoice["installments"],
                    terms=invoice["terms"],
                    payment=payment_comparison(invoice),
                )
            notes.append(detail)
        return {
            "id": order.id,
            "reference": order.data["reference"],
            "origin": order.data["origin"],
            "closed": order.data["closed"],
            "connection_id": order.data["connection_id"],
            "unmapped_count": unmapped_count,
            "invoices": notes,
            "rows": order_rows(
                order.data,
                all_billed,
                all_counted,
                all_accepted,
                unmapped_count,
                products,
            ),
        }
