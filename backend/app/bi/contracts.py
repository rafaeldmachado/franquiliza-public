"""Internal analytics requests are constructed by the BFF after live authorization."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..forecast_calendar import ForecastCalendar
from ..trading_schedule import AttendanceSchedule

Topic = Literal[
    "overview",
    "sales",
    "sellers",
    "inventory",
    "customers",
    "purchases",
    "forecast",
    "working-capital",
    "cash",
    "receivables",
    "payables",
    "marketing",
]


class ReportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tenant_id: str = Field(min_length=1, max_length=200)
    store_id: str = Field(min_length=1, max_length=200)
    connection_id: str | None = Field(default=None, max_length=200)
    topic: Topic
    start: date
    end: date
    currency: str = Field(default="BRL", pattern=r"^[A-Z]{3}$")
    reference_cost_currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    allowed_topics: list[Topic] = Field(default_factory=list, max_length=12)
    # None means store-wide authority; [] means no mapped ERP sellers, never all.
    seller_ids: list[str] | None = Field(default_factory=list, max_length=100)
    costs: bool = False
    margins: bool = False
    customer_identity: bool = False
    store_sales: bool = False
    summary_only: bool = False
    headlines_only: bool = False
    reference_at: datetime | None = None
    inventory_reference_date: date | None = None
    assignment_seed: str = Field(default="franquiliza-v1", max_length=200)
    profile_dimensions: list[str] = Field(default_factory=list, max_length=12)
    count_units: list[str] = Field(
        default_factory=lambda: [
            "UN",
            "PC",
            "PÇ",
            "PCA",
            "PECA",
            "CJ",
            "CONJ",
            "PAR",
            "CX",
            "KIT",
            "PT",
            "PCT",
            "PACOTE",
            "DZ",
        ],
        max_length=50,
    )
    live_contacts: list[dict] = Field(default_factory=list, max_length=10000)
    live_events: list[dict] = Field(default_factory=list, max_length=5000)
    include_revisions: bool = False
    contact_total: int = Field(default=0, ge=0)
    customer_view: Literal["queue", "agenda", "all", "history", "results"] = "all"
    customer_channel: Literal["all", "whatsapp", "email", "phone"] = "all"
    customer_seller: str = Field(default="", max_length=200)
    cooldown: int = Field(default=30, ge=0, le=180)
    contact_pause: int = Field(default=14, ge=1, le=180)
    open_hour: int = Field(default=0, ge=0, le=23)
    close_hour: int = Field(default=24, ge=1, le=24)
    attendance_hours: tuple[int, int] | None = None
    attendance_schedule: AttendanceSchedule = Field(default_factory=AttendanceSchedule)
    source_connected: bool = False
    forecast_calendar: ForecastCalendar = Field(default_factory=ForecastCalendar)
    search: str = Field(default="", max_length=100)
    facet: str = Field(default="", max_length=100)
    unit: str = Field(default="", max_length=50)
    horizon: int = Field(default=30, ge=7, le=90)
    limit: int = Field(default=50, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=10000)

    @model_validator(mode="after")
    def dates_and_scope(self):
        if self.close_hour <= self.open_hour:
            raise ValueError("Faixa de horários inválida")
        if self.attendance_hours is not None:
            opens, closes = self.attendance_hours
            if not 0 <= opens < closes <= 24:
                raise ValueError("Horário de atendimento inválido")
        if self.end < self.start or (self.end - self.start).days > 366:
            raise ValueError("Período inválido (máximo 366 dias)")
        if self.topic != "overview" and self.topic not in self.allowed_topics:
            raise ValueError("Tópico fora do escopo autorizado")
        if not self.allowed_topics:
            raise ValueError("Nenhum tópico autorizado")
        return self
