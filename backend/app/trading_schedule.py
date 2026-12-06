"""Store-specific opening hours for attendance comparisons."""

from datetime import date
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

Weekday = Annotated[int, Field(ge=0, le=6)]
ClockTime = Annotated[str, Field(pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")]
ClosingTime = Annotated[str, Field(pattern=r"^(?:(?:[01][0-9]|2[0-3]):[0-5][0-9]|24:00)$")]


class OpeningHours(BaseModel):
    model_config = ConfigDict(extra="forbid")
    opening: ClockTime
    closing: ClosingTime

    @model_validator(mode="after")
    def ordered_hours(self):
        if self.opening >= self.closing:
            raise ValueError("A abertura deve ser anterior ao fechamento.")
        return self

    def minutes(self):
        def from_midnight(value):
            hour, minute = map(int, value.split(":"))
            return 60 * hour + minute

        return from_midnight(self.opening), from_midnight(self.closing)


class AttendanceSchedule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Monday is 0. An explicit null marks a closed weekday or date.
    weekdays: dict[Weekday, OpeningHours | None] = Field(default_factory=dict)
    exceptions: dict[date, OpeningHours | None] = Field(default_factory=dict)

    def hours_for(self, day, default_hours):
        if day in self.exceptions:
            hours = self.exceptions[day]
        elif day.weekday() in self.weekdays:
            hours = self.weekdays[day.weekday()]
        else:
            return default_hours
        return hours.minutes() if hours is not None else (0, 0)
