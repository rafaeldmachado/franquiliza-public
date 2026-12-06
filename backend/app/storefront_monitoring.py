"""Reconcile production storefront monitors independently of tenant provisioning."""

from dataclasses import dataclass
from datetime import timedelta
import logging
import os
from urllib.parse import quote

import httpx
from sqlalchemy import and_, case, cast, or_, select, text
from sqlalchemy.dialects.postgresql import JSONB, insert

from .db import Record, Session, Store, Tenant, engine, now

log = logging.getLogger(__name__)
INTERVAL = 60
MONITOR_INTERVAL = 300
MARKER = "data-fq-storefront-ready"
KIND = "storefront_monitor"
PROVIDER = "uptimerobot"
LOCK_KEY = 0x46515F555054494D


class MonitorError(Exception):
    def __init__(self, code, delay=INTERVAL):
        self.code = code
        self.delay = delay
        super().__init__(code)


@dataclass(frozen=True)
class MonitorTarget:
    tenant_id: str
    store_id: str
    slug: str
    enabled: bool
    state: dict


def next_target(origin):
    enabled = cast(Tenant.modules, JSONB).contains(["catalog"])
    desired_enabled = Record.data["desired_enabled"].as_boolean()
    had_error = Record.data["error"].as_string().is_not(None)
    url = origin + "/lojas/" + Store.slug
    clock = now()
    retry_cutoff = case(
        (had_error, clock - timedelta(seconds=INTERVAL)),
        else_=clock - timedelta(days=1),
    )
    with Session() as db:
        row = db.execute(
            select(Store.tenant_id, Store.id, Store.slug, enabled, Record.data)
            .join(Tenant, Store.tenant_id == Tenant.id)
            .outerjoin(
                Record,
                and_(
                    Record.tenant_id == Store.tenant_id,
                    Record.store_id == Store.id,
                    Record.kind == KIND,
                    Record.source_id == PROVIDER,
                ),
            )
            .where(
                or_(
                    enabled,
                    desired_enabled.is_(True),
                    had_error,
                ),
                or_(
                    desired_enabled.is_distinct_from(enabled),
                    Record.data["url"].as_string().is_distinct_from(url),
                    Record.updated_at <= retry_cutoff,
                ),
            )
            .order_by(Record.updated_at.asc().nulls_first(), Store.id)
            .limit(1)
        ).first()
    return MonitorTarget(*row[:4], row[4] or {}) if row else None


def save_state(target, url, state):
    row = insert(Record).values(
        tenant_id=target.tenant_id,
        store_id=target.store_id,
        kind=KIND,
        source_id=PROVIDER,
        data={**state, "url": url, "desired_enabled": target.enabled},
        updated_at=now(),
    )
    with Session.begin() as db:
        db.execute(
            row.on_conflict_do_update(
                index_elements=["tenant_id", "store_id", "kind", "source_id"],
                set_={"data": row.excluded.data, "updated_at": row.excluded.updated_at},
            )
        )


def provider_request(client, method, path, **kwargs):
    try:
        response = client.request(method, path, **kwargs)
    except httpx.RequestError as exc:
        raise MonitorError("provider_unreachable") from exc
    if not response.is_success:
        retry_after = response.headers.get("Retry-After", "")
        delay = max(INTERVAL, int(retry_after)) if retry_after.isdecimal() else INTERVAL
        raise MonitorError(f"provider_http_{response.status_code}", delay)
    try:
        result = response.json()
    except ValueError as exc:
        raise MonitorError("invalid_provider_response") from exc
    if not isinstance(result, dict):
        raise MonitorError("invalid_provider_response")
    return result


def monitor_id(monitor):
    value = monitor.get("id")
    if type(value) is not int or value <= 0:
        raise MonitorError("invalid_provider_response")
    return value


def same_url(actual, expected):
    return (
        isinstance(actual, str)
        and isinstance(expected, str)
        and actual.rstrip("/") == expected.rstrip("/")
    )


def lookup_monitor(client, url, state):
    saved_id = state.get("monitor_id")
    if type(saved_id) is int and saved_id > 0:
        try:
            monitor = provider_request(client, "GET", f"/monitors/{saved_id}")
        except MonitorError as exc:
            if exc.code != "provider_http_404":
                raise
        else:
            # Refuse to manage a monitor an operator reassigned to another URL.
            if monitor_id(monitor) != saved_id or not any(
                same_url(monitor.get("url"), expected)
                for expected in (url, state.get("monitor_url"))
            ):
                raise MonitorError("monitor_url_conflict")
            return monitor

    result = provider_request(
        client, "GET", "/monitors", params={"url": url, "limit": 200}
    )
    if result.get("nextLink"):
        raise MonitorError("incomplete_monitor_lookup")
    monitors = result.get("data")
    if not isinstance(monitors, list) or any(not isinstance(m, dict) for m in monitors):
        raise MonitorError("invalid_provider_response")
    matches = [m for m in monitors if same_url(m.get("url"), url)]
    if len(matches) > 1:
        raise MonitorError("duplicate_monitor_url")
    return matches[0] if matches else None


def apply_monitor(client, target, url, contact_id):
    monitor = lookup_monitor(client, url, target.state)
    keyword = {"keywordValue": MARKER, "keywordType": "ALERT_NOT_EXISTS"}
    contact = [{"alertContactId": contact_id, "threshold": 0, "recurrence": 0}]
    if monitor is None:
        if not target.enabled:
            return None, None
        monitor = provider_request(
            client,
            "POST",
            "/monitors",
            json={
                "type": "KEYWORD",
                "friendlyName": f"Franquiliza · Vitrine · {target.slug}",
                "url": url,
                "interval": MONITOR_INTERVAL,
                "timeout": 20,
                "keywordCaseType": "CaseSensitive",
                "assignedAlertContacts": contact,
                **keyword,
            },
        )
        log.info("Storefront monitor created store=%s", target.slug)
        return monitor_id(monitor), url

    if monitor.get("type") not in ("KEYWORD", "Keyword", 2):
        raise MonitorError("monitor_type_conflict")
    remote_id = monitor_id(monitor)
    path = f"/monitors/{remote_id}"
    paused = monitor.get("status") in ("PAUSED", 0)
    if not target.enabled:
        if not paused:
            provider_request(client, "POST", path + "/pause", json={})
        return remote_id, monitor["url"]

    changes = {}
    if monitor.get("url") != url:
        changes["url"] = url
    if monitor.get("keywordValue") != MARKER or monitor.get("keywordType") not in (
        "ALERT_NOT_EXISTS",
        2,
    ):
        changes.update(keyword)
    # Adoption preserves manual contacts and fills an empty contact list.
    if monitor.get("assignedAlertContacts") == []:
        changes["assignedAlertContacts"] = contact
    if changes:
        provider_request(client, "PATCH", path, json=changes)
    if paused:
        provider_request(client, "POST", path + "/start", json={})
    return remote_id, url


def reconcile_one(client, origin, contact_id):
    # Use a session advisory lock so the database transaction needn't stay open
    # while waiting for UptimeRobot. Competing workers skip this cycle.
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as guard:
        if not guard.scalar(
            text("SELECT pg_try_advisory_lock(:key)"), {"key": LOCK_KEY}
        ):
            return INTERVAL
        try:
            target = next_target(origin)
            if target is None:
                return INTERVAL
            url = f"{origin}/lojas/{quote(target.slug, safe='')}"
            try:
                remote_id, monitor_url = apply_monitor(client, target, url, contact_id)
            except MonitorError as exc:
                save_state(target, url, {**target.state, "error": exc.code})
                log.warning(
                    "Storefront monitor store=%s error=%s", target.slug, exc.code
                )
                return exc.delay
            save_state(
                target, url, {"monitor_id": remote_id, "monitor_url": monitor_url}
            )
            return INTERVAL
        finally:
            guard.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": LOCK_KEY})


def settings():
    if os.getenv("FQ_ENV") != "production":
        return None
    key = os.getenv("UPTIMEROBOT_API_KEY")
    origin = os.getenv("STOREFRONT_MONITOR_ORIGIN")
    contact = os.getenv("UPTIMEROBOT_ALERT_CONTACT_ID", "")
    if not key:
        return None
    if (
        not origin
        or not contact.isascii()
        or not contact.isdecimal()
        or int(contact) <= 0
    ):
        log.warning(
            "Storefront monitoring requires a public origin and an alert contact ID"
        )
        return None
    return key, origin, int(contact)


def run_monitoring(config, stop_event):
    key, origin, contact = config
    with httpx.Client(
        base_url="https://api.uptimerobot.com/v3",
        headers={"Authorization": f"Bearer {key}"},
        timeout=6,
    ) as client:
        while not stop_event.is_set():
            delay = INTERVAL
            try:
                delay = reconcile_one(client, origin, contact)
            except Exception as exc:
                log.warning(
                    "Storefront monitor reconciliation failed type=%s",
                    type(exc).__name__,
                )
            stop_event.wait(delay)
