"""Ranking formula ported from pi-server f79d980, varejonline-bi/app/store_ranking.py."""

import hashlib
import math
from collections import defaultdict
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

ALGORITHM = "pi-merchandising-v1"
FACTORS = ("age", "excess", "demand", "season", "discount", "value")
Season = Literal["summer", "autumn", "winter", "spring", "evergreen"]


class MerchandisingScore(BaseModel):
    model_config = ConfigDict(extra="forbid")
    weights: dict[str, Annotated[float, Field(ge=0, le=100, allow_inf_nan=False)]]
    season: Season | Literal["auto", "all"] = "auto"
    mapping: dict[Annotated[str, Field(min_length=1, max_length=100)], Season] = Field(
        default_factory=dict, max_length=500
    )
    rotationPercent: int = Field(default=8, ge=0, le=20)
    maxCategoryPer12: int = Field(default=4, ge=0, le=12)
    maxColorsPerParent: int = Field(default=1, ge=1, le=12)
    ageStartDays: int = Field(default=90, ge=0, le=3650)
    ageFullDays: int = Field(default=365, ge=1, le=7300)
    targetWeeks: float = Field(default=4, ge=0, le=520)
    excessWeeks: float = Field(default=20, gt=0, le=1040)

    @model_validator(mode="after")
    def valid(self):
        if set(self.weights) != set(FACTORS) or not sum(self.weights.values()):
            raise ValueError(
                "Defina as seis prioridades, com ao menos uma acima de zero."
            )
        if (
            self.ageFullDays <= self.ageStartDays
            or self.excessWeeks <= self.targetWeeks
        ):
            raise ValueError("O limite máximo precisa superar o início da faixa.")
        return self


def merchandising_config(config):
    if config.get("algorithm") != ALGORITHM:
        return None
    try:
        return MerchandisingScore.model_validate(
            {
                "weights": config.get("weights"),
                **config.get("context", {}),
                **config.get("diversity_limits", {}),
                **config.get("parameters", {}),
            }
        )
    except (TypeError, ValidationError):
        return None


def clamp(value):
    return max(0, min(1, value))


def season_now(now, timezone):
    month = now.astimezone(timezone).month
    return (
        "summer"
        if month in (12, 1, 2)
        else (
            "autumn"
            if month in (3, 4, 5)
            else "winter"
            if month in (6, 7, 8)
            else "spring"
        )
    )


def rank_products(products, config, signals, seed, now, timezone):
    cfg = config.model_dump()
    target = season_now(now, timezone) if cfg["season"] == "auto" else cfg["season"]
    weights = cfg["weights"]
    total = sum(weights.values()) or 1
    grouped = {}
    for p in products:
        grouped.setdefault(p["ranking_key"], []).append(p)
    rows = []
    for key, variants in grouped.items():
        signal = signals[key]
        qty = sum(p["stock"] for p in variants)
        amounts = [
            (p["stock"], p["price"])
            for p in variants
            if p["price"] is not None and p["stock"] > 0
        ]
        price = (
            sum(q * v for q, v in amounts) / sum(q for q, _ in amounts)
            if amounts
            else None
        )
        discount = (
            sum(p["stock"] * p["discountPercent"] for p in variants) / qty if qty else 0
        )
        demand = signal.get("weeklyDemand", 0)
        peer = signal.get("peerDemand", 0)
        cover = qty / demand if demand > 0 else None
        age = signal.get("ageDays")
        collection = signal.get("collection", variants[0].get("collection", ""))
        mapped = cfg["mapping"].get(collection, "unknown")
        seasonal = (
            0.5
            if target == "all" or mapped == "unknown"
            else 1.0
            if mapped == target
            else 0.5
            if mapped == "evergreen"
            else 0.0
        )
        features = {
            "age": (
                clamp(
                    (age - cfg["ageStartDays"])
                    / (cfg["ageFullDays"] - cfg["ageStartDays"])
                )
                if age is not None
                else 0.5
            ),
            "excess": (
                clamp(
                    (cover - cfg["targetWeeks"])
                    / (cfg["excessWeeks"] - cfg["targetWeeks"])
                )
                if cover is not None
                else 0.5
            ),
            "demand": clamp(demand / (demand + peer)) if demand + peer else 0.5,
            "season": seasonal,
            "discount": clamp(discount / 100),
            "value": price,
        }
        if age is not None and signal.get("ageSource") != "receipts":
            # Creation dates are weaker evidence than the age of remaining units.
            confidence = max(0.25, min(1, signal.get("receiptCoverage", 0)))
            features["age"] = 0.5 + (features["age"] - 0.5) * confidence
        rows.append(
            {
                "parent": key[:2],
                "reference": key[1],
                "color": key[2],
                "name": variants[0]["name"],
                "stock": qty,
                "price": price,
                "features": features,
                "signal": signal,
                "weeksOfCover": round(cover, 1) if cover is not None else None,
                "ageDays": age,
                "collection": collection,
                "category": signal.get("family") or variants[0].get("category") or "Outros",
                "ids": [p["id"] for p in variants],
            }
        )
    values = sorted(math.log1p(r["price"]) for r in rows if r["price"] is not None)
    ceiling = values[min(len(values) - 1, int(len(values) * 0.95))] if values else 1
    positive_rates = sorted(
        r["signal"].get("weeklyDemand", 0)
        for r in rows
        if r["signal"].get("weeklyDemand", 0) > 0
    )
    median_rate = positive_rates[len(positive_rates) // 2] if positive_rates else 0
    for row in rows:
        rate = row["signal"].get("weeklyDemand", 0)
        if rate > 0 and median_rate > 0:
            row["features"]["demand"] = 0.5 * row["features"]["demand"] + 0.5 * rate / (
                rate + median_rate
            )
        row["features"]["value"] = (
            min(1, math.log1p(row["price"]) / ceiling)
            if row["price"] is not None and ceiling
            else 0.5
        )
        row["score"] = round(
            100 * sum(weights[k] * row["features"][k] for k in FACTORS) / total, 2
        )
    rows.sort(key=lambda r: (-r["score"], r["name"], r["reference"], r["color"]))
    result = []
    parents = defaultdict(int)
    categories = defaultdict(int)
    digests = {
        (row["parent"], row["color"]): hashlib.sha256(
            f"{seed}|{row['reference']}|{row['color']}".encode()
        ).hexdigest()
        for row in rows
    }
    while rows:
        pos = len(result)
        if pos % 12 == 0:
            parents.clear()
            categories.clear()
        candidates = [
            i
            for i, r in enumerate(rows[:80])
            if parents[r["parent"]] < cfg["maxColorsPerParent"]
            and (
                not cfg["maxCategoryPer12"]
                or categories[r["category"]] < cfg["maxCategoryPer12"]
            )
        ]
        if not candidates:
            candidates = [0]  # Scarce inventories never produce empty slots.
        explore = math.floor((pos + 1) * cfg["rotationPercent"] / 100) > math.floor(
            pos * cfg["rotationPercent"] / 100
        )
        index = (
            min(
                candidates, key=lambda i: digests[(rows[i]["parent"], rows[i]["color"])]
            )
            if explore
            else candidates[0]
        )
        row = rows.pop(index)
        row["exploration"] = explore
        result.append(row)
        parents[row["parent"]] += 1
        categories[row["category"]] += 1
    return result
