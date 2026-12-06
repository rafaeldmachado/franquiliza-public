"""Operating calendars are data shared by sales forecasts and purchase plans."""

from calendar import monthrange
from datetime import date, timedelta
from typing import Annotated, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

DAY = timedelta(days=1)
EventKey = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,47}$")]


class ForecastEvent(BaseModel, extra="forbid"):
    group: EventKey
    anchor: Literal["fixed", "weekday", "easter", "date"]
    month: int | None = Field(default=None, ge=1, le=12)
    day: int | None = Field(default=None, ge=1, le=31)
    weekday: int | None = Field(default=None, ge=0, le=6)
    week: int | None = Field(default=None, ge=1, le=4)
    on: date | None = None
    offset: int = Field(default=0, ge=-90, le=90)
    before: int = Field(default=0, ge=0, le=30)
    after: int = Field(default=0, ge=0, le=30)

    @model_validator(mode="after")
    def validate_anchor(self):
        required = {
            "fixed": {"month", "day"},
            "weekday": {"month", "weekday", "week"},
            "easter": set(),
            "date": {"on"},
        }[self.anchor]
        fields = {"month", "day", "weekday", "week", "on"}
        if {key for key in fields if getattr(self, key) is not None} != required:
            raise ValueError("Informe os campos da origem da data do evento.")
        if self.anchor == "fixed" and self.day > monthrange(2000, self.month)[1]:
            raise ValueError("Informe um dia válido para o mês do evento.")
        if self.on and not 1900 <= self.on.year <= 2200:
            raise ValueError("Informe o ano do evento entre 1900 e 2200.")
        return self

    def anchor_day(self, year):
        if self.anchor == "date":
            return self.on if self.on.year == year else None
        if self.anchor == "easter":
            return easter(year)
        if self.anchor == "weekday":
            first = date(year, self.month, 1)
            return first + ((self.weekday - first.weekday()) % 7 + 7 * (self.week - 1)) * DAY
        if self.day <= monthrange(year, self.month)[1]:
            return date(year, self.month, self.day)
        return None


class ForecastCalendar(BaseModel, extra="forbid"):
    events: list[ForecastEvent] = Field(default_factory=list, max_length=80)
    prior_weights: dict[EventKey, Annotated[float, Field(gt=0, le=20)]] = Field(
        default_factory=dict, max_length=80
    )

    @field_validator("prior_weights")
    @classmethod
    def known_groups(cls, values, info):
        if not values.keys() <= {event.group for event in info.data.get("events", [])}:
            raise ValueError("Use apenas grupos de evento definidos no calendário.")
        return values


def easter(year):
    """Gregorian computus, for events specified relative to Easter Sunday."""
    golden = year % 19
    century, remainder = divmod(year, 100)
    leap_centuries, centuries_left = divmod(century, 4)
    correction = (century - (century + 8) // 25 + 1) // 3
    epact = (19 * golden + century - leap_centuries - correction + 15) % 30
    leap_years, years_left = divmod(remainder, 4)
    weekday = (32 + 2 * centuries_left + 2 * leap_years - epact - years_left) % 7
    shift = (golden + 11 * epact + 22 * weekday) // 451
    month, zero_day = divmod(epact + weekday - 7 * shift + 114, 31)
    return date(year, month, zero_day + 1)


class TradingCalendar:
    def __init__(self, policy=None):
        self.policy = policy if policy is not None else ForecastCalendar()
        self._years = {}

    def group(self, stamp):
        if stamp.year not in self._years:
            self._years[stamp.year] = self._events(stamp.year)
        return self._years[stamp.year].get(stamp)

    def _events(self, year):
        groups = {}
        for rule in self.policy.events:
            for reference in range(max(year - 1, 1), min(year + 1, 9999) + 1):
                anchor = rule.anchor_day(reference)
                if anchor is None:
                    continue
                for offset in range(rule.offset - rule.before, rule.offset + rule.after + 1):
                    ordinal = anchor.toordinal() + offset
                    if not 1 <= ordinal <= date.max.toordinal():
                        continue
                    day = date.fromordinal(ordinal)
                    if day.year == year:
                        groups.setdefault(day, rule.group)
        return groups
