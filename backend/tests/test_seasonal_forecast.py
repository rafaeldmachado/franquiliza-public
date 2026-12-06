from datetime import date
from decimal import Decimal

import pytest

from app.catalog_configuration import SeasonalPolicy
from catalog_fixture import SEASONAL

POLICY = SeasonalPolicy.model_validate(SEASONAL)

from app.seasonal.forecast import forecast
from app.seasonal.inputs import Assumptions, Context
from app.seasonal.selection import allocate
from app.seasonal.source import Evidence, Sale
from app.seasonal.taxonomy import Grade, Product, collection, grade_label


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("800 - vestido", "VESTIDO"),
        ("short-saia feminino", "SHORT-SAIA"),
        ("camisa e camiseta", "CAMISETA"),
        ("macacão", "MACACAO"),
        ("calça e tênis", "CALCADOS"),
        ("calcinha", "UNDERWEAR"),
        ("acessório", "OUTROS"),
        (None, "OUTROS"),
    ],
)
def test_tabelao_ordered_case(raw, expected):
    assert grade_label(raw, POLICY.grade_fields[0]) == expected


def test_collection_identity_keeps_ambiguous_vintage_visible():
    assert collection("MI26", POLICY) == ("MI", 2026)
    assert collection("MAV", POLICY) == ("MAV", None)
    assert collection("MESI", POLICY) == ("MESI", None)
    assert collection("MV", POLICY) == ("MV", None)
    assert collection("MO", POLICY) == ("MO", None)
    assert collection("KI26", POLICY) == (None, None)
    assert collection("KI26", POLICY, {"KI26": "MI2026"}) == ("MI", 2026)


def test_coverage_anonymous_and_temporary_holdout():
    grade = Grade(("VESTIDO", "6", "FEMININO"), "PC")
    product = Product("1", "ESSENCIAL", "Vestido", "A", "MESI", grade)

    def sales(year, quantity):
        return [
            Sale(
                f"{year}:{i}",
                date(year, 2, 2),
                customer,
                "1",
                grade,
                Decimal(quantity),
                Decimal("25"),
                Decimal("20"),
            )
            for i, customer in enumerate(
                ["returning", "first", None, "first", "returning"]
            )
        ]

    events = sales(2024, 2) + sales(2025, 3) + sales(2026, 4)
    evidence = Evidence(
        {"1": product},
        events,
        {"returning": date(2024, 1, 20), "first": date(2024, 2, 2)},
        [],
        date(2024, 1, 15),
        date(2026, 3, 1),
        None,
    )
    context = Context(
        connection="shop",
        as_of="2026-03-01",
        season="MESI",
        comparable_collection="MESI",
        season_from="2027-02-01",
        season_to="2027-02-01",
        comparable_from="2026-02-01",
    )
    context.bind_taxonomy(POLICY)
    grades, _, summary = forecast(evidence, context, Assumptions())
    line = grades[grade]
    assert line["rmse"] == 5 and line["safety_units"] == 5
    assert line["fit"] == [
        {"from": date(2026, 2, 1), "actual": 20, "predicted": 15},
        {"from": date(2025, 2, 1), "actual": 15, "predicted": 10},
    ]
    assert summary["cohorts"]["returning"]["customers"] == 2
    assert summary["cohorts"]["anonymous"]["orders"] == 1
    context = context.model_copy(update={"comparable_from": date(2024, 2, 1)})
    _, _, early = forecast(evidence, context, Assumptions(new_growth=500))
    assert early["cohorts"]["new"]["orders"] == 0
    assert early["cohorts"]["indeterminate"]["orders"] == 2
    assert early["pieces"] == 10


def test_allocation_represents_models_and_never_pools_grades_or_costs():
    grade = ("CALCA", "4", "FEMININO", "PC")
    other = ("CALCA", "8", "FEMININO", "PC")

    def row(sku, model, cost, score, key=grade):
        return {
            "sku": sku,
            "model": model,
            "grade": key,
            "cost": cost,
            "maximum": 10,
            "sellability_score": score,
            "margin_score": None,
            "price_score": None,
        }

    rows = [
        row("A", "A", 10, 1),
        row("A2", "A", 10, 0.9),
        row("B", "B", 10, 0.8),
        row("C", "C", None, 1),
        row("D", "D", 10, 1, other),
    ]
    totals = allocate(rows, {grade: {"gap": 3}, other: {"gap": 1}}, (40, 0, 0, 60), 40)
    assert totals == {"A": 2, "B": 1, "D": 1}


def test_store_configures_a_grade_without_apparel_fields():
    from types import SimpleNamespace

    from app.seasonal.taxonomy import product

    policy = SeasonalPolicy(
        collection_fields=["classification:EVENTO"],
        grade_fields=[{"fields": ["variant:PAPEL"]}],
    )
    item = product(SimpleNamespace(
        external_id="1",
        sku="CARTAO",
        name="Cartão",
        reference="CARTAO",
        classifications=[{"scheme": "Evento", "name": "Fim de ano"}],
        variant_attributes={"Papel": "Texturizado"},
        unit="UN",
        attributes={},
        active=True,
        saleable=True,
        is_parent=False,
    ), policy)
    assert collection(item.raw_collection, policy) == ("FIM DE ANO", None)
    assert item.grade.key == ("TEXTURIZADO", "UN")
    assert item.grade.complete
