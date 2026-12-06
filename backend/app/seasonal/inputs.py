from calendar import monthrange
from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, StringConstraints, model_validator

from ..catalog_configuration import SeasonalPolicy
from .taxonomy import collection, normalize

Label = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]
Percent = Annotated[float, Field(ge=0, le=100)]
Growth = Annotated[float, Field(ge=-100, le=500)]
Money = Annotated[float, Field(ge=0, le=1_000_000_000)]
Units = Annotated[int, Field(ge=0, le=1_000_000)]


def month(day, shift=0):
    year, index = divmod(day.year * 12 + day.month - 1 + shift, 12)
    return date(year, index + 1, 1)


def month_end(day):
    return day.replace(day=monthrange(day.year, day.month)[1])


def month_count(start, end):
    return (end.year - start.year) * 12 + end.month - start.month + 1


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Context(Input):
    connection: Label
    as_of: date
    season: Label
    comparable_collection: Label
    season_from: date
    season_to: date
    comparable_from: date
    aliases: dict[Label, Label] = Field(default_factory=dict, max_length=80)

    _taxonomy: SeasonalPolicy = PrivateAttr(default_factory=SeasonalPolicy)

    def collection(self, label):
        return collection(label, self._taxonomy, self.aliases)

    @property
    def taxonomy(self):
        return self._taxonomy

    def bind_taxonomy(self, taxonomy):
        self._taxonomy = taxonomy
        if not all(collection(value, taxonomy)[0] for value in self.aliases.values()):
            raise ValueError("O destino de cada alias deve ser um código de coleção conhecido.")
        if not all(self.collection(label)[0] for label in (self.season, self.comparable_collection)):
            raise ValueError("Mapeie o código da coleção antes de calcular.")

    @property
    def months(self):
        return month_count(self.season_from, self.season_to)

    @property
    def comparable_end(self):
        return month_end(month(self.comparable_from, self.months - 1))

    @model_validator(mode="after")
    def validate_periods(self):
        if any(
            day.year < 2004 or day.year > 2100
            for day in (
                self.as_of,
                self.season_from,
                self.season_to,
                self.comparable_from,
            )
        ):
            raise ValueError("Ano fora do intervalo aceito.")
        if (
            any(
                day.day != 1
                for day in (
                    self.season_from,
                    self.season_to,
                    self.comparable_from,
                )
            )
            or not 1 <= self.months <= 12
        ):
            raise ValueError("Informe de 1 a 12 meses inteiros.")
        if not self.comparable_end < self.as_of < self.season_from:
            raise ValueError(
                "Use um comparável concluído antes da data-base e inicie a temporada depois dela."
            )
        if month_count(self.as_of, self.season_from) > 19:
            raise ValueError("A data-base pode anteceder as vendas em até 18 meses.")
        self.season = normalize(self.season)
        self.comparable_collection = normalize(self.comparable_collection)
        self.aliases = {normalize(k): normalize(v) for k, v in self.aliases.items()}
        return self


class Promotion(Input):
    month: date
    lift: Annotated[float, Field(ge=0, le=500)]


class Assumptions(Input):
    new_growth: Growth = 0
    returning_growth: Growth = 0
    anonymous_growth: Growth = 0
    frequency_growth: Growth = 0
    basket_growth: Growth = 0
    inflation: Growth = 0
    discount: Percent | None = None
    reserve: Percent = 0
    reuse: Percent = 50
    reuse_mode: Literal["sku", "model"] = "model"
    buffer: Percent = 15
    deep_discount: Percent = 30
    promotions: list[Promotion] = Field(default_factory=list, max_length=18)
    budget: Money | None = None
    sellability_weight: Percent = 40
    margin_weight: Percent = 25
    price_weight: Percent = 10
    variety_weight: Percent = 25


class Candidate(Input):
    sku: Label
    compare_sku: Label | None = None
    cost: Money | None = None
    price: Money | None = None
    name: Label | None = None
    model: Label | None = None
    maximum: Units = 1_000_000


class Scenario(Input):
    context: Context
    assumptions: Assumptions = Field(default_factory=Assumptions)
    candidates: list[Candidate] = Field(default_factory=list, max_length=250)

    @model_validator(mode="after")
    def validate_choices(self):
        events = [event.month for event in self.assumptions.promotions]
        if len(events) != len(set(events)) or any(
            day.day != 1
            or not month(self.context.as_of) <= day < self.context.season_from
            for day in events
        ):
            raise ValueError(
                "Informe um evento por mês entre a data-base e a temporada."
            )
        if len({item.sku for item in self.candidates}) != len(self.candidates):
            raise ValueError("Inclua cada SKU candidato uma única vez.")
        return self


class Draft(Input):
    key: UUID
    title: Label
    scenario: Scenario
    fingerprint: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    quantities: dict[Label, Units] = Field(max_length=250)
