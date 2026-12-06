"""Versioned industry/provider details, independent of the relational business spine.

Namespaces are owned by adapters or applications (e.g. food.traceability). Data
is retained, not interpreted as executable pricing, availability or tax rules.
"""

from typing import Annotated, Any
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter

Namespace = Annotated[
    str,
    StringConstraints(
        pattern=r"^[a-z][a-z0-9_-]*(?:\.[a-z][a-z0-9_-]*)+$", max_length=120
    ),
]


class Extension(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: int = Field(ge=1, strict=True)
    data: dict[str, Any]


Extensions = Annotated[dict[Namespace, Extension], Field(max_length=50)]
EXTENSIONS = TypeAdapter(Extensions)
