"""Delivery-backed WABA accounting and tenant-only billing exports."""

from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
import json
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select

from .auth import identity
from .bi.api import private
from .crm_channels import channel_status, get_channel, provider_failure
from .crm_customers import STORE_PATH, crm_access, phone_number, save_record
from .crm_models import Message
from .crm_providers import ProviderError, credentials, graph, rate_card
from .db import Membership, Record, Session, now, tenant_session
from .operations import audit, lock_store

router = APIRouter()
PRICE_ANALYTICS = "https://developers.facebook.com/docs/graph-api/reference/whats-app-business-account/pricing_analytics/"
FREE = {"free_customer_service", "free_entry_point", "free_group_customer_service"}
CATEGORIES = {
    "authentication",
    "authentication-international",
    "group_marketing",
    "group_service",
    "group_utility",
    "marketing",
    "marketing_lite",
    "referral_conversion",
    "service",
    "utility",
}


PRICING_FIELDS = ("type", "category", "pricing_model")


def pricing_evidence(receipts):
    sent = [row.pricing for row in receipts if row.status == "sent"]
    final = [row.pricing for row in receipts if row.status in ("delivered", "read")]
    sent = [
        {key: price[key] for key in PRICING_FIELDS if price.get(key)} for price in sent
    ]
    final = [
        {key: price[key] for key in PRICING_FIELDS if price.get(key)} for price in final
    ]

    def combine(evidence):
        values = {}
        for key in PRICING_FIELDS:
            observed = {record[key] for record in evidence if key in record}
            if len(observed) > 1:
                return {}, True
            if observed:
                values[key] = observed.pop()
        return values, False

    final_fields, final_conflict = combine(final)
    all_fields, conflict = combine(final + sent)
    if len(final_fields) == len(PRICING_FIELDS):
        reasons = ["sent_pricing_conflict"] if conflict else []
        return final_fields, "final", reasons
    if final_conflict or conflict:
        return {}, None, ["pricing_evidence_conflict"]
    if len(all_fields) == len(PRICING_FIELDS):
        if final_fields:
            return all_fields, "mixed", ["pricing_completed_from_sent"]
        return all_fields, "sent", ["sent_pricing_only"]
    return (
        all_fields,
        None,
        ["pricing_metadata_incomplete" if all_fields else "pricing_metadata_missing"],
    )


def delivery_times(receipts):
    delivered = min(
        (row.at for row in receipts if row.status == "delivered"), default=None
    )
    read = min((row.at for row in receipts if row.status == "read"), default=None)
    if not (read or delivered):
        return None
    reasons = []
    if delivered and read and delivered > read:
        reasons.append("delivery_timestamp_conflict")
        delivered = None
    confirmed = delivered or read
    if delivered:
        return delivered, confirmed, delivered, reasons
    sent = min((row.at for row in receipts if row.status == "sent"), default=None)
    if sent and sent > confirmed:
        if not reasons:
            reasons.append("delivery_timestamp_conflict")
        sent = None
    return None, confirmed, sent, reasons


def delivery_rate(channel, message, phone, category, day):
    if not phone or not day:
        return None
    details = message.details
    previous = details.get("usage") or {}
    zone = ZoneInfo(details["billing_timezone"])
    previous_day = previous.get("rate_date")
    if not previous_day and previous.get("delivered_at"):
        previous_day = (
            datetime.fromisoformat(previous["delivered_at"])
            .astimezone(zone)
            .date()
            .isoformat()
        )
    pinned = previous.get("rate")
    if previous_day == day.isoformat() and previous.get("category") == category:
        if pinned and phone.startswith(pinned.get("calling_code") or "+"):
            return pinned
        if previous.get("status") == "billable" and "rate_unavailable" in previous.get(
            "reasons", []
        ):
            return None
    initial = details.get("estimate")
    if (
        initial
        and initial["category"] == category
        and phone.startswith(initial.get("calling_code") or "+")
        and message.created_at.astimezone(zone).date() == day
    ):
        return initial
    return rate_card(
        channel,
        phone,
        category,
        day,
        billing={
            "billing_currency": details.get("billing_currency"),
            "rate_tier": details.get("billing_rate_tier", details.get("rate_tier", {})),
        },
    )


def delivered_usage(channel, message, receipts):
    times = delivery_times(receipts)
    if times is None:
        return None
    delivered, confirmed, earliest, reasons = times
    fields, source, pricing_reasons = pricing_evidence(receipts)
    reasons.extend(pricing_reasons)
    pricing_type, category, model = (fields.get(key) for key in PRICING_FIELDS)
    conflict = "pricing_evidence_conflict" in reasons
    billing_timezone = message.details.get("billing_timezone")
    billing_period = rate_day = latest_day = first_day = None
    if billing_timezone:
        zone = ZoneInfo(billing_timezone)
        latest_day = confirmed.astimezone(zone).date()
        first_day = earliest.astimezone(zone).date() if earliest else None
        if first_day and first_day.strftime("%Y-%m") == latest_day.strftime("%Y-%m"):
            billing_period = latest_day.strftime("%Y-%m")
        if first_day == latest_day:
            rate_day = latest_day
    else:
        reasons.append("missing_billing_timezone")
    if billing_timezone and not billing_period:
        reasons.append("delivery_period_unknown")

    state = "unknown"
    if source and model == "PMP" and category in CATEGORIES:
        if pricing_type == "regular":
            state = "billable"
        elif pricing_type in FREE:
            state = "free"
            cutoff = date(2026, 10, 1)
            service_rule_changed = (
                pricing_type == "free_customer_service" and category != "service"
            ) or (
                pricing_type == "free_group_customer_service"
                and category != "group_service"
            )
            if service_rule_changed and (not latest_day or latest_day >= cutoff):
                state = "unknown"
                if first_day and first_day >= cutoff:
                    conflict = True
                    reasons.append("pricing_policy_conflict")
                else:
                    reasons.append("pricing_policy_date_unknown")
        else:
            reasons.append("unsupported_pricing")
    elif source:
        reasons.append("unsupported_pricing")

    phones = {
        row.pricing["phone"]
        for row in receipts
        if row.status in ("delivered", "read") and row.pricing.get("phone")
    }
    if not phones:
        phones = {
            row.pricing["phone"]
            for row in receipts
            if row.status == "sent" and row.pricing.get("phone")
        }
    phone = next(iter(phones)) if len(phones) == 1 else None
    if not phones and (message.dedupe_key or "").startswith("phone:"):
        phone = message.dedupe_key.removeprefix("phone:")
    rate = None
    if state == "billable":
        if billing_timezone and not rate_day:
            reasons.append("delivery_rate_date_unknown")
        if not phone:
            reasons.append("recipient_market_unknown")
        if rate_day and phone:
            rate = delivery_rate(channel, message, phone, category, rate_day)
            if not rate:
                reasons.append("rate_unavailable")
    return {
        "status": state,
        "delivery_evidence": "delivered" if delivered else "read",
        "delivery_confirmed_at": confirmed.isoformat(),
        "delivery_earliest_at": earliest.isoformat() if earliest else None,
        "confirmation_period_utc": confirmed.astimezone(timezone.utc).strftime("%Y-%m"),
        "delivered_at": delivered.isoformat() if delivered else None,
        "period": billing_period,
        "period_basis": billing_timezone,
        "rate_date": rate_day.isoformat() if rate_day else None,
        "category": category,
        "pricing_type": pricing_type,
        "pricing_model": model,
        "pricing_source": source,
        "conflict": conflict or "sent_pricing_conflict" in reasons,
        "reasons": reasons,
        "rate": rate,
        "market": rate["market"] if rate else None,
        "currency": rate["currency"]
        if rate
        else message.details.get("billing_currency"),
        "meta_estimate": rate["amount"] if rate else None,
        "meta_actual": "0" if state == "free" and source == "final" else None,
    }


def is_tenant_owner(db, tenant_id, subject):
    return bool(
        db.scalar(
            select(Membership.id)
            .where(
                Membership.tenant_id == tenant_id,
                Membership.subject == subject,
                Membership.role == "owner",
                Membership.store_id.is_(None),
                Membership.active.is_(True),
            )
            .limit(1)
        )
    )


def tenant_owner(claims, tenant_id):
    with Session() as db:
        if not is_tenant_owner(db, tenant_id, claims["sub"]):
            raise HTTPException(403, "Disponível para o titular da rede")


def month_bounds(period):
    start = date.fromisoformat(period + "-01")
    end = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
    return start, end


class BillingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    billing_owner: Literal["tenant", "franquiliza", "unknown"]
    billing_currency: str = Field(pattern=r"^[A-Z]{3}$")
    billing_timezone: str = Field(max_length=70)
    rate_tier: dict[str, str] = Field(default_factory=dict, max_length=12)
    provider_fee: str | None = Field(default=None, pattern=r"^\d{1,6}(?:\.\d{1,8})?$")

    @field_validator("billing_timezone")
    @classmethod
    def validate_zone(cls, value):
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("Fuso horário inválido") from None
        return value


@router.put(STORE_PATH + "/usage/meta/settings")
def billing_settings(store_id: str, value: BillingConfig, claims=Depends(identity)):
    access = crm_access(claims, store_id, manage=True)
    tenant_owner(claims, access.tenant_id)
    with tenant_session(access, write=True) as db:
        lock_store(db, access)
        channel = get_channel(db, access, "meta")
        if not channel:
            raise HTTPException(409, "Vincule a conta Meta primeiro")
        channel.settings = {**channel.settings, **value.model_dump()}
        audit(
            db,
            access,
            "crm.meta_billing_configured",
            {"channel_id": channel.id, **value.model_dump()},
        )
    return {"ok": True}


def analytics_rows(payload, phone, lower, upper, currency):
    if payload.get("paging", {}).get("next"):
        return None
    results = []
    seen = set()
    for node in payload.get("data") or []:
        for point in node.get("data_points") or []:
            try:
                start, end = int(point["start"]), int(point["end"])
                if (
                    phone_number(point.get("phone_number")) != phone
                    or not lower <= start < end <= upper
                ):
                    return None
                category = point["pricing_category"]
                pricing_type = point["pricing_type"]
                identity_key = (start, end, category, pricing_type)
                if (
                    identity_key in seen
                    or (point.get("currency") or currency) != currency
                ):
                    return None
                seen.add(identity_key)
                cost = Decimal(str(point["cost"]))
                volume = point.get("volume")
                if (
                    not cost.is_finite()
                    or cost < 0
                    or (volume is not None and (type(volume) is not int or volume < 0))
                ):
                    return None
            except (TypeError, ValueError, KeyError, InvalidOperation):
                return None
            results.append(
                {
                    "start": start,
                    "end": end,
                    "category": category,
                    "type": pricing_type,
                    "cost": str(cost),
                    "volume": volume,
                    "currency": currency,
                }
            )
    return results


@router.post(STORE_PATH + "/usage/meta/reconcile")
def reconcile(
    store_id: str,
    period: str = Query(pattern=r"^20[0-9]{2}-(0[1-9]|1[0-2])$"),
    claims=Depends(identity),
):
    access = crm_access(claims, store_id, manage=True)
    tenant_owner(claims, access.tenant_id)
    first, following = month_bounds(period)
    with tenant_session(access, write=True) as db:
        lock_store(db, access)
        channel = get_channel(db, access, "meta")
        if channel_status(channel) != "connected":
            raise HTTPException(409, "Conecte o canal Meta")
        cfg = channel.settings
        phone = phone_number(cfg.get("display_phone"))
        if not (phone and cfg.get("billing_timezone") and cfg.get("billing_currency")):
            raise HTTPException(409, "Faltam número verificado, moeda ou fuso da conta")
        zone = ZoneInfo(cfg["billing_timezone"])
        lower = int(datetime.combine(first, time.min, zone).timestamp())
        upper = int(datetime.combine(following, time.min, zone).timestamp())
        if upper > now().timestamp():
            raise HTTPException(409, "Consulte um mês concluído")
        try:
            token = credentials(channel)["token"]
            account = graph(
                "GET", channel.account_id, token, {"fields": "currency,timezone_id"}
            )
            if account.get("currency") != cfg["billing_currency"]:
                raise HTTPException(409, "A Meta não confirmou a moeda configurada")
            remote = graph(
                "GET",
                f"{channel.account_id}/pricing_analytics",
                token,
                {
                    "start": lower,
                    "end": upper,
                    "granularity": "DAILY",
                    "phone_numbers": json.dumps([phone]),
                    "metric_types": json.dumps(["COST", "VOLUME"]),
                    "dimensions": json.dumps(
                        ["PHONE", "PRICING_CATEGORY", "PRICING_TYPE"]
                    ),
                },
            )
        except ProviderError as exc:
            raise provider_failure(exc) from None
        rows = analytics_rows(remote, phone, lower, upper, cfg["billing_currency"])
        if not rows:
            raise HTTPException(
                409,
                "A Meta não retornou uma série completa e identificável por telefone, moeda e período",
            )
        category = func.coalesce(
            func.nullif(Message.details["usage"]["category"].astext, ""), "unknown"
        )
        local_counts = dict(
            db.execute(
                select(category, func.count())
                .where(
                    Message.tenant_id == access.tenant_id,
                    Message.store_id == store_id,
                    Message.channel_id == channel.id,
                    Message.direction == "outbound",
                    Message.details["usage"]["period"].astext == period,
                )
                .group_by(category)
            ).all()
        )
        provider_counts = Counter()
        for row in rows:
            if row["volume"] is not None:
                provider_counts[row["category"].lower()] += row["volume"]
        result = {
            "channel_id": channel.id,
            "account_id": channel.account_id,
            "phone_id": channel.remote_id,
            "period": period,
            "as_of": now().isoformat(),
            "source": PRICE_ANALYTICS,
            "billing_owner": cfg.get("billing_owner", "unknown"),
            "rows": rows,
            "crm_delivery_counts": local_counts,
            "provider_volume_counts": dict(provider_counts),
        }
        save_record(db, access, "crm_meta_actual", f"{channel.id}:{period}", result)
        return result


@router.get("/api/v1/tenants/{tenant_id}/usage/meta")
def monthly(
    tenant_id: str,
    response: Response,
    period: str = Query(pattern=r"^20[0-9]{2}-(0[1-9]|1[0-2])$"),
    claims=Depends(identity),
):
    tenant_owner(claims, tenant_id)
    private(response)
    from .auth import Access

    first, following = month_bounds(period)
    lower = datetime.combine(first, time.min, timezone.utc) - timedelta(days=1)
    upper = datetime.combine(following, time.min, timezone.utc) + timedelta(days=1)
    with tenant_session(Access(tenant_id, "", claims["sub"], "owner", False)) as db:
        utc_month = datetime.combine(first, time.min, timezone.utc)
        utc_end = datetime.combine(following, time.min, timezone.utc)
        outbound = db.execute(
            select(
                Message.id,
                Message.remote_id,
                Message.channel_id,
                Message.created_at,
                Message.status,
                Message.details,
            )
            .where(
                Message.tenant_id == tenant_id,
                Message.direction == "outbound",
                Message.details["provider"].astext == "meta",
                ((Message.created_at >= lower) & (Message.created_at < upper))
                | (Message.details["usage"]["period"].astext == period)
                | (
                    Message.details["usage"]["confirmation_period_utc"].astext == period
                ),
            )
            .execution_options(yield_per=250)
        )
        groups = defaultdict(
            lambda: {
                "messages": 0,
                "priced": 0,
                "unpriced": 0,
                "estimate": Decimal(0),
                "fees": Decimal(0),
                "rate_sources": {},
                "pricing_sources": Counter(),
                "reasons": Counter(),
            }
        )
        attempts = Counter()
        pending_period = []
        for message in outbound:
            details = message.details
            usage = details.get("usage") or {}
            if utc_month <= message.created_at < utc_end:
                if details.get("provider_attempt") is False:
                    attempts["preflight_rejected"] += 1
                elif message.status in ("rejected", "failed", "uncertain"):
                    attempts[message.status] += 1
                elif (
                    message.status == "sending"
                    and now() - message.created_at > timedelta(seconds=40)
                ):
                    attempts["uncertain"] += 1
                else:
                    attempts["delivered" if usage else "pending"] += 1
            if not usage:
                continue
            if not usage.get("period"):
                confirmation = usage.get("confirmation_period_utc")
                if not confirmation and usage.get("delivered_at"):
                    confirmation = (
                        datetime.fromisoformat(usage["delivered_at"])
                        .astimezone(timezone.utc)
                        .strftime("%Y-%m")
                    )
                if confirmation == period:
                    pending_period.append(
                        {
                            "message_id": message.id,
                            "provider_message_id": message.remote_id,
                            "channel_id": message.channel_id,
                            "delivery_confirmed_at": usage.get("delivery_confirmed_at")
                            or usage.get("delivered_at"),
                            "delivery_earliest_at": usage.get("delivery_earliest_at"),
                            "delivery_evidence": usage.get(
                                "delivery_evidence", "delivered"
                            ),
                            "status": usage["status"],
                            "category": usage["category"],
                            "pricing_type": usage["pricing_type"],
                            "pricing_model": usage["pricing_model"],
                            "pricing_source": usage.get("pricing_source"),
                            "reasons": usage.get(
                                "reasons", ["missing_billing_timezone"]
                            ),
                        }
                    )
                if (
                    "missing_billing_timezone"
                    in usage.get("reasons", ["missing_billing_timezone"])
                    and utc_month <= message.created_at < utc_end
                ):
                    attempts["delivery_without_billing_timezone"] += 1
                continue
            if usage["period"] != period:
                continue
            category, currency, state = (
                usage["category"],
                usage["currency"],
                usage["status"],
            )
            key = (
                category or "unknown",
                currency or "unknown",
                state,
                details["billing_owner"],
            )
            group = groups[key]
            group["messages"] += 1
            group["pricing_sources"][usage.get("pricing_source") or "unknown"] += 1
            group["reasons"].update(usage.get("reasons", []))
            cost = usage.get("meta_estimate")
            if cost is not None:
                group["priced"] += 1
                group["estimate"] += Decimal(cost)
                rate = usage["rate"]
                group["rate_sources"][
                    (
                        rate["version"],
                        rate["market"],
                        rate["tier"],
                        rate["effective_on"],
                    )
                ] = rate
            elif state != "free":
                group["unpriced"] += 1
            if details.get("provider_fee") is not None and currency != "unknown":
                group["fees"] += Decimal(details["provider_fee"])
        actual = [
            row.data
            for row in db.scalars(
                select(Record).where(
                    Record.tenant_id == tenant_id,
                    Record.kind == "crm_meta_actual",
                    Record.data["period"].as_string() == period,
                )
            )
        ]
        return {
            "period": period,
            "attempts_utc": dict(attempts),
            "delivery_pending_period": sorted(
                pending_period, key=lambda item: item["message_id"]
            ),
            "delivery": [
                {
                    "category": key[0],
                    "currency": key[1],
                    "status": key[2],
                    "billing_owner": key[3],
                    **group,
                    "estimate": str(group["estimate"]) if group["priced"] else None,
                    "fees": str(group["fees"]) if group["fees"] else None,
                    "rate_sources": list(group["rate_sources"].values()),
                }
                for key, group in sorted(groups.items())
            ],
            "provider_totals": actual,
            "markup": None,
        }
