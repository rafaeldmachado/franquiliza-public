"""Brand-owned public catalog vocabulary over canonical ERP classifications."""

import re
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .catalog_configuration import CatalogKey
from .db import StorefrontBrand
from .storefront_presentation import fold

Label = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]


class CategoryRule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: Label
    contains: list[Label] = Field(default_factory=list, max_length=10)
    equals: list[Label] = Field(default_factory=list, max_length=30)

    @model_validator(mode="after")
    def require_match(self):
        if not self.contains and not self.equals:
            raise ValueError("Informe um valor exato ou um termo de correspondência.")
        return self


class FacetNormalization(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rules: list[CategoryRule] = Field(default_factory=list, max_length=50)
    fallback: Label | None = None
    format: Literal["lowercase", "uppercase", "age_in_months"] | None = None


class TextReplacement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Label
    label: Label


class CatalogNormalization(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category_source: Label = "CATEGORIA"
    field_rules: dict[CatalogKey, FacetNormalization] = Field(
        default_factory=dict, max_length=30
    )
    replacements: list[TextReplacement] = Field(default_factory=list, max_length=50)

    @model_validator(mode="before")
    @classmethod
    def adopt_legacy_categories(cls, values):
        if not isinstance(values, dict):
            return values
        data = dict(values)
        rules = data.pop("category_rules", [])
        fallback = data.pop("category_fallback", None)
        if rules or fallback:
            fields = dict(data.get("field_rules") or {})
            source = classification_key(data.get("category_source", "CATEGORIA"))
            fields.setdefault(
                "category" if source in fields else source,
                {
                    "rules": rules,
                    "fallback": fallback,
                },
            )
            data["field_rules"] = fields
        return data

    @property
    def source_key(self) -> str:
        return classification_key(self.category_source)

    @property
    def normalized_source(self) -> str | None:
        if self.source_key in self.field_rules and "category" not in self.field_rules:
            return self.category_source
        return None


def classification_key(source):
    return f"classification:{str(source).strip().upper()}"


@lru_cache(maxsize=256)
def replacement_pattern(source):
    return re.compile(r"(?<!\w)" + re.escape(source) + r"(?!\w)", re.IGNORECASE)


def public_text(config, value):
    if isinstance(value, str):
        for rule in config.replacements:
            value = replacement_pattern(rule.source).sub(
                lambda _, label=rule.label: label, value
            )
    return value


def normalization_for(brand):
    return (
        CatalogNormalization.model_validate(brand.catalog_normalization or {})
        if brand
        else CatalogNormalization()
    )


def store_normalization(db, store):
    brand = (
        db.get(StorefrontBrand, store.storefront_brand_id)
        if store.storefront_brand_id
        else None
    )
    return normalization_for(brand)


def category_label(config, classifications, legacy):
    source = fold(config.category_source)
    category = next(
        (
            item["name"]
            for item in classifications
            if fold(str(item.get("scheme", "")).strip()) == source and item.get("name")
        ),
        legacy if source == "categoria" else "",
    )
    rules = config.field_rules
    return normalized_label(
        category or "", rules.get("category") or rules.get(config.source_key)
    )


_MONTH_RANGE = re.compile(r"(\d+)\s*m?\s*(?:a|/|[-–])\s*(\d+)\s*m(?:es(?:es)?)?")
_MONTH_VALUE = re.compile(r"(\d+)\s*m(?:es(?:es)?)?")


def normalized_label(value, config):
    if config is None:
        return value
    folded = fold(value)
    for rule in config.rules:
        if folded in (fold(term) for term in rule.equals) or any(
            fold(pattern) in folded for pattern in rule.contains
        ):
            return rule.label
    if config.fallback is not None:
        return config.fallback
    if config.format == "lowercase":
        return value.lower()
    if config.format == "uppercase":
        return value.upper()
    if config.format == "age_in_months":
        if match := _MONTH_RANGE.fullmatch(folded):
            return f"{int(match[1])} a {int(match[2])} meses"
        if match := _MONTH_VALUE.fullmatch(folded):
            month = int(match[1])
            return f"{month} {'mês' if month == 1 else 'meses'}"
    return value


def public_facets(config, facets):
    def label_for(key, value):
        if key != "category" and not (
            config.normalized_source and fold(key) == fold(config.source_key)
        ):
            value = normalized_label(value, config.field_rules.get(key))
        return public_text(config, value)

    return {
        key: list(dict.fromkeys(label_for(key, value) for value in values))
        for key, values in facets.items()
    }
