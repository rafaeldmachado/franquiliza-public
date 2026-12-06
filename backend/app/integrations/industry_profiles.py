"""Compatibility projections for clients that explicitly request a profile."""

import json
from functools import cache
from pathlib import Path

from pydantic import TypeAdapter

from ..catalog_configuration import ProjectionField, project


@cache
def projection_profiles():
    path = Path(__file__).parents[1] / "config_data" / "catalog-projections.json"
    return TypeAdapter(dict[str, dict[str, ProjectionField]]).validate_python(
        json.loads(path.read_text())
    )


def export_projection(product, rules, profile):
    if profile == "generic":
        return {}
    return project(product, projection_profiles().get(profile, rules))
