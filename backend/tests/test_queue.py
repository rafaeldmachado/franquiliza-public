"""Store-floor queue flows against the scoped PostgreSQL records and event log."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import select
from test_operations import HEAD, client, data  # noqa: F401

from app import queue as queue_module
from app.auth import identity
from app.db import Event, Membership, Record, Session, Store, Tenant
from app.main import app

QUEUE = "/api/v1/stores/a/queue"
FLOOR = QUEUE + "/floor"


def login(monkeypatch=None, subject=None):
    if subject:
        with monkeypatch.context() as patch:
            patch.setitem(app.dependency_overrides, identity, lambda: {"sub": subject})
            response = client.post(FLOOR + "/session")
    else:
        response = client.post(FLOOR + "/session", headers=HEAD)
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "no-store"
    return {"Authorization": "Bearer " + response.json()["token"]}


def state(headers):
    response = client.get(FLOOR, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def action(
    headers,
    name,
    subject="seller",
    reason="",
    *,
    view=None,
    key=None,
    path=FLOOR,
    **details,
):
    current = view or state(headers)
    seller = next(
        person for person in current["roster"] if person["subject"] == subject
    )
    return client.post(
        path,
        headers={
            **headers,
            "Idempotency-Key": key or "test-key-" + name + "-" + subject,
        },
        json={
            "action": name,
            "subject": subject,
            "reason": reason,
            "day": current["day"],
            "expected_event_id": seller["last_event_id"],
            **details,
        },
    )


def history(**params):
    response = client.get(QUEUE + "/history", headers=HEAD, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_shared_session_visibly_tracks_actor_and_seller(monkeypatch):
    with Session.begin() as db:
        db.add(
            Membership(
                subject="operator",
                name="Operador",
                tenant_id="a",
                store_id="a",
                role="procurement",
            )
        )
        db.add(
            Membership(
                subject="seller", name="Regional", tenant_id="a", role="salesperson"
            )
        )

    assert client.get(FLOOR).status_code == 401
    assert client.post(FLOOR + "/session").status_code == 401
    assert (
        client.post(FLOOR.replace("/a/", "/b/") + "/session", headers=HEAD).status_code
        == 403
    )
    headers = login(monkeypatch, "operator")
    assert client.get(FLOOR.replace("/a/", "/b/"), headers=headers).status_code == 401
    assert client.get("/api/v1/me", headers=headers).status_code == 401
    assert (
        client.put(
            QUEUE + "/config", json={"reset_hour": 4}, headers=headers
        ).status_code
        == 401
    )
    assert client.get(QUEUE + "/history", headers=headers).status_code == 401
    assert client.get(FLOOR, headers=HEAD).status_code == 401
    view = state(headers)
    assert view["operator"] == "Operador"
    assert {(p["subject"], p["name"]) for p in view["roster"]} == {
        ("seller", "Seller"),
        ("demo-owner", "Owner"),
    }
    assert action(headers, "checkin", view=view).status_code == 200
    assert action(headers, "checkin", view=view).status_code == 200
    assert action(headers, "checkin", "demo-owner").status_code == 200
    initial = state(headers)
    assert action(headers, "sale", "demo-owner").status_code == 409
    sale = action(headers, "sale", view=initial)
    assert sale.status_code == 200
    assert (
        action(headers, "sale", view=initial, key="new-stale-sale").status_code == 409
    )
    assert [p["subject"] for p in state(headers)["people"]] == ["demo-owner", "seller"]
    assert action(headers, "lost", "demo-owner", "   ").status_code == 422
    lost = action(headers, "lost", "demo-owner", "Sem tamanho")
    assert lost.status_code == 200
    assert state(headers)["undo"]["id"] == lost.json()["event_id"]
    for step in ("pause", "resume", "checkout"):
        assert action(headers, step).status_code == 200

    def revert(event_id, key):
        return client.post(
            FLOOR + "/revert",
            headers={**headers, "Idempotency-Key": key},
            json={"event_id": event_id, "reason": "Registro incorreto"},
        )

    assert revert(sale.json()["event_id"], "old-revert").status_code == 409
    checkout = state(headers)["undo"]["id"]
    undone = revert(checkout, "undo-checkout")
    assert undone.status_code == 200
    assert revert(checkout, "undo-checkout").json() == undone.json()
    assert revert(checkout, "second-undo").status_code == 409
    assert state(headers)["people"][0]["subject"] == "seller"
    assert state(headers)["undo"] is None
    assert client.delete(FLOOR + "/session", headers=headers).status_code == 200
    assert client.get(FLOOR, headers=headers).status_code == 401

    events = history()["events"]
    assert [e["action"] for e in events] == [
        "logout",
        "revert",
        "checkout",
        "resume",
        "pause",
        "lost",
        "sale",
        "checkin",
        "checkin",
        "login",
    ]
    assert {e["data"]["actor_name"] for e in events} == {"Operador"}
    assert len({e["data"]["session_id"] for e in events}) == 1
    assert events[1]["data"]["reverts_event_id"] == checkout
    assert events[1]["subject"] == "seller"
    assert events[1]["data"]["before"]["status"] == "out"
    assert events[1]["data"]["after"]["status"] == "waiting"
    assert events[5]["data"]["reason"] == "Sem tamanho"
    assert "Bearer" not in str(events) and headers["Authorization"][7:] not in str(
        events
    )
    metrics = client.get(QUEUE + "/metrics", headers=HEAD).json()
    assert metrics["total"] == 2 and metrics["successes"] == 1
    assert {reason["label"] for reason in metrics["reasons"]} == {
        "Venda",
        "Sem venda (histórico)",
    }


def test_configuration_is_versioned_and_rotates_according_to_store_policy(monkeypatch):
    monkeypatch.setattr(
        queue_module, "now", lambda: datetime(2026, 11, 19, 18, tzinfo=timezone.utc)
    )
    headers = login()
    assert action(headers, "checkin", view=state(headers)).status_code == 200
    assert action(headers, "checkin", "demo-owner").status_code == 200

    before = client.get(QUEUE + "/config", headers=HEAD).json()
    change = {
        "sale_behavior": "keep_position",
        "pause_behavior": "move_end",
        "version": before["version"],
    }
    assert client.put(QUEUE + "/config", headers=HEAD, json=change).status_code == 200
    assert client.put(QUEUE + "/config", headers=HEAD, json=change).status_code == 200
    assert (
        client.put(
            QUEUE + "/config", headers=HEAD, json={"version": 0, "reset_hour": 1}
        ).status_code
        == 409
    )
    event = history()["events"][0]
    assert event["action"] == "config"
    assert event["data"]["before"] == before
    assert event["data"]["after"]["sale_behavior"] == "keep_position"
    assert event["data"]["after"]["version"] == 1

    assert action(headers, "sale").status_code == 200
    assert state(headers)["people"][0]["subject"] == "seller"
    assert action(headers, "pause").status_code == 200
    assert action(headers, "resume").status_code == 200
    assert state(headers)["people"][0]["subject"] == "demo-owner"

    monkeypatch.setattr(
        queue_module, "now", lambda: datetime(2026, 11, 20, 6, tzinfo=timezone.utc)
    )
    assert state(headers)["people"] == []
    assert state(headers)["undo"] is None
    events = history()["events"]
    assert [e["action"] for e in events].count("reset") == 1
    assert [e["action"] for e in events].count("config") == 1
    assert {p["subject"] for p in events[0]["data"]["affected"]} == {
        "demo-owner",
        "seller",
    }


def test_floor_rechecks_membership_entitlement_and_expiration(monkeypatch):
    now = datetime(2026, 11, 19, 12, tzinfo=timezone.utc)
    monkeypatch.setattr(queue_module, "now", lambda: now)
    seller_session = login(monkeypatch, "seller")
    session = login()
    with Session.begin() as db:
        record = db.scalar(
            select(Record).where(Record.kind == queue_module.FLOOR_SESSION)
        )
        assert len(record.source_id) == 64 and "floor." not in str(record.data)
        db.delete(db.scalar(select(Membership).where(Membership.subject == "seller")))
    assert client.get(FLOOR, headers=seller_session).status_code == 403
    assert {p["subject"] for p in state(session)["roster"]} == {"demo-owner"}
    with Session.begin() as db:
        db.get(Tenant, "a").modules = ["shifts"]
    assert client.get(FLOOR, headers=session).status_code == 403
    assert client.post(FLOOR + "/session", headers=HEAD).status_code == 403
    with Session.begin() as db:
        db.get(Tenant, "a").modules = ["queue"]
    monkeypatch.setattr(queue_module, "now", lambda: now + timedelta(hours=16))
    assert client.get(FLOOR, headers=session).status_code == 401


def test_two_terminals_cannot_register_the_same_turn_twice():
    one, two = login(), login()
    assert action(one, "checkin").status_code == 200
    view = state(one)
    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(
            workers.map(
                lambda headers: action(headers, "sale", view=view).status_code,
                (one, two),
            )
        )
    assert sorted(results) == [200, 409]
    assert [e["action"] for e in history()["events"]].count("sale") == 1


def test_history_cursor_is_store_scoped():
    with Session.begin() as db:
        db.add(Store(id="other", tenant_id="a", name="Other", slug="other"))
        db.flush()
        db.add(
            Event(
                id="other-login",
                store_id="other",
                tenant_id="a",
                kind="queue.login",
                subject="demo-owner",
                data={},
            )
        )
        for n in range(27):
            db.add(
                Event(
                    store_id="a",
                    tenant_id="a",
                    kind="queue.login",
                    subject=f"actor-{n}",
                    data={},
                )
            )
    first = history()
    second = history(cursor=first["next_cursor"])
    assert len(first["events"]) == 25 and len(second["events"]) == 2
    assert second["next_cursor"] is None
    assert not {e["id"] for e in first["events"]} & {e["id"] for e in second["events"]}
    assert (
        client.get(
            QUEUE + "/history", headers=HEAD, params={"cursor": "other-login"}
        ).status_code
        == 422
    )


def test_no_sale_reasons_and_floor_switch_are_store_settings():
    config = client.get(QUEUE + "/config", headers=HEAD).json()
    assert config["lost_reasons"][0] == "Só olhando"
    assert config["floor_enabled"] and not config["in_attendance_terminal"]
    headers = login()
    assert state(headers)["lost_reasons"] == config["lost_reasons"]
    change = {"lost_reasons": [" Preço ", "Preço", "Sem tamanho"]}
    assert client.put(QUEUE + "/config", headers=HEAD, json=change).status_code == 200
    assert state(headers)["lost_reasons"] == ["Preço", "Sem tamanho"]
    assert {r["label"] for r in state(headers)["reasons"]} == {
        "Venda",
        "Preço",
        "Sem tamanho",
        "Outro motivo",
    }
    blank = {"lost_reasons": [" "]}
    assert client.put(QUEUE + "/config", headers=HEAD, json=blank).status_code == 422

    off = {"floor_enabled": False}
    assert client.put(QUEUE + "/config", headers=HEAD, json=off).status_code == 200
    assert client.get(FLOOR, headers=headers).status_code == 403
    assert client.post(FLOOR + "/session", headers=HEAD).status_code == 403
    assert client.get(QUEUE + "/board", headers=HEAD).status_code == 200


def test_configured_outcomes_rotate_validate_and_preserve_history(monkeypatch):
    config = client.get(QUEUE + "/config", headers=HEAD).json()
    sale = next(reason for reason in config["reasons"] if reason["id"] == "sale")
    reservation = {
        "id": "reservation",
        "label": "Reserva",
        "success": True,
        "note_mode": "optional",
        "rotation": "move_end",
    }
    size = {
        "id": "size",
        "label": "Sem tamanho",
        "success": False,
        "note_mode": "required",
        "rotation": "keep_position",
    }
    update = {
        "strategy": "fifo",
        "reasons": [sale, reservation, size],
        "version": config["version"],
    }

    for invalid in (
        [],
        [sale, {**reservation, "label": " venda "}],
        [sale, {**size, "id": "sale"}],
    ):
        assert (
            client.put(
                QUEUE + "/config", headers=HEAD, json={**update, "reasons": invalid}
            ).status_code
            == 422
        )
    assert client.put(QUEUE + "/config", headers=HEAD, json=update).status_code == 200
    headers = login()
    for subject in ("seller", "demo-owner"):
        assert action(headers, "checkin", subject).status_code == 200

    def record(
        reason_id, note="", *, subject="seller", view=None, version=None, key=None
    ):
        current = view or state(headers)
        return action(
            headers,
            "outcome",
            subject,
            view=current,
            key=key,
            reason_id=reason_id,
            note=note,
            config_version=current["config_version"] if version is None else version,
        )

    assert action(headers, "sale").status_code == 422
    assert record("does-not-exist").status_code == 422
    assert record("sale", "nota recusada").status_code == 422
    assert record("size", "  ").status_code == 422
    assert record("sale", version=0).status_code == 409
    assert record("size", "Modelo A, 42", subject="demo-owner").status_code == 409
    assert record("sale", key="fifo-sale").status_code == 200
    assert state(headers)["people"][0]["subject"] == "seller"

    before_reservation = state(headers)
    reserved = record(
        "reservation",
        "Observação privada",
        view=before_reservation,
        key="reservation-1",
    )
    assert reserved.status_code == 200
    assert state(headers)["people"][0]["subject"] == "demo-owner"
    assert (
        record(
            "size", "Modelo A, 42", subject="demo-owner", key="size-first"
        ).status_code
        == 200
    )
    assert state(headers)["people"][0]["subject"] == "demo-owner"
    assert (
        record(
            "size", "Modelo B, 44", subject="demo-owner", key="size-second"
        ).status_code
        == 200
    )
    target = state(headers)["undo"]
    assert target["label"] == "Sem tamanho"
    undone = client.post(
        FLOOR + "/revert",
        headers={**headers, "Idempotency-Key": "undo-size"},
        json={"event_id": target["id"], "reason": "Toque errado"},
    )
    assert undone.status_code == 200

    reclassified = {**reservation, "success": False, "label": "Pré-reserva"}
    assert (
        client.put(
            QUEUE + "/config",
            headers=HEAD,
            json={"strategy": "round_robin", "reasons": [sale, reclassified, size]},
        ).status_code
        == 200
    )
    assert (
        record(
            "reservation",
            "Observação privada",
            view=before_reservation,
            key="reservation-1",
        ).json()
        == reserved.json()
    )
    assert (
        record("sale", subject="demo-owner", key="round-robin-sale").status_code == 200
    )
    assert state(headers)["people"][0]["subject"] == "seller"
    assert record("reservation", key="reservation-2").status_code == 200

    metrics = client.get(QUEUE + "/metrics", headers=HEAD)
    assert metrics.status_code == 200, metrics.text
    assert metrics.json()["total"] == 5
    assert metrics.json()["successes"] == 3
    assert metrics.json()["reasons"] == [
        {"label": "Venda", "success": True, "count": 2},
        {"label": "Pré-reserva", "success": False, "count": 1},
        {"label": "Reserva", "success": True, "count": 1},
        {"label": "Sem tamanho", "success": False, "count": 1},
    ]
    assert "Observação privada" not in metrics.text
    assert client.get(QUEUE + "/metrics", headers=headers).status_code == 401
    assert (
        client.get(QUEUE.replace("/a/", "/b/") + "/metrics", headers=HEAD).status_code
        == 403
    )
    assert (
        client.get(
            QUEUE + "/metrics",
            headers=HEAD,
            params={
                "start": "2020-01-01",
                "end": "2020-01-01",
            },
        ).json()["total"]
        == 0
    )
    assert (
        client.get(
            QUEUE + "/metrics",
            headers=HEAD,
            params={
                "start": "2020-01-01",
                "end": "2021-12-31",
            },
        ).status_code
        == 422
    )

    with monkeypatch.context() as patch:
        patch.setitem(app.dependency_overrides, identity, lambda: {"sub": "seller"})
        own = client.get(QUEUE + "/metrics").json()
        assert own["total"] == 3 and own["successes"] == 2
        board = client.get(QUEUE + "/board").json()
        assert board["own_subject"] == "seller"
        assert [person["subject"] for person in board["roster"]] == ["seller"]
        assert (
            action(
                {}, "pause", "demo-owner", view=state(headers), path=QUEUE + "/board"
            ).status_code
            == 403
        )
        assert action({}, "pause", view=board, path=QUEUE + "/board").status_code == 200
        paused = client.get(QUEUE + "/board").json()
        assert (
            action({}, "checkout", view=paused, path=QUEUE + "/board").status_code
            == 200
        )

    with Session.begin() as db:
        db.get(Tenant, "a").modules = ["dashboard"]
    assert client.get(QUEUE + "/metrics", headers=HEAD).status_code == 403


def test_attendance_terminal_runs_the_queue_when_blended():
    terminal = "/api/v1/stores/a/workforce/kiosk"
    workforce = "/api/v1/stores/a/workforce"
    with TestClient(app, base_url="https://testserver") as tablet:
        enrollment = tablet.post(
            terminal + "/collectors", headers=HEAD, json={"name": "Caixa"}
        )
        collector = enrollment.json()["id"]
        assert tablet.get(terminal + "/roster").json()["queue"] is False
        assert tablet.get(terminal + "/queue").status_code == 403
        daily_path = terminal + "/queue/history"
        assert tablet.get(daily_path).status_code == 403
        blend = {"in_attendance_terminal": True}
        assert (
            client.put(QUEUE + "/config", headers=HEAD, json=blend).status_code == 200
        )
        assert tablet.get(terminal + "/roster").json()["queue"] is True
        assert client.get(terminal + "/queue", headers=HEAD).status_code == 401
        assert client.get(daily_path, headers=HEAD).status_code == 401

        view = tablet.get(terminal + "/queue").json()
        assert view["operator"] == "Caixa"
        seller = next(p for p in view["roster"] if p["subject"] == "seller")
        checkin = tablet.post(
            terminal + "/queue",
            headers={"Idempotency-Key": "terminal-checkin"},
            json={
                "action": "checkin",
                "subject": "seller",
                "day": view["day"],
                "expected_event_id": seller["last_event_id"],
            },
        )
        assert checkin.status_code == 200, checkin.text
        undo = tablet.get(terminal + "/queue").json()["undo"]
        revert = tablet.post(
            terminal + "/queue/revert",
            headers={"Idempotency-Key": "terminal-revert"},
            json={"event_id": undo["id"], "reason": "Toque errado"},
        )
        assert revert.status_code == 200, revert.text
        daily = tablet.get(daily_path)
        assert daily.status_code == 200, daily.text
        assert "no-store" in daily.headers["Cache-Control"]
        assert daily.json()["day"] == view["day"]
        assert [e["action"] for e in daily.json()["events"]] == ["revert", "checkin"]
        assert daily.json()["events"][0]["data"] == {
            "name": "Seller",
            "actor_name": "Caixa",
            "channel": "terminal",
            "reverts_action": "checkin",
        }
        assert collector not in daily.text and "Toque errado" not in daily.text

        policy = client.get(workforce + "/configuration", headers=HEAD).json()
        off = {**policy["policy"], "terminal_enabled": False}
        assert (
            client.put(workforce + "/configuration", headers=HEAD, json=off).status_code
            == 200
        )
        assert tablet.get(terminal + "/queue").status_code == 403
        assert tablet.get(daily_path).status_code == 403
        assert tablet.get(terminal + "/roster").status_code == 403
        assert client.get(workforce + "/station", headers=HEAD).status_code == 403
        kiosk_mark = client.post(
            workforce + "/marks",
            headers={**HEAD, "Idempotency-Key": "disabled-terminal"},
            json={"action": "punch", "channel": "kiosk"},
        )
        assert kiosk_mark.status_code == 403

    events = history()["events"]
    assert [e["action"] for e in events[:2]] == ["revert", "checkin"]
    assert {e["data"]["channel"] for e in events[:2]} == {"terminal"}
    assert {e["data"]["actor"] for e in events[:2]} == {collector}
    assert {e["data"]["actor_name"] for e in events[:2]} == {"Caixa"}


def test_shared_history_paginates_within_the_active_store_queue_day(monkeypatch):
    after_midnight = datetime(2026, 11, 20, 3, 30, tzinfo=timezone.utc)
    monkeypatch.setattr(queue_module, "now", lambda: after_midnight)
    headers = login()
    path = FLOOR + "/history"
    assert client.get(path, headers=HEAD).status_code == 401
    assert client.get(path.replace("/a/", "/b/"), headers=headers).status_code == 401
    assert action(headers, "checkin").status_code == 200
    day = state(headers)["day"]
    assert day == "2026-11-19"

    with Session.begin() as db:
        for i in range(27):
            db.add(
                Event(
                    id=f"outcome-{i}",
                    tenant_id="a",
                    store_id="a",
                    subject="seller",
                    kind="queue.outcome",
                    created_at=after_midnight + timedelta(seconds=i),
                    data={
                        "day": day,
                        "name": "Seller",
                        "actor": "private-actor-id",
                        "channel": "admin",
                        "outcome": {
                            "label": "Preço",
                            "success": False,
                            "rotation": "move_end",
                        },
                        "note": "Observação privada",
                    },
                )
            )
        for id, tenant, store, event_day, kind in (
            ("previous-day", "a", "a", "2026-11-18", "queue.checkin"),
            ("other-store", "b", "b", day, "queue.checkin"),
            ("configuration", "a", "a", day, "queue.config"),
        ):
            db.add(
                Event(
                    id=id,
                    tenant_id=tenant,
                    store_id=store,
                    subject="seller",
                    kind=kind,
                    created_at=after_midnight,
                    data={"day": event_day},
                )
            )

    response = client.get(path, headers=headers)
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "no-store"
    first = response.json()
    assert first["day"] == day and len(first["events"]) == 25
    cursor = {"cursor": first["next_cursor"]}
    second = client.get(path, headers=headers, params=cursor).json()
    events = first["events"] + second["events"]
    assert len({event["id"] for event in events}) == 28
    assert second["next_cursor"] is None
    assert {event["action"] for event in events} == {"outcome", "checkin"}
    outcome = next(event for event in events if event["action"] == "outcome")
    assert outcome["data"] == {
        "name": "Seller",
        "channel": "admin",
        "outcome": {"label": "Preço", "success": False},
    }
    assert "subject" not in outcome
    for invalid in ("previous-day", "other-store", "configuration"):
        assert (
            client.get(path, headers=headers, params={"cursor": invalid}).status_code
            == 422
        )

    monkeypatch.setattr(
        queue_module, "now", lambda: after_midnight + timedelta(hours=2)
    )
    reset = client.get(path, headers=headers).json()
    assert reset["day"] == "2026-11-20"
    assert [event["action"] for event in reset["events"]] == ["reset"]
    assert reset["events"][0]["data"]["affected"] == [{"name": "Seller"}]
    assert client.get(path, headers=headers, params=cursor).status_code == 422
