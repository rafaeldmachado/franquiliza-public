"""Store-level public facets and SKU-safe quick-add presentation."""

import hashlib
import json
import re
from unicodedata import combining, normalize

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from .storefront_index_models import StorefrontCatalogField

from .catalog_configuration import CatalogPresentation, catalog_rules

CATEGORY = "category"
AUDIENCE = "audience"


def presentation_for(db, store):
    current = store.settings.get("catalog_presentation")
    if current is not None:
        return CatalogPresentation.model_validate(current)
    return catalog_rules(db, store).presentation


def label_for(key, labels=None):
    if labels and key in labels:
        return labels[key]
    return {CATEGORY: "Categoria", AUDIENCE: "Público"}.get(key) or key.split(":", 1)[
        1
    ].capitalize()


def configured_keys(presentation, *, grouping_sources=True):
    return dict.fromkeys(
        key
        for key in (
            presentation.primary_filter,
            *presentation.secondary_filters,
            presentation.quick_add,
            *(presentation.filter_group_fields.values() if grouping_sources else ()),
        )
        if key
    )


def remember_catalog_fields(db, connection, projections):
    keys = set()
    for _, _, product in projections:
        if product["active"] is not True:
            continue
        for prefix, names in (
            ("variant", product["variant_attributes"]),
            (
                "classification",
                (value.get("scheme") for value in product["classifications"]),
            ),
        ):
            for name in names:
                if isinstance(name, str) and ":" not in name:
                    name = name.strip().upper()
                    if 1 <= len(name) <= 85:
                        keys.add(f"{prefix}:{name}")
    if keys:
        db.execute(
            insert(StorefrontCatalogField).on_conflict_do_nothing(),
            [
                {
                    "key": key,
                    "tenant_id": connection.tenant_id,
                    "store_id": connection.store_id,
                }
                for key in sorted(keys)
            ],
        )


def field_choices(db, store):
    behavior = catalog_rules(db, store)
    labels = behavior.field_labels
    keys = set(configured_keys(presentation_for(db, store))) | {CATEGORY, *behavior.derived_facets}
    keys.update(
        db.scalars(
            select(StorefrontCatalogField.key).where(
                StorefrontCatalogField.tenant_id == store.tenant_id,
                StorefrontCatalogField.store_id == store.id,
            )
        )
    )
    return [
        {"key": key, "label": label_for(key, labels)}
        for key in sorted(keys, key=lambda k: (label_for(k, labels), k))
    ]


def fold(value):
    return "".join(
        letter
        for letter in normalize("NFKD", value.casefold())
        if not combining(letter)
    )


def public_values(value):
    if isinstance(value, bool):
        return ["Sim" if value else "Não"]
    if isinstance(value, (str, int, float)):
        return [text] if (text := str(value).strip()[:120]) else []
    return []


MONTH_AGE = re.compile(r"\d+(?:m)?[a/–-]\d+m|\d+m(?:es(?:es)?)?")


def matches_facet(rule, values):
    candidates = [fold(value) for key in rule.fields for value in values.get(key, ())]
    contains = [fold(term) for term in rule.contains]
    equals = {fold(term) for term in rule.equals}
    return any(
        value in equals
        or any(term in value for term in contains)
        or (rule.value_format == "age_in_months" and MONTH_AGE.fullmatch(re.sub(r"\s+", "", value)))
        for value in candidates
    )


def catalog_facets(
    presentation, name, category, attributes, classifications, *, normalized_source=None, derived=None
):
    keys = configured_keys(presentation)
    values = {CATEGORY: public_values(category)}
    for item in classifications:
        if scheme := item.get("scheme"):
            key = "classification:" + scheme.strip().upper()
            values.setdefault(key, []).extend(
                public_values(item.get("name") or item.get("code"))
            )
    for name_key, value in attributes.items():
        values["variant:" + name_key.strip().upper()] = public_values(value)
    values["$name"] = public_values(name)
    for key, rules in (derived or {}).items():
        if key in keys:
            values[key] = [rule.label for rule in rules if matches_facet(rule, values)]
    if normalized_source:
        source = fold(normalized_source)
        for key in keys:
            kind, _, scheme = key.partition(":")
            if kind == "classification" and fold(scheme) == source:
                values[key] = values[CATEGORY]
    return {key: list(dict.fromkeys(values[key])) for key in keys if values.get(key)}


def variant_summary(product, presentation, label_for_value):
    return " · ".join(
        f"{key.strip().capitalize()} {label_for_value(f'variant:{key.strip().upper()}', values[0])}"
        for key, raw in list(product.variant_attributes.items())[:8]
        if f"variant:{key.strip().upper()}" != presentation.quick_add
        and (values := public_values(raw))
    )


def quick_group(product, presentation, facets):
    if not presentation.quick_add or not facets.get(presentation.quick_add):
        return None
    family = (
        ["parent", product.parent_external_id]
        if product.parent_external_id
        else ["reference", product.reference]
    )
    if not family[1]:
        return None
    dimension = presentation.quick_add.split(":", 1)[1]
    attributes = {
        key.strip().upper(): value
        for key, value in product.variant_attributes.items()
        if key.strip().upper() != dimension
    }
    payload = json.dumps(
        [product.connection_id, family, attributes], sort_keys=True, default=str
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:32]
