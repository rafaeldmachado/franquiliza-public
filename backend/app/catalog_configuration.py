"""Validated catalog behavior inherited from the brand and overridden by store."""

from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from .forecast_calendar import ForecastCalendar

Label = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]
CatalogKey = Annotated[
    str,
    Field(
        max_length=100,
        pattern=r"^(category|audience|(?:variant|classification|derived):[^:]+)$",
    ),
]
SourceKey = CatalogKey | Literal["$name"]


class Configuration(BaseModel):
    model_config = {"extra": "forbid"}


class ClassificationRequirement(Configuration):
    scheme: Label
    contains: Label


class StockPolicy(Configuration):
    balance: Literal["available", "on_hand"] = "available"
    minimum: float = Field(default=0, ge=0, le=1_000_000, allow_inf_nan=False)
    whole_units: bool = False
    allow_untracked: bool = True
    classification: ClassificationRequirement | None = None


PhotoRole = Literal["model", "complete", "part"]


class SkuFormat(Configuration):
    separator: Annotated[str, Field(pattern=r"^[.\-_/]$")]
    numeric_reference: bool = False


class MediaPolicy(Configuration):
    image_paths: list[Label] = Field(default_factory=list, max_length=20)
    excluded_image_paths: list[Annotated[str, Field(max_length=2048)]] = Field(
        default_factory=list, max_length=500
    )
    sku_formats: list[SkuFormat] = Field(default_factory=list, max_length=4)
    sku_selector: Annotated[str, Field(pattern=r"^\$[a-z][a-z0-9_]{0,40}$")] | None = (
        None
    )
    photo_tags: dict[PhotoRole, Annotated[list[Label], Field(max_length=40)]] = Field(
        default_factory=dict, max_length=3
    )

    @field_validator("image_paths")
    @classmethod
    def validate_origins(cls, paths):
        for path in paths:
            u = urlsplit(path)
            if (
                u.scheme != "https"
                or not u.hostname
                or "." not in u.hostname
                or u.netloc != u.hostname
                or u.query
                or u.fragment
                or not u.path.endswith("/")
                or "%" in u.path
                or any(part in {".", ".."} for part in u.path.split("/"))
            ):
                raise ValueError(
                    "Informe uma origem HTTPS e um prefixo de caminho terminado em /."
                )
        return paths

    @field_validator("excluded_image_paths")
    @classmethod
    def validate_excluded_images(cls, paths):
        for path in paths:
            url = urlsplit(path)
            if (
                url.scheme != "https"
                or not url.hostname
                or url.netloc != url.hostname
                or not url.path.startswith("/")
                or url.path.endswith("/")
                or url.query
                or url.fragment
            ):
                raise ValueError("Informe o endereço HTTPS exato da imagem, sem parâmetros.")
        return paths

    @field_validator("sku_selector")
    @classmethod
    def reserve_barcode(cls, key):
        if key == "$barcode":
            raise ValueError("O seletor de código de barras é reservado.")
        return key


class FacetRule(Configuration):
    label: Label
    fields: list[SourceKey] = Field(min_length=1, max_length=8)
    contains: list[Label] = Field(default_factory=list, max_length=20)
    equals: list[Label] = Field(default_factory=list, max_length=30)
    value_format: Literal["age_in_months"] | None = None


class ProjectionField(Configuration):
    fields: list[CatalogKey] = Field(min_length=1, max_length=8)
    fallback: str = Field(default="", max_length=120)


class PurchaseTrait(ProjectionField):
    label: Label
    detail_fields: list[CatalogKey] = Field(default_factory=list, max_length=8)


class CustomerPreference(Configuration):
    dimension: Label
    group_by: Label | None = None
    max_age_days: int = Field(default=183, ge=1, le=365)


class CategoryMatch(Configuration):
    label: Label
    contains: list[Label] = Field(min_length=1, max_length=10)
    excludes: list[Label] = Field(default_factory=list, max_length=10)


class GradeDimension(Configuration):
    fields: list[CatalogKey] = Field(min_length=1, max_length=8)
    rules: list[CategoryMatch] = Field(default_factory=list, max_length=50)
    fallback: Label | None = None


class SeasonalPolicy(Configuration):
    collection_fields: list[CatalogKey] = Field(default_factory=list, max_length=8)
    families: dict[Label, Label] = Field(default_factory=dict, max_length=80)
    grade_fields: list[GradeDimension] = Field(default_factory=list, max_length=6)
    classification_source: Label = "Classificações do catálogo"

    @field_validator("families")
    @classmethod
    def normalize_codes(cls, families):
        normalized = {key.upper(): value for key, value in families.items()}
        if len(normalized) != len(families):
            raise ValueError("Use um código único para cada família.")
        return normalized


class FilterGroup(Configuration):
    label: Label
    values: list[Label] = Field(min_length=1, max_length=80)


class CatalogPresentation(Configuration):
    primary_filter: CatalogKey | None = None
    secondary_filters: list[CatalogKey] = Field(
        default_factory=lambda: ["category"], max_length=5
    )
    quick_add: CatalogKey | None = None
    multi_select: list[CatalogKey] = Field(default_factory=list, max_length=5)
    multi_select_labels: dict[CatalogKey, Label] = Field(
        default_factory=dict, max_length=5
    )
    filter_groups: dict[CatalogKey, Annotated[list[FilterGroup], Field(max_length=12)]] = Field(
        default_factory=dict, max_length=6
    )
    filter_group_fields: dict[CatalogKey, CatalogKey] = Field(
        default_factory=dict, max_length=6, exclude_if=lambda fields: not fields
    )
    remembered_filter: CatalogKey | None = None
    retention_months: int = Field(default=6, ge=1, le=24)
    legacy_storage_namespace: (
        Annotated[str, Field(pattern=r"^franquiliza:[a-z]+:v[0-9]+$")] | None
    ) = None

    @model_validator(mode="after")
    def validate_choices(self):
        filters = [key for key in (self.primary_filter, *self.secondary_filters) if key]
        if len(set(filters)) != len(filters):
            raise ValueError("Selecione cada filtro apenas uma vez.")
        if self.quick_add and not self.quick_add.startswith("variant:"):
            raise ValueError("A adição rápida precisa de um atributo da variante.")
        if not set(self.multi_select) <= set(self.secondary_filters):
            raise ValueError("A seleção múltipla requer um filtro adicional.")
        if not set(self.filter_groups) <= set(filters):
            raise ValueError("Selecione um filtro da vitrine para configurar seus grupos.")
        if any(not self.filter_groups.get(target) or target == source
               for target, source in self.filter_group_fields.items()):
            raise ValueError("Escolha outro campo do catálogo para agrupar as opções.")
        for groups in self.filter_groups.values():
            labels = [group.label.casefold() for group in groups]
            values = [value.casefold() for group in groups for value in group.values]
            if len(labels) != len(set(labels)) or len(values) != len(set(values)):
                raise ValueError("Use nomes de grupo e valores únicos no mesmo filtro.")
        if self.remembered_filter and self.remembered_filter not in self.multi_select:
            raise ValueError("O filtro lembrado deve permitir seleção múltipla.")
        if self.legacy_storage_namespace and not self.remembered_filter:
            raise ValueError(
                "Escolha o filtro que receberá as preferências anteriores."
            )
        return self


class CatalogRules(Configuration):
    presentation: CatalogPresentation = Field(default_factory=CatalogPresentation)
    stock: StockPolicy = Field(default_factory=StockPolicy)
    media: MediaPolicy = Field(default_factory=MediaPolicy)
    variant_defaults: dict[Label, Label] = Field(default_factory=dict, max_length=20)
    derived_facets: dict[
        CatalogKey, Annotated[list[FacetRule], Field(max_length=50)]
    ] = Field(default_factory=dict, max_length=8)
    field_labels: dict[CatalogKey, Label] = Field(default_factory=dict, max_length=30)
    projection: dict[Label, ProjectionField] = Field(
        default_factory=dict, max_length=30
    )
    legacy_variant: Label | None = None
    seasonal: SeasonalPolicy = Field(default_factory=SeasonalPolicy)
    forecast_calendar: ForecastCalendar = Field(default_factory=ForecastCalendar)
    customer_traits: dict[Label, PurchaseTrait] = Field(
        default_factory=dict, max_length=12
    )
    recommendation_fields: dict[Label, ProjectionField] = Field(
        default_factory=dict, max_length=20
    )
    customer_preferences: list[CustomerPreference] = Field(
        default_factory=list, max_length=8
    )

    @model_validator(mode="after")
    def validate_fields(self):
        if any(
            key != "audience" and not key.startswith("derived:")
            for key in self.derived_facets
        ):
            raise ValueError("Use identificadores de filtros derivados.")
        return self


def brand_for(db, store):
    from .db import StorefrontBrand

    return (
        db.get(StorefrontBrand, store.storefront_brand_id)
        if store.storefront_brand_id
        else None
    )


def field_values(key, attributes, classifications):
    prefix, _, name = key.partition(":")
    name = name.upper()
    if prefix == "variant":
        return [
            value
            for field, value in attributes.items()
            if field.upper() == name and value is not None
        ]
    if prefix == "classification":
        return [
            item.get("name") or item.get("code")
            for item in classifications
            if str(item.get("scheme", "")).upper() == name
            and (item.get("name") or item.get("code"))
        ]
    return []


def project_fields(attributes, classifications, mapping):
    return {
        name: next(
            (
                value
                for key in rule.fields
                for value in field_values(key, attributes, classifications)
                if value is not None and value != ""
            ),
            rule.fallback,
        )
        for name, rule in mapping.items()
    }


def project(product, mapping):
    return project_fields(product.variant_attributes, product.classifications, mapping)


def catalog_rules(db, store):
    brand = brand_for(db, store)
    defaults = (brand.catalog_behavior or {}) if brand else {}
    overrides = store.settings.get("catalog_behavior", {})
    return CatalogRules.model_validate({**defaults, **overrides})
