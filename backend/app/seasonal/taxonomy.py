"""Resolve planning dimensions and collection identities from catalog configuration."""

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from ..catalog_configuration import field_values

UNKNOWN = "Não informado"
# Commercial unit aliases are shared ERP vocabulary, independent of the product.
UNIT_ALIAS = {"PEÇA": "PC", "CONJUNTO": "CJ", "CAIXA": "CX"}


def normalize(value):
    return str(value or "").strip().upper()


def grade_label(value, dimension):
    normalized = normalize(value)
    return next(
        (
            rule.label
            for rule in dimension.rules
            if any(normalize(term) in normalized for term in rule.contains)
            and not any(normalize(term) in normalized for term in rule.excludes)
        ),
        dimension.fallback if dimension.rules else normalized,
    )


def collection(value, policy, aliases=None):
    raw = normalize(value)
    code = (aliases or {}).get(raw, raw)
    if not policy.families or not code:
        return code or None, None
    if code in policy.families:
        return code, None
    for split in (2, 4):
        prefix, suffix = code[:-split], code[-split:]
        if prefix in policy.families and re.fullmatch(r"[0-9]{2}|[0-9]{4}", suffix):
            year = int(suffix)
            return prefix, year + 2000 if split == 2 else year
    return None, None


def unit(value):
    label = normalize(value)
    return UNIT_ALIAS.get(label, label) or UNKNOWN


def nonnegative(value):
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() and number >= 0 else None


@dataclass(frozen=True, order=True)
class Grade:
    attributes: tuple[str, ...]
    unit: str
    classified: bool = field(default=True, compare=False)

    @property
    def complete(self):
        return self.classified and UNKNOWN not in self.key

    @property
    def key(self):
        return (*self.attributes, self.unit)


@dataclass(frozen=True)
class Product:
    id: str
    sku: str
    name: str
    model: str
    raw_collection: str
    grade: Grade
    price: Decimal | None = None
    cost: Decimal | None = None
    candidate: bool = False


def product(row, policy):
    def dimension(keys):
        values = {
            normalize(value)
            for key in keys
            for value in field_values(key, row.variant_attributes, row.classifications)
            if normalize(value)
        }
        return next(iter(values)) if len(values) == 1 else ""

    dimensions = [
        grade_label(dimension(spec.fields), spec) or UNKNOWN
        for spec in policy.grade_fields
    ]
    return Product(
        id=row.external_id,
        sku=row.sku or "",
        name=row.name,
        model=normalize(row.reference) or normalize(row.sku),
        raw_collection=dimension(policy.collection_fields),
        grade=Grade(
            tuple(dimensions),
            unit(row.unit),
            all(
                value != spec.fallback
                for value, spec in zip(dimensions, policy.grade_fields, strict=True)
            ),
        ),
        price=nonnegative(row.attributes.get("default_price")),
        cost=nonnegative(row.attributes.get("reference_cost")),
        candidate=row.active is not False
        and row.saleable is not False
        and row.is_parent is not True
        and bool(row.sku),
    )
