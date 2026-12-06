"""Receiving through the real BFF and canonical Varejonline ingestion."""

import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree as XML

from openpyxl import Workbook
import pytest
from sqlalchemy import select

from app.auth import identity
from app.db import Connection, Event, Membership, Session, Store, Tenant
from app.integrations.storage import persist_page
from app.integrations.varejonline import resource_for
from app.main import app
from app.reconciliation.inputs import NFE
from test_operations import client, data, HEAD  # noqa: F401


FIXTURES = Path(__file__).parent / "fixtures" / "reconciliation"
ERP = json.loads((FIXTURES / "varejonline.json").read_text())
BASE = "/api/v1/stores/a/receiving"
SOURCE = BASE + "/sources/receiving-a"
XML_BYTES = (FIXTURES / "nota.xml").read_bytes()
SHEET = b"Descricao;SKU;Qtd;UOM\nCamiseta;SKU-EXEMPLO;6;UN\n"
MAPPED = "code=1&quantity=2&unit_column=3"


def ingest(resource, payload=None, connection_id="receiving-a"):
    with Session.begin() as db:
        return persist_page(
            db,
            db.get(Connection, connection_id),
            resource_for(resource),
            ERP[resource] if payload is None else payload,
        )


@pytest.fixture(autouse=True)
def receiving_fixture(request):
    request.getfixturevalue("data")
    with Session.begin() as db:
        db.add(
            Store(id="same-tenant", tenant_id="a", name="Second store", slug="second")
        )
        db.add(
            Membership(
                subject="operations",
                name="Ops",
                tenant_id="a",
                store_id="a",
                role="operations",
            )
        )
        db.add(
            Connection(
                id="receiving-a",
                tenant_id="a",
                store_id="a",
                branch_id="1",
                status="connected",
            )
        )
        db.add(
            Connection(
                id="receiving-b",
                tenant_id="b",
                store_id="b",
                branch_id="1",
                status="connected",
            )
        )
    for resource in ("branches", "products", "purchase_orders"):
        ingest(resource)
    ingest("purchase_orders", connection_id="receiving-b")


def request(method, path, expect=200, **kwargs):
    response = client.request(method, path, headers=HEAD, **kwargs)
    assert response.status_code == expect, response.text
    return response.json()


def erp_order():
    orders = request("GET", SOURCE + "/orders")
    assert [order["number"] for order in orders] == ["QA-141"]
    return request("POST", SOURCE + "/orders/" + orders[0]["id"])["id"]


def sheet_order(reference="PLANILHA", content=SHEET):
    return request(
        "POST", SOURCE + f"/sheet?reference={reference}&{MAPPED}", content=content
    )["id"]


def detail(order):
    return request("GET", BASE + "/orders/" + order)


def order_path(order):
    return BASE + "/orders/" + order


def upload(order, content=XML_BYTES, expect=200):
    return request(
        "POST", order_path(order) + "/invoices", content=content, expect=expect
    )


def invoice_path(order, invoice_id):
    return order_path(order) + "/invoices/" + invoice_id


def count(path, label, amount, product="43", **kwargs):
    return request(
        "POST",
        path + "/parcels",
        json={
            "label": label,
            "items": [{"product_id": product, "unit": "UN", "quantity": amount}],
            **kwargs,
        },
    )["id"]


def decide(path, parcel, status, *, version=1, expect=200):
    return request(
        "PUT",
        path + "/parcels/" + parcel,
        expect=expect,
        json={
            "status": status,
            "reason": "Embalagem avariada" if status != "accepted" else "",
            "version": version,
        },
    )


def close(path, value=True, expect=200):
    request("PUT", path + "/state", expect=expect, json={"closed": value})


def edited_nfe(
    *,
    qty,
    invoice_number=10,
    commercial_unit="UN",
    barcode="7891234567895",
    installments=True,
):
    root = XML.fromstring(XML_BYTES)
    info = root.find(NFE + "NFe/" + NFE + "infNFe")
    base = "3526111234567800019555001" + f"{invoice_number:09d}" + "100000010"
    total = sum(int(digit) * (2 + index % 8) for index, digit in enumerate(base[::-1]))
    key = base + str((11 - total % 11) % 11 % 10)
    info.set("Id", "NFe" + key)
    info.find(NFE + "ide/" + NFE + "nNF").text = str(invoice_number)
    product = info.find(NFE + "det/" + NFE + "prod")
    product.find(NFE + "qCom").text = qty
    product.find(NFE + "uCom").text = commercial_unit
    product.find(NFE + "cEAN").text = barcode
    root.find(NFE + "protNFe/" + NFE + "infProt/" + NFE + "chNFe").text = key
    if not installments:
        info.remove(info.find(NFE + "cobr"))
    return XML.tostring(root)


def test_clean_match_with_same_invoice_for_two_parcels():
    order = erp_order()
    assert erp_order() == order
    invoice = upload(order)
    assert invoice["duplicate"] is False
    parsed_again = XML.tostring(XML.fromstring(XML_BYTES))
    assert upload(order, parsed_again) == {"id": invoice["id"], "duplicate": True}
    path = invoice_path(order, invoice["id"])
    parcel_one = count(path, "Vol 1", "1")
    assert count(path, "VOL 1", "1") == parcel_one
    parcel_two = count(path, "Vol 2", "3")
    before = detail(order)["invoices"][0]
    assert before["rows"][0]["count_status"] == "match"
    assert before["rows"][0]["accepted"] == "0"
    assert before["posting"]["status"] == "unverified"
    assert before["payment"]["status"] == "unverified"
    close(path, expect=409)
    decide(path, parcel_one, "accepted")
    decide(path, parcel_two, "accepted")
    close(path)
    close(order_path(order))
    ingest("goods_invoices")
    ingest("inbound_movements")

    result = detail(order)
    assert (
        result["rows"][0]["billing_status"]
        == result["rows"][0]["fulfillment_status"]
        == "match"
    )
    assert result["rows"][0]["accepted"] == result["rows"][0]["billed"] == "4"
    posting = result["invoices"][0]["posting"]
    assert posting["status"] == "match"
    assert posting["receipt"]["external_id"] == "124578"
    assert [(row["product_id"], row["posted"]) for row in posting["rows"]] == [
        ("43", "4")
    ]

    with Session() as db:
        events = db.scalars(select(Event.kind).where(Event.store_id == "a")).all()
    assert events.count("receiving_invoice.created") == 1
    assert events.count("receiving_parcel.created") == 2
    assert events.count("receiving_parcel.accepted") == 2


def test_rejected_parcel_excess_charge_partial_completion_and_bad_due_date():
    order = sheet_order()
    invoice_one = upload(order)
    path = invoice_path(order, invoice_one["id"])
    good, damaged = count(path, "Boa", "3"), count(path, "Avariada", "1")
    decide(path, good, "accepted")
    decide(path, damaged, "flagged")
    close(path, expect=409)
    decide(path, damaged, "rejected", expect=409)
    decide(path, damaged, "rejected", version=2)
    close(path)
    ingest("goods_invoices")
    ingest("inbound_movements")
    invoice = detail(order)["invoices"][0]
    assert {
        key: invoice["rows"][0][key]
        for key in ("billed", "counted", "accepted", "acceptance_status")
    } == {
        "billed": "4",
        "counted": "4",
        "accepted": "3",
        "acceptance_status": "short",
    }
    assert invoice["posting"]["status"] == "mismatch"
    assert detail(order)["rows"][0]["fulfillment_status"] == "pending"
    assert detail(order)["rows"][0]["pending"] == "3"

    request(
        "PUT",
        path + "/terms",
        json={
            "total": "100,00",
            "installments": [
                {"days": 30, "amount": "50"},
                {"due": "2027-01-18", "amount": "50"},
            ],
        },
    )
    assert detail(order)["invoices"][0]["payment"] == {
        "status": "mismatch",
        "issues": ["Vencimento diferente na parcela 2."],
    }
    request(
        "PUT",
        path + "/terms",
        json={
            "total": "100,00",
            "installments": [
                {"days": 30, "amount": "50"},
                {"due": "2027-01-17", "amount": "50"},
            ],
        },
    )
    assert detail(order)["invoices"][0]["payment"]["status"] == "match"

    invoice_two = upload(
        order, edited_nfe(qty="3", invoice_number=11, installments=False)
    )
    second = invoice_path(order, invoice_two["id"])
    request("PUT", second + "/terms", json={"total": "45"})
    second_note = next(
        invoice
        for invoice in detail(order)["invoices"]
        if invoice["id"] == invoice_two["id"]
    )
    assert second_note["payment"]["status"] == "unverified"
    assert second_note["posting"]["status"] == "unverified"
    decide(second, count(second, "Volume 3", "3"), "accepted")
    close(second)
    close(order_path(order))
    row = detail(order)["rows"][0]
    assert row["billed"] == "7" and row["accepted"] == "6"
    assert row["billing_status"] == "excess" and row["fulfillment_status"] == "match"
    assert upload(erp_order(), expect=409)["detail"].startswith("Esta chave")
    assert upload(order, edited_nfe(qty="8"), expect=409)["detail"].startswith(
        "A chave"
    )


def test_pack_conversion_ambiguous_catalog_and_independent_counting():
    products = deepcopy(ERP["products"])
    products[1]["codigosBarraAdicionais"] = ["7891234567895"]
    ingest("products", products)
    order = erp_order()
    note = upload(order, edited_nfe(qty="1", commercial_unit="CX"))
    path = invoice_path(order, note["id"])
    invoice = detail(order)["invoices"][0]
    assert invoice["items"][0]["mapping_issue"] == "ambiguous"
    assert detail(order)["rows"][0]["billing_status"] == "unverified"
    request("PUT", path + "/items/1", expect=422, json={"product_id": "43"})
    request("PUT", path + "/items/1", json={"product_id": "43", "factor": "4"})
    request(
        "POST",
        path + "/parcels",
        expect=422,
        json={
            "label": "A1",
            "items": [{"product_id": "43", "unit": "CX", "quantity": "1"}],
        },
    )
    unknown = request(
        "POST",
        path + "/parcels",
        json={
            "label": "A1",
            "items": [{"code": "COD-OBS", "unit": "UN", "quantity": "5"}],
        },
    )["id"]
    decide(path, unknown, "accepted", expect=422)
    assert count(path, "A1", "5", replaces=unknown, version=1) == unknown
    decide(path, unknown, "accepted", version=2)
    close(path)
    close(order_path(order))
    result = detail(order)
    assert result["invoices"][0]["rows"][0]["count_status"] == "excess"
    assert result["rows"][0]["fulfillment_status"] == "excess"
    assert result["rows"][0]["billing_status"] == "match"


def test_unattributable_receipt_never_uses_balances_or_other_branches():
    order = erp_order()
    path = invoice_path(order, upload(order)["id"])
    decide(path, count(path, "1", "3"), "accepted")
    close(path)
    close(order_path(order))
    ingest(
        "inventory_current",
        [{"entidade": {"id": 1}, "produto": {"id": 43}, "saldoAtual": 3}],
    )
    ingest("goods_invoices", connection_id="receiving-b")
    ingest("inbound_movements", connection_id="receiving-b")
    assert detail(order)["invoices"][0]["posting"]["status"] == "unverified"
    assert detail(order)["rows"][0]["fulfillment_status"] == "short"
    ingest("goods_invoices")
    receipt = deepcopy(ERP["inbound_movements"][0])
    receipt["notasFiscais"].append({"idNotaFiscal": 9, "tipoNotaFiscal": "MERCADORIA"})
    ingest("inbound_movements", [receipt])
    assert detail(order)["invoices"][0]["posting"]["status"] == "unverified"
    receipt["notasFiscais"].pop()
    receipt["itensDisponiveis"][0]["unidade"] = "CX"
    ingest("inbound_movements", [receipt])
    assert detail(order)["invoices"][0]["posting"]["status"] == "unverified"


def test_sheet_mapping_security_and_inflight_retry():
    empty = request("POST", SOURCE + "/sheet/preview", content=SHEET)
    assert empty["headers"] == ["Descricao", "SKU", "Qtd", "UOM"]
    assert empty["issues"]
    conflict = request(
        "POST", SOURCE + "/sheet/preview?code=1&quantity=1&unit_column=3", content=SHEET
    )
    assert "três colunas diferentes" in conflict["issues"][0]["message"]
    conflicting_rows = SHEET + b"Camiseta;SKU-EXEMPLO;2;CX\nExtra;INEXISTENTE;4;UN"
    invalid = request(
        "POST", SOURCE + f"/sheet/preview?{MAPPED}", content=conflicting_rows
    )
    assert [row["row"] for row in invalid["issues"]] == [3, 4]
    request(
        "POST",
        SOURCE + f"/sheet?reference=INVALIDO&{MAPPED}",
        content=conflicting_rows,
        expect=422,
    )
    workbook = Workbook()
    workbook.active.title = "Instruções"
    workbook.active.append(["Veja a próxima aba"])
    tab = workbook.create_sheet("Pedido")
    tab.append(["Código", "Unidade", "Qtd"])
    tab.append(["0043", "UN", 6])
    content = BytesIO()
    workbook.save(content)
    preview = request(
        "POST",
        SOURCE + "/sheet/preview?sheet=1&code=0&unit_column=1&quantity=2",
        content=content.getvalue(),
    )
    assert preview["sheets"] == ["Instruções", "Pedido"] and not preview["issues"]
    assert preview["items"][0]["product_id"] == "43"

    with ThreadPoolExecutor(max_workers=2) as executor:
        same = list(executor.map(lambda _: sheet_order(), range(2)))
    assert same[0] == same[1]
    with ThreadPoolExecutor(max_workers=2) as executor:
        invoices = list(executor.map(lambda _: upload(same[0]), range(2)))
    assert sorted(invoice["duplicate"] for invoice in invoices) == [False, True]
    invoice = invoices[0]["id"]
    request("GET", BASE.replace("/a/", "/b/") + "/orders/" + same[0], expect=403)
    request(
        "GET", BASE.replace("/a/", "/same-tenant/") + "/orders/" + same[0], expect=403
    )
    request("GET", BASE + "/sources/receiving-b/orders", expect=404)
    with Session.begin() as db:
        db.add(
            Membership(
                subject="operations",
                name="Ops",
                tenant_id="a",
                store_id="same-tenant",
                role="operations",
            )
        )
    app.dependency_overrides[identity] = lambda: {"sub": "operations"}
    try:
        assert request(
            "GET",
            BASE.replace("/a/", "/same-tenant/") + "/orders/" + same[0],
            expect=404,
        )
        assert "payment" not in detail(same[0])["invoices"][0]
        request(
            "PUT",
            invoice_path(same[0], invoice) + "/terms",
            expect=403,
            json={"total": "20"},
        )
        with Session.begin() as db:
            db.get(Tenant, "a").modules = []
        request("GET", BASE + "/orders", expect=403)
    finally:
        del app.dependency_overrides[identity]
