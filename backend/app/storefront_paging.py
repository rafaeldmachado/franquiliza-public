"""Page storefront cards without breaking groups of sellable variants."""

import hashlib
import json
import re
from collections import defaultdict
from functools import lru_cache
from math import floor
from typing import Literal, NamedTuple

from .storefront_order import group_order_values
from .storefront_presentation import CATEGORY, configured_keys, fold

StorefrontSort = Literal[
    "default", "name", "newest", "best-sellers", "discount", "price-asc", "price-desc"
]
PRICE_SORTS = {"discount", "price-asc", "price-desc"}
CATEGORY_PREFIX = re.compile(r"^\s*\d+\s*[-–—.:]\s*")
DIGITS = re.compile(r"([0-9]+)")


def facet_label(key, raw):
    return (CATEGORY_PREFIX.sub("", raw) if key == CATEGORY else raw).strip()


def facet_value(label):
    return "value:" + fold(label)


def facet_choices(facets, key):
    labels = [facet_label(key, raw) for raw in facets.get(key, [])]
    return {facet_value(label): label for label in labels if label}


class ScopedChoice(NamedTuple):
    label: str
    group: str | None
    base_value: str


@lru_cache(maxsize=8192)
def scoped_value(source, group, base_value):
    payload = json.dumps([source, group, base_value])
    return "group:" + hashlib.sha256(payload.encode()).hexdigest()[:32]


class FacetGroups:
    def __init__(self, presentation):
        self.sources = presentation.filter_group_fields
        self.groups = {
            key: {facet_value(value): group.label
                  for group in presentation.filter_groups[key] for value in group.values}
            for key in self.sources
        }

    def choices(self, facets, key):
        plain = facet_choices(facets, key)
        if key not in self.sources or not plain:
            return plain
        source = self.sources[key]
        mapping = self.groups[key]
        headings = {mapping[value] for value in facet_choices(facets, source) if value in mapping}
        return {
            scoped_value(source, group, value): ScopedChoice(label, group, value)
            for group in (headings or (None,)) for value, label in plain.items()
        }

    def matches(self, key, choices, values):
        return not values.isdisjoint(choices) or (
            key in self.sources and any(choice.base_value in values for choice in choices.values())
        )


def public_product_facets(products, presentation, grouping):
    if not grouping.sources:
        return
    visible = configured_keys(presentation, grouping_sources=False)
    remembered = presentation.remembered_filter
    for product in products:
        facets = product["facets"]
        if remembered in grouping.sources:
            product["remembered_values"] = list(grouping.choices(facets, remembered))
        product["facets"] = {key: values for key, values in facets.items() if key in visible}


def searchable_terms(variant, visible):
    return [
        fold(value)
        for value in (
            variant["name"],
            variant["reference"],
            *(label for key, values in variant["facets"].items() if key in visible for label in values),
        )
        if value
    ]


def facet_fields(presentation):
    return [
        key
        for key in [presentation.primary_filter, *presentation.secondary_filters]
        if key
    ]


def group_key(variant):
    if group := variant.get("group_id"):
        return "group:" + group
    return "sku:" + variant["id"]


def name_order(name):
    return tuple(
        int(part) if index % 2 else part
        for index, part in enumerate(DIGITS.split(fold(name)))
    )


def facet_options(options):
    def pack(value, choice):
        if isinstance(choice, ScopedChoice):
            return {"value": value, "label": choice.label, "group": choice.group,
                    "base_value": choice.base_value}
        return {"value": value, "label": choice}

    return {
        key: sorted((pack(value, choice) for value, choice in choices.items()),
                    key=lambda option: (name_order(option["label"]), option["value"]))
        for key, choices in options.items()
        if choices
    }


def discount(variant):
    price, original = variant["price"], variant["original_price"]
    return (
        floor((original - price) / original * 100 + 1e-9)
        if price is not None and original and original > price
        else 0
    )


def page_groups(
    variants,
    *,
    presentation,
    q,
    filters,
    sort,
    page,
    limit,
    score=None,
    clock=None,
    ranks=None,
    liked=None,
    prepare_order=None,
):
    """Apply every active constraint except a facet’s own selection to its options."""
    groups = defaultdict(list)
    options = {field: {} for field in facet_fields(presentation)} if page == 1 else {}
    grouping = FacetGroups(presentation)
    visible = configured_keys(presentation, grouping_sources=False)
    filters = {key: set(values) if isinstance(values, list) else {values} for key, values in filters.items()}
    term = fold(q.strip())
    for variant in variants:
        group = group_key(variant)
        if liked is not None and group not in liked:
            continue
        if term and not any(term in value for value in searchable_terms(variant, visible)):
            continue
        selected = {
            key: grouping.choices(variant["facets"], key)
            for key in options.keys() | filters.keys()
        }
        failed = {
            key for key, values in filters.items()
            if not grouping.matches(key, selected[key], values)
        }
        for key, choices in options.items():
            if failed - {key}:
                continue
            for value, label in selected[key].items():
                choices.setdefault(value, label)
        if not failed:
            groups[group].append(variant)

    matches = list(groups.values())
    if prepare_order:
        prepare_order([variant for group in matches for variant in group])
    if ranks is not None:
        matches.sort(key=lambda group: min(ranks[item["id"]] for item in group))
    elif sort == "name":
        matches.sort(key=lambda group: name_order(group[0]["name"] or ""))
    elif sort in ("newest", "merchandising"):
        matches.sort(
            key=lambda group: group_order_values(group, sort, score, clock),
            reverse=True,
        )
    elif sort == "best-sellers":
        matches.sort(key=lambda group: sum(item.get("sold", 0) for item in group), reverse=True)
    elif sort == "discount":
        matches.sort(key=lambda group: max(map(discount, group)), reverse=True)
    elif sort in ("price-asc", "price-desc"):

        def price_order(group):
            price = min(
                (item["price"] for item in group if item["price"] is not None),
                default=None,
            )
            return (price is None, (price or 0) * (-1 if sort == "price-desc" else 1))

        matches.sort(key=price_order)

    matches.sort(key=lambda group: not any(item.get("has_photo", False) for item in group))
    start, end = (page - 1) * limit, page * limit
    return (
        [item["id"] for group in matches[start:end] for item in group],
        page + 1 if len(matches) > end else None,
        facet_options(options),
    )
