"""Storefront order policies and ranking signals available from the stock index."""

from datetime import datetime, timezone
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import BigInteger, Date, cast, func, select

from .db import Record
from .storefront_merchandising import merchandising_config

SCORE_ALGORITHM = "stock-recency-v1"


class StorefrontScore(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stock: int = Field(ge=0, le=100)
    recent: int = Field(ge=0, le=100)
    stock_target: int = Field(default=12, ge=1, le=100000)
    recent_days: int = Field(default=90, ge=1, le=3650)

    @model_validator(mode="after")
    def positive_weights(self):
        if not self.stock and not self.recent:
            raise ValueError("Informe pelo menos um peso maior que zero")
        return self


def score_config(config):
    if not isinstance(config, dict):
        return None
    if result := merchandising_config(config):
        return result
    if config.get("algorithm") == SCORE_ALGORITHM:
        try:
            weights = config.get("weights", {})
            parameters = config.get("parameters", {})
            if set(weights) != {"stock", "recent"} or set(parameters) - {
                "stock_target",
                "recent_days",
            }:
                return None
            return StorefrontScore.model_validate({**weights, **parameters})
        except (ValidationError, TypeError):
            return None


def policy_rows(store, *kinds):
    return select(Record).where(
        Record.tenant_id == store.tenant_id,
        Record.store_id == store.id,
        Record.kind.in_(kinds),
    )


def policy_date(value):
    try:
        result = datetime.fromisoformat(value)
        return result if result.tzinfo else None
    except (TypeError, ValueError):
        return None


def storefront_order(db, store, clock):
    settings = store.settings.get("storefront", {})
    for schedule in db.scalars(
        policy_rows(store, "ranking_schedule").order_by(Record.source_id)
    ):
        rule = schedule.data
        start = policy_date(rule.get("starts_at"))
        end = policy_date(rule.get("expires_at"))
        if not rule.get("canceled") and start and end and start <= clock < end:
            if score := score_config(rule.get("config")):
                return "merchandising", score
    choice = settings.get("default_sort", "stock-desc")
    if choice == "merchandising":
        profile = db.scalar(
            policy_rows(store, "ranking_profile").where(
                Record.source_id == settings.get("default_profile_id")
            )
        )
        if profile and not profile.data.get("archived"):
            if score := score_config(profile.data.get("config")):
                return choice, score
    return (
        {
            "name": "name",
            "newest": "newest",
            "best-sellers": "best-sellers",
            "discount-desc": "discount",
            "price-asc": "price-asc",
            "price-desc": "price-desc",
        }.get(choice, "default"),
        None,
    )


def group_order_values(group, sort, score, clock):
    dates = [row["created_at"] for row in group if row.get("created_at")]
    newest = max(dates, default=None)
    if sort == "newest":
        return newest.timestamp() if newest else float("-inf")
    stock = sum((row["rank_stock"] for row in group), Decimal(0))
    age = (
        max(0, (clock.date() - newest.astimezone(timezone.utc).date()).days)
        if newest
        else score.recent_days
    )
    # Both criteria share the same denominator for every group in the profile.
    return (
        score.stock * min(stock, score.stock_target) * score.recent_days
        + score.recent * max(0, score.recent_days - age) * score.stock_target
    )


def indexed_order_values(columns, sort, score, clock, whole_units):
    newest = func.max(columns.created_at).over(partition_by=columns.group_key)
    if sort == "newest":
        return newest
    stock = func.floor(columns.stock) if whole_units else columns.stock
    total = func.sum(stock).over(partition_by=columns.group_key)
    age = cast(clock.date() - cast(func.timezone("UTC", newest), Date), BigInteger)
    return (
        score.stock * func.least(total, score.stock_target) * score.recent_days
        + score.recent
        * func.greatest(
            0,
            score.recent_days - func.greatest(0, func.coalesce(age, score.recent_days)),
        )
        * score.stock_target
    )
