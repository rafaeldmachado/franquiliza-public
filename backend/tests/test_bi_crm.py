# ruff: noqa: F811
"""Contact history, idempotency, revision conflicts and attribution boundaries."""

from datetime import datetime, timezone
from decimal import Decimal
from sqlalchemy import select
from test_bi import data, erp_environment, facts, request  # noqa: F401, F811
from test_operations import client, HEAD
from app.bi import engine
from app.db import Session, Event, Record, Membership
from app.integrations.mapping import stable_id

PATH = "/api/v1/stores/a/bi/customers/contacts"


def body(**changes):
    return dict(
        connection_id="conn-a",
        party_id=stable_id("conn-a", "parties", "7"),
        seller_id="9",
        at="2026-11-16T10:00:00-03:00",
        channel="whatsapp",
        outcome="no_response",
        next_action="Conferir retorno",
        note="",
        agreed=False,
        **changes,
    )


def post(payload, key="crm-contact-operation", path=PATH):
    return client.post(path, json=payload, headers={**HEAD, "Idempotency-Key": key})


def test_shared_contact_is_idempotent_and_revisions_preserve_original(facts):
    original = post(body())
    assert original.status_code == 200, original.text
    assert post(body()).json() == original.json()
    altered = body()
    altered["note"] = "Conteúdo diferente"
    assert post(altered).status_code == 409
    contact = original.json()
    correction = body(
        previous_event_id=contact["event_id"], reason="Corrigir classificação"
    )
    correction["outcome"] = "interested"
    path = PATH + "/" + contact["contact_id"] + "/revisions"
    changed = post(correction, "crm-correction-operation", path)
    assert changed.status_code == 200, changed.text
    assert post(correction, "crm-correction-stale", path).status_code == 409
    with Session() as db:
        old = db.get(Event, contact["event_id"])
        assert old.data["outcome"] == "no_response"
        assert db.query(Event).filter(Event.kind == "crm.contact").count() == 2
        state = db.scalar(select(Record).where(Record.kind == "crm_customer_state"))
        assert state.data["outcome"] == "interested"
    correction.update(
        previous_event_id=changed.json()["event_id"],
        void=True,
        reason="Registro duplicado",
    )
    assert post(correction, "crm-void-operation", path).status_code == 200
    history = client.get(
        "/api/v1/stores/a/bi/customers?start=2026-11-01&end=2026-11-18&customer_view=history",
        headers=HEAD,
    )
    assert history.status_code == 200, history.text
    assert history.json()["tables"][0]["rows"] == []
    audit = client.get(
        "/api/v1/stores/a/bi/customers?start=2026-11-01&end=2026-11-18&customer_view=history&include_revisions=true",
        headers=HEAD,
    )
    assert len(audit.json()["tables"][0]["rows"]) == 3


def test_opt_out_and_live_follow_up_override_cached_queue(facts):
    callback = body()
    callback.update(
        outcome="callback", next_at="2026-11-17T12:00:00-03:00", agreed=True
    )
    assert post(callback).status_code == 200
    agenda = client.get(
        "/api/v1/stores/a/bi/customers?start=2026-11-01&end=2026-11-18&customer_view=agenda",
        headers=HEAD,
    )
    assert agenda.status_code == 200, agenda.text
    row = agenda.json()["tables"][0]["rows"][0]
    assert row["agreed"] and row["next_action"] == "Conferir retorno"
    optout = body()
    optout.update(at="2026-11-17T13:00:00-03:00", outcome="opt_out")
    assert post(optout, "crm-opt-out-operation").status_code == 200
    assert post(body(), "crm-blocked-operation").status_code == 409
    restored = body()
    restored.update(
        at="2026-11-17T14:00:00-03:00",
        outcome="consent_restored",
        note="Cliente autorizou novamente",
    )
    assert post(restored, "crm-restore-operation").status_code == 200
    latest = body()
    latest["at"] = "2026-11-17T15:00:00-03:00"
    assert post(latest, "crm-after-restore-operation").status_code == 200


def test_crm_permissions_and_qualified_source_are_enforced(facts):
    wrong = body()
    wrong["party_id"] = stable_id("conn-b", "parties", "7")
    assert post(wrong).status_code == 404
    missingdate = body()
    missingdate["outcome"] = "callback"
    assert post(missingdate).status_code == 422
    naive = body()
    naive["at"] = "2026-11-16T10:00:00"
    assert post(naive).status_code == 422
    with Session.begin() as db:
        member = db.scalar(
            select(Membership).where(
                Membership.subject == "demo-owner", Membership.store_id == "a"
            )
        )
        member.role = "finance"
    assert post(body()).status_code == 403
    with Session.begin() as db:
        member = db.scalar(
            select(Membership).where(
                Membership.subject == "demo-owner", Membership.store_id == "a"
            )
        )
        member.role = "operations"
        member.permissions = ["bi_customers:read"]
    assert (
        client.get(
            "/api/v1/stores/a/bi/customers?start=2026-11-01&end=2026-11-18&customer_view=history",
            headers=HEAD,
        ).status_code
        == 403
    )


def contact(key, at, seller="9"):
    return dict(
        customer_id="7",
        contact_id=key,
        event_id=key,
        seller_id=seller,
        party_id="p",
        channel="phone",
        outcome="no_response",
        at=at,
        recorded_at=at,
        void=False,
    )


def test_latest_touch_wins_once_even_outside_reporting_window(facts):
    events = [
        contact("old", "2026-09-18T10:00:00-03:00"),
        contact("recent", "2026-11-16T10:00:00-03:00"),
        contact("same-day", "2026-11-17T10:00:00-03:00"),
    ]
    r = engine.dashboard(
        request(
            "customers",
            customer_view="results",
            live_events=events,
            reference_at=datetime(2026, 11, 18, 23, tzinfo=timezone.utc),
        )
    )
    metrics = {m["id"]: m["value"] for m in r["metrics"]}
    assert Decimal(metrics["associated-sales"]) == Decimal("160.02")
    sellers = next(t for t in r["tables"] if t["id"] == "contact-results-sellers")
    assert sum(row["orders"] for row in sellers["rows"]) == 2
    horizons = r["tables"][0]["rows"]
    assert all(row["mature"] == 0 and row["rate"] is None for row in horizons)
    # The later contact owns the sale even if it falls outside the chosen
    # contact-report date range; the older touch cannot claim it instead.
    older = engine.dashboard(
        request(
            "customers",
            start=datetime(2026, 11, 1).date(),
            end=datetime(2026, 11, 16).date(),
            customer_view="results",
            live_events=events,
            reference_at=datetime(2026, 11, 18, 23, tzinfo=timezone.utc),
        )
    )
    assert (
        next(m for m in older["metrics"] if m["id"] == "observed-buyers")["value"] == 0
    )


def test_mature_windows_exclude_incomplete_cohorts_and_later_same_day_touch(facts):
    r = engine.dashboard(
        request(
            "customers",
            start=datetime(2026, 10, 1).date(),
            end=datetime(2026, 10, 31).date(),
            customer_view="results",
            live_events=[contact("mature", "2026-10-18T11:00:00-03:00")],
            reference_at=datetime(2026, 11, 18, 23, tzinfo=timezone.utc),
        )
    )
    horizons = {row["days"]: row for row in r["tables"][0]["rows"]}
    assert horizons[30]["mature"] == 1 and horizons[30]["returned"] == 1
    assert Decimal(horizons[30]["rate"]) == 1
    assert horizons[60]["mature"] == 0 and horizons[60]["rate"] is None
    later = engine.dashboard(
        request(
            "customers",
            customer_view="results",
            live_events=[contact("after-purchase", "2026-11-17T11:00:00-03:00")],
            reference_at=datetime(2026, 11, 18, 23, tzinfo=timezone.utc),
        )
    )
    assert (
        next(m for m in later["metrics"] if m["id"] == "observed-buyers")["value"] == 0
    )
