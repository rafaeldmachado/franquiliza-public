"""Store security, append-only attendance and scheduling calculations."""

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select

from app.auth import identity
from app.db import Event, Record, Session
from app.main import app
from app.workforce import brazil_weekly_reference
from app.workforce_attendance import calculate
from test_operations import client, data, HEAD, post  # noqa: F401

BASE = "/api/v1/stores/a/workforce"


def put(path, body):
    return client.put(BASE + path, headers=HEAD, json=body)


def get(path, **params):
    return client.get(BASE + path, headers=HEAD, params=params)


def send(path, body, key="workforce-test-key"):
    return client.post(BASE + path, headers={**HEAD, "Idempotency-Key": key}, json=body)


def test_personal_kiosk_captures_out_of_sequence_and_is_idempotent():
    app.dependency_overrides[identity] = lambda: {"sub": "seller", "name": "Seller"}
    try:
        assert get("/station").json()["subject"] == "seller"
        assert get("/configuration").status_code == 403
        assert (
            client.get(
                BASE.replace("/a/", "/b/") + "/station", headers=HEAD
            ).status_code
            == 403
        )
        first = send("/marks", {"action": "end", "channel": "kiosk"})
        assert first.status_code == 201, first.text
        retry = send("/marks", {"action": "end", "channel": "kiosk"})
        assert retry.json() == first.json()
        assert send("/marks", {"action": "return"}).status_code == 409
        assert (
            send(
                "/marks", {"action": "end", "subject": "demo-owner"}, "another-test-key"
            ).status_code
            == 422
        )
        second = send("/marks", {"action": "end"}, "another-test-key")
        assert second.json()["subject"] == "seller"
        assert get("/station").json()["last_mark"]["id"] == second.json()["id"]
        assert (
            send(
                "/adjustments",
                {
                    "operation": "ignore",
                    "event_id": first.json()["id"],
                    "reason": "Duplicado",
                },
            ).status_code
            == 403
        )
    finally:
        app.dependency_overrides.pop(identity, None)
    with Session() as db:
        marks = db.scalars(select(Event).where(Event.kind == "attendance.mark")).all()
        assert len(marks) == 2
        assert all(row.subject == row.data["actor"] == "seller" for row in marks)


def test_treated_hours_and_originals_are_separate_and_employee_scoped():
    day = datetime.now(timezone.utc) - timedelta(days=2)
    day = day.replace(hour=13, minute=0, second=0, microsecond=0)
    start, end = day, day + timedelta(hours=8)
    with Session.begin() as db:
        original = Event(
            tenant_id="a",
            store_id="a",
            subject="seller",
            kind="attendance.mark",
            data={"action": "start", "channel": "kiosk", "actor": "seller"},
            created_at=start,
        )
        end_row = Event(
            tenant_id="a",
            store_id="a",
            subject="seller",
            kind="attendance.end",
            data={},
            created_at=end,
        )
        db.add_all(
            [
                original,
                end_row,
                Event(
                    tenant_id="a",
                    store_id="a",
                    subject="demo-owner",
                    kind="attendance.start",
                    data={},
                    created_at=start,
                ),
            ]
        )
        db.flush()
        target = end_row.id
    reply = send(
        "/adjustments",
        {
            "operation": "replace",
            "event_id": target,
            "action": "end",
            "at": (end - timedelta(hours=1)).isoformat(),
            "reason": "Conferido com colaborador",
        },
    )
    assert reply.status_code == 201, reply.text
    assert (
        send(
            "/adjustments",
            {
                "operation": "replace",
                "event_id": target,
                "action": "end",
                "at": (end - timedelta(hours=2)).isoformat(),
                "reason": "Outro horário",
            },
        ).status_code
        == 409
    )
    app.dependency_overrides[identity] = lambda: {"sub": "seller", "name": "Seller"}
    try:
        report = get("/measurements", start=day.date(), end=day.date())
        assert report.status_code == 200, report.text
        body = report.json()
        assert body["people"] == [
            {
                "subject": "seller",
                "recorded_minutes": 420,
                "sequence_issues": 0,
                "open_intervals": 0,
                "planned_minutes": 0,
            }
        ]
        assert {r["subject"] for r in body["original_marks"]} == {"seller"}
        assert datetime.fromisoformat(body["original_marks"][0]["at"]) == end
        assert len(body["adjustments"]) == 1
        assert body["adjustments"][0]["subject"] == "seller"
    finally:
        app.dependency_overrides.pop(identity, None)
    with Session() as db:
        assert db.get(Event, target).created_at == end
    assert (
        send(
            "/adjustments",
            {"operation": "restore", "event_id": target, "reason": "Revisão final"},
            "restore-mark-001",
        ).status_code
        == 201
    )
    totals = {
        r["subject"]: r
        for r in get("/measurements", start=day.date(), end=day.date()).json()["people"]
    }
    assert totals["seller"]["recorded_minutes"] == 480


def test_coverage_counts_breaks_and_scenario_is_read_only():
    day = "2026-11-23"
    opening = {"start": "09:00", "end": "17:00", "minimum": 1}
    assert put("/configuration", {"weekly": {"0": opening}}).status_code == 200
    assert put("/configuration", {"version": 0}).status_code == 409
    planned = post(
        "shifts",
        {
            "subject": "seller",
            "start": day + "T12:00:00Z",
            "end": day + "T20:00:00Z",
            "break_start": day + "T15:00:00Z",
            "break_minutes": 60,
            "published": True,
        },
    )
    assert planned.status_code == 200, planned.text
    response = get("/planning", start=day, end=day)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["scenario"]["planned_minutes"] == 420
    assert result["scenario"]["gap_minutes"] == 60
    assert result["suggestions"][0]["subject"] == "demo-owner"
    scenario = send(
        "/scenarios",
        {
            "start": day,
            "end": day,
            "remove_shift_ids": [planned.json()["id"]],
            "policy": {"exceptions": {day: None}},
        },
    )
    assert scenario.status_code == 200, scenario.text
    assert scenario.json()["baseline"]["missing_staff_minutes"] == 60
    assert scenario.json()["scenario"]["gap_minutes"] == 0
    assert len(client.get("/api/v1/stores/a/shifts", headers=HEAD).json()) == 1
    assert get("/planning", start=day, end=day).json()["scenario"]["gap_minutes"] == 60


def test_absence_employment_and_swap_respect_current_versions():
    future = datetime.now(timezone.utc).date() + timedelta(days=7)
    first_day = future.isoformat()
    second_day = (future + timedelta(days=1)).isoformat()
    assert (
        put(
            "/people/seller", {"periods": [{"start": first_day, "end": second_day}]}
        ).status_code
        == 200
    )
    absent = send(
        "/absences",
        {
            "subject": "seller",
            "start": second_day,
            "end": second_day,
            "category": "vacation",
        },
    )
    assert absent.status_code == 201, absent.text

    def shift(subject, day):
        return post(
            "shifts",
            {
                "subject": subject,
                "start": day + "T12:00:00Z",
                "end": day + "T16:00:00Z",
                "break_minutes": 0,
            },
        )

    assert shift("seller", second_day).status_code == 409
    assert shift("seller", (future + timedelta(days=2)).isoformat()).status_code == 409
    first = shift("seller", first_day).json()
    second = shift("demo-owner", second_day).json()
    body = {
        "first_id": first["id"],
        "second_id": second["id"],
        "first_version": 1,
        "second_version": 1,
        "reason": "Acordo da equipe",
    }
    assert send("/swaps", body).status_code == 409
    assert (
        client.delete(
            BASE + "/absences/" + absent.json()["id"],
            params={"version": 1},
            headers=HEAD,
        ).status_code
        == 200
    )
    swapped = send("/swaps", body)
    assert swapped.status_code == 200, swapped.text
    assert [row["subject"] for row in swapped.json()["shifts"]] == [
        "demo-owner",
        "seller",
    ]
    assert send("/swaps", body).status_code == 409
    with Session() as db:
        assert db.get(Record, first["id"]).data["version"] == 2
        assert (
            db.scalar(select(Event).where(Event.kind == "shift.swapped")).data["reason"]
            == "Acordo da equipe"
        )


def test_ec141_reference_switches_in_transition_weeks():
    assert brazil_weekly_reference(date(2026, 12, 7)) == (2640, 1)
    assert brazil_weekly_reference(date(2026, 12, 14)) == (2520, 2)
    assert brazil_weekly_reference(date(2027, 12, 13)) == (2400, 2)


def test_midnight_and_open_marks_only_count_verified_segments():
    lower = datetime(2026, 11, 20, 3, tzinfo=timezone.utc)

    def mark(action, delta):
        return {
            "subject": "seller",
            "at": lower + timedelta(hours=delta),
            "action": action,
        }

    report = calculate(
        [mark("start", -2), mark("break", 1), mark("return", 2)],
        lower,
        lower + timedelta(days=1),
    )
    assert report["seller"] == {
        "recorded_minutes": 60,
        "sequence_issues": 0,
        "open_intervals": 1,
    }


def test_manager_inclusion_can_be_reversed_without_losing_historical_event():
    now = datetime.now(timezone.utc)
    day = (now - timedelta(days=2)).replace(hour=13, minute=0, second=0, microsecond=0)
    first = send(
        "/adjustments",
        {
            "operation": "add",
            "subject": "seller",
            "action": "start",
            "at": day.isoformat(),
            "reason": "Entrada informada",
        },
        "manual-entry-01",
    )
    assert first.status_code == 201, first.text
    last = send(
        "/adjustments",
        {
            "operation": "add",
            "subject": "seller",
            "action": "end",
            "at": (day + timedelta(hours=2)).isoformat(),
            "reason": "Saída informada",
        },
        "manual-entry-02",
    )
    assert last.status_code == 201, last.text
    assert (
        get("/measurements", start=day.date(), end=day.date()).json()["people"][0][
            "recorded_minutes"
        ]
        == 120
    )
    reply = send(
        "/adjustments",
        {
            "operation": "ignore",
            "event_id": last.json()["id"],
            "reason": "Horário duplicado",
        },
        "manual-entry-03",
    )
    assert reply.status_code == 201, reply.text
    report = get("/measurements", start=day.date(), end=day.date()).json()
    assert (
        report["people"][0]["recorded_minutes"] == 0
        and report["people"][0]["open_intervals"] == 1
    )
    assert report["original_marks"] == [] and len(report["adjustments"]) == 3
    with Session() as db:
        assert db.get(Event, last.json()["id"]).data["operation"] == "add"


def test_paired_kiosk_scopes_credentials_and_saves_one_neutral_mark(monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setenv("INTERNAL_API_KEY", "isolated-kiosk-test-only")
    other = BASE.replace("/a/", "/b/") + "/kiosk"
    path = BASE + "/kiosk"
    with TestClient(app, base_url="https://testserver") as tablet:
        assert tablet.get(path + "/roster").status_code == 401
        enrollment = tablet.post(
            path + "/collectors", headers=HEAD, json={"name": "Caixa"}
        )
        assert enrollment.status_code == 201
        collector_id = enrollment.json()["id"]
        assert "HttpOnly" in enrollment.headers["set-cookie"]
        assert "Secure" in enrollment.headers["set-cookie"]
        assert tablet.get(other + "/roster").status_code == 401
        assert tablet.get(path + "/roster").json()["people"] == [
            {"subject": "demo-owner", "name": "Owner", "pin_ready": False},
            {"subject": "seller", "name": "Seller", "pin_ready": False},
        ]
        app.dependency_overrides[identity] = lambda: {"sub": "seller", "name": "Seller"}
        try:
            result = tablet.put(path + "/pin", headers=HEAD, json={})
            assert result.status_code == 200
            pin = result.json()["generated_pin"]
            assert len(pin) == 6 and pin.isascii() and pin.isdigit()
            assert tablet.get(path + "/pin", headers=HEAD).json() == {
                "configured": True
            }
            assert tablet.get(path + "/collectors", headers=HEAD).status_code == 403
        finally:
            app.dependency_overrides.pop(identity, None)
        body = {"subject": "seller", "pin": pin}
        headers = {"Idempotency-Key": "terminal-test-key"}
        first = tablet.post(path + "/punch", headers=headers, json=body)
        assert first.status_code == 201, first.text
        assert first.json()["action"] == "punch"
        assert (
            tablet.post(path + "/punch", headers=headers, json=body).json()
            == first.json()
        )
        wrong = {"subject": "seller", "pin": "857902" if pin != "857902" else "390581"}
        for _ in range(6):
            assert (
                tablet.post(path + "/punch", headers=headers, json=wrong).status_code
                == 401
            )
        assert (
            tablet.post(path + "/punch", headers=headers, json=wrong).status_code == 429
        )
        assert (
            tablet.delete(
                path + "/collectors/" + collector_id, headers=HEAD
            ).status_code
            == 200
        )
        assert tablet.get(path + "/roster").status_code == 401
    with Session() as db:
        marks = db.scalars(select(Event).where(Event.kind == "attendance.mark")).all()
        assert len(marks) == 1 and marks[0].data["collector_id"] == collector_id
        assert marks[0].data == {
            "actor": "seller",
            "action": "punch",
            "collector_id": collector_id,
            "channel": "kiosk",
        }
        secret = db.scalar(select(Record).where(Record.kind == "attendance.pin"))
        assert pin not in secret.data.values()


def test_neutral_marks_are_paired_in_treatment_without_changing_originals():
    first = datetime(2026, 12, 1, 9, tzinfo=timezone.utc)
    marks = [
        {"subject": "seller", "at": first + timedelta(hours=offset), "action": "punch"}
        for offset in (0, 4, 6, 24)
    ]
    result = calculate(marks, first, first + timedelta(days=2))["seller"]
    assert result == {
        "recorded_minutes": 240,
        "sequence_issues": 0,
        "open_intervals": 2,
    }
    assert all(mark["action"] == "punch" for mark in marks)
