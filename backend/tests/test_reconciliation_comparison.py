from pathlib import Path

import pytest

from app.reconciliation.comparison import (
    invoice_comparison,
    order_rows,
    payment_comparison,
)
from app.reconciliation.inputs import parse_nfe


FIXTURE = Path(__file__).parent / "fixtures/reconciliation/nota.xml"


def test_initial_slice_compares_order_invoice_and_parcels():
    invoice = parse_nfe(FIXTURE.read_bytes())
    assert invoice["number"] == "10"
    assert invoice["installments"][0]["due"] == "2026-12-18"
    product = {"product_id": "43", "unit": "UN", "name": "Camiseta"}
    invoice["items"][0]["mapping"] = {**product, "factor": "1"}
    parcels = [
        {"status": "accepted", "items": [{**product, "quantity": "2"}]},
        {"status": "rejected", "items": [{**product, "quantity": "1"}]},
    ]
    bill, count, accept, unmapped = invoice_comparison(invoice, parcels)
    order = {"items": [{**product, "quantity": "3"}], "closed": True}
    rows = order_rows(order, bill, count, accept, unmapped, {("43", "UN"): product})
    assert rows == [
        {
            **product,
            "ordered": "3",
            "billed": "4",
            "counted": "3",
            "accepted": "2",
            "pending": "1",
            "billing_status": "excess",
            "fulfillment_status": "short",
        }
    ]
    invoice["terms"] = {
        "total": "100",
        "installments": [
            {"due": None, "days": 30, "amount": "50"},
            {"due": None, "days": 60, "amount": "50"},
        ],
    }
    assert payment_comparison(invoice)["status"] == "match"


def test_nfe_key_accepts_alphanumeric_cnpj_and_requires_consistent_protocol():
    xml = FIXTURE.read_bytes()
    numeric = b"35261112345678000195550010000000101000000103"
    alpha = b"352611AB345678000195550010000000101000000103"
    invoice = parse_nfe(
        xml.replace(numeric, alpha).replace(b"12345678000195", b"AB345678000195")
    )
    assert invoice["key"] == alpha.decode()
    assert invoice["issuer"] == "AB345678000195"
    with pytest.raises(ValueError, match="inconsistente"):
        parse_nfe(xml.replace(numeric, alpha, 1))
    with pytest.raises(ValueError, match="autorizada"):
        parse_nfe(xml.replace(b"</infProt>", b"<cStat>301</cStat></infProt>"))
    with pytest.raises(ValueError, match="ler o XML"):
        parse_nfe(xml.replace(b"<nfeProc", b"<!DOCTYPE nfeProc>\n<nfeProc"))


def test_amount_only_terms_can_verify_an_identifiable_schedule_without_dates():
    invoice = parse_nfe(FIXTURE.read_bytes())
    for installment in invoice["installments"]:
        installment["due"] = None
    invoice["terms"] = {
        "total": "100",
        "installments": [
            {"due": None, "days": None, "amount": "50"},
            {"due": None, "days": None, "amount": "50"},
        ],
    }
    assert payment_comparison(invoice)["status"] == "match"
    invoice["terms"]["installments"][0]["days"] = 30
    assert payment_comparison(invoice)["status"] == "unverified"
