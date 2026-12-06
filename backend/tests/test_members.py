"""Role boundaries, Keycloak recovery and durable ERP roster reconciliation."""

import json
from contextlib import contextmanager
from types import SimpleNamespace

import httpx
import pytest
from fastapi import Header
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import members, worker
from app.auth import identity
from app.db import (
    Connection,
    Event,
    Membership,
    Record,
    Session,
    Store,
    Tenant,
    now,
)
from app.erp_models import SyncStream
from app.integrations.client import StreamUnavailable
from app.integrations.varejonline import USER_ROSTER
from app.main import app

client = TestClient(app)
store = "/api/v1/stores/team-a"
directory = store + "/members/erp-users"


@pytest.fixture(autouse=True)
def database(monkeypatch, recreated_schema):
    with Session.begin() as db:
        db.add_all([Tenant(id="org-a", name="A"), Tenant(id="org-b", name="B")])
        db.flush()
        for store_id, tenant in (
            ("team-a", "org-a"),
            ("team-a2", "org-a"),
            ("team-b", "org-b"),
        ):
            db.add(Store(id=store_id, name=store_id, slug=store_id, tenant_id=tenant))
        db.flush()
        for subject, tenant, site, role, permissions in (
            ("owner", "org-a", None, "owner", []),
            ("other-owner", "org-b", "team-b", "owner", []),
            ("delegate", "org-a", "team-a", "salesperson", ["members:write"]),
            ("employee", "org-a", "team-a", "salesperson", []),
            ("existing", "org-a", "team-a", "operations", []),
            ("existing", "org-a", "team-a2", "operations", []),
        ):
            db.add(
                Membership(
                    subject=subject,
                    tenant_id=tenant,
                    store_id=site,
                    name=subject,
                    role=role,
                    permissions=permissions,
                )
            )
        for connection_id, site, tenant, branch in (
            ("erp-a", "team-a", "org-a", "9"),
            ("erp-b", "team-b", "org-b", "22"),
        ):
            db.add(
                Connection(
                    id=connection_id,
                    tenant_id=tenant,
                    store_id=site,
                    branch_id=branch,
                    status="connected",
                    config={"resources": ["sellers"], "webhooks_enabled": False},
                )
            )
    monkeypatch.setattr(
        app,
        "dependency_overrides",
        {identity: lambda authorization=Header(): {"sub": authorization}},
    )
    monkeypatch.setenv("OIDC_MEMBERS_CLIENT_SECRET", "local-fixture")
    monkeypatch.setenv("OIDC_ISSUER", "http://identity.invalid/realms/franquiliza")
    monkeypatch.setenv("ERP_PAGE_SIZE", "2")


@pytest.fixture
def keycloak(monkeypatch):
    users = {
        "existing@example.com": {
            "id": "existing",
            "username": "existing",
            "email": "existing@example.com",
            "enabled": True,
            "emailVerified": True,
        },
        "unverified@example.com": {
            "id": "unverified",
            "email": "unverified@example.com",
            "enabled": True,
            "emailVerified": False,
        },
    }
    activity = {"creates": 0, "emails": [], "fail_mail": False, "users": users}

    def response(req):
        path = req.url.path
        if path.endswith("/token"):
            assert req.headers["authorization"].startswith("Basic ")
            return httpx.Response(200, json={"access_token": "synthetic-admin"})
        assert req.headers["authorization"] == "Bearer synthetic-admin"
        if req.method == "GET":
            assert req.url.params["exact"] == "true"
            user = users.get(req.url.params["email"])
            return httpx.Response(200, json=[user] if user else [])
        if req.method == "POST":
            values = json.loads(req.content)
            assert "credentials" not in values
            username = values["username"]
            if any(u.get("username") == username for u in users.values()):
                return httpx.Response(409)
            activity["creates"] += 1
            user = {**values, "id": "provisioned", "emailVerified": False}
            users[values.get("email", username)] = user
            return httpx.Response(201, headers={"Location": path + "/provisioned"})
        assert path.endswith("/execute-actions-email")
        assert json.loads(req.content) == ["VERIFY_EMAIL", "UPDATE_PASSWORD"]
        activity["emails"].append(path)
        return httpx.Response(500 if activity["fail_mail"] else 204)

    original = httpx.Client

    # Swap the client context used by this endpoint without changing TestClient.
    @contextmanager
    def directory_client(**kwargs):
        with original(transport=httpx.MockTransport(response), **kwargs) as mock:
            yield mock

    monkeypatch.setattr(members, "httpx", SimpleNamespace(Client=directory_client))
    return activity


def request(method, path, subject="owner", **kwargs):
    return client.request(method, path, headers={"Authorization": subject}, **kwargs)


def invite(email, *, subject="owner", site=store, role="salesperson", **values):
    return request(
        "POST",
        site + "/members",
        subject,
        json={
            "name": "Pessoa Teste",
            "email": email,
            "role": role,
            **values,
        },
    )


def enroll(*, actor="owner", **values):
    return request(
        "POST",
        directory + "/enroll",
        actor,
        json={"name": "Pessoa Teste", "role": "salesperson", **values},
    )


def test_account_enrollment_permissions_and_retries(keycloak):
    assert invite("valid@example.com", subject="employee").status_code == 403
    assert (
        invite("valid@example.com", subject="delegate", role="owner").status_code == 403
    )
    assert invite("valid@example.com", site="/api/v1/stores/team-b").status_code == 403
    assert (
        invite("valid@example.com", permissions=["platform-admin"]).status_code == 422
    )
    assert invite("not-an-email").status_code == 422
    assert keycloak["creates"] == 0
    assert invite("unverified@example.com").status_code == 409

    keycloak["fail_mail"] = True
    assert invite("valid@example.com", subject="delegate").status_code == 503
    assert not request("GET", "/api/v1/me", "provisioned").json()["stores"]
    keycloak["fail_mail"] = False
    assert invite("Valid@Example.com", subject="delegate").status_code == 200
    assert invite("valid@example.com", subject="delegate").status_code == 200
    assert keycloak["creates"] == 1 and len(keycloak["emails"]) == 2
    assert [
        s["id"] for s in request("GET", "/api/v1/me", "provisioned").json()["stores"]
    ] == ["team-a"]
    assert invite("valid@example.com", role="manager").status_code == 409
    assert (
        invite(
            "existing@example.com", role="operations", site="/api/v1/stores/team-a2"
        ).status_code
        == 200
    )
    assert len(keycloak["emails"]) == 2
    with Session() as db:
        events = db.scalars(
            select(Event).where(Event.kind == "membership.created")
        ).all()
        assert len(events) == 1
        assert "email" not in events[0].data


def test_roster_updates_linked_access_atomically_without_regrant_after_revoke(
    monkeypatch, keycloak
):
    assert request("POST", directory + "/erp-b/sync").status_code == 404
    assert request("POST", directory + "/erp-a/sync", "employee").status_code == 403
    assert request("POST", directory + "/erp-a/sync").status_code == 202

    def row(user_id, name, branches=(9,), active=True):
        return {
            "id": user_id,
            "ativo": active,
            "idsEntidadesPermitidas": list(branches),
            "login": "erp-existing",
            "terceiro": {"nome": name, "documento": "sensitive-document"},
        }

    pages = {
        0: [row(1, "ERP Existing")],
        2: [row(2, "Other Branch", (22,)), row(3, "Inactive", active=False)],
    }

    @contextmanager
    def provider(_):
        class Client:
            def fetch(self, resource, params):
                if resource.name == "sellers":
                    return []
                assert resource.path == "usuarios"
                assert params == {
                    "inicio": params["inicio"],
                    "quantidade": 2,
                    "entidades": "9",
                    "status": "ATIVO",
                }
                result = pages.get(params["inicio"], [])
                if isinstance(result, Exception):
                    raise result
                return result

        yield Client()

    def drain_roster():
        for _ in range(8):
            worker.tick(provider)
            result = request("GET", directory).json()[0]
            if result["status"] in ("completed", "failed"):
                return result
        raise AssertionError("roster did not finish")

    monkeypatch.setenv("ERP_PAGES_PER_JOB", "1")
    worker.tick(provider)
    assert request("GET", directory).json()[0]["users"] == []
    assert drain_roster()["users"] == [
        {
            "key": "erp-a:1",
            "external_id": "1",
            "name": "ERP Existing",
            "username": "erp-existing",
        }
    ]
    assert enroll(subject="existing", erp_user_key="erp-b:1").status_code == 404
    assert enroll(subject="existing", erp_user_key="erp-a:2").status_code == 409
    assert (
        enroll(subject="existing", role="owner", erp_user_key="erp-a:1").status_code
        == 422
    )
    assert enroll(subject="existing", erp_user_key="erp-a:1").status_code == 200
    assert enroll(subject="existing", erp_user_key="erp-a:1").status_code == 200
    assert enroll(subject="employee", erp_user_key="erp-a:1").status_code == 409
    assert keycloak["creates"] == 0 and not keycloak["emails"]
    member = next(
        item
        for item in request("GET", store + "/members").json()
        if item["subject"] == "existing"
    )
    assert (member["name"], member["erp_managed"], member["role"]) == (
        "ERP Existing",
        True,
        "operations",
    )

    pages.update({0: [row(4, "Partial roster")], 2: StreamUnavailable("http_403")})
    assert request("POST", directory + "/erp-a/sync").status_code == 202
    assert drain_roster()["has_error"]
    assert request("GET", store + "/products", "existing").status_code == 200
    assert request("GET", directory).json()[0]["users"] == []

    pages.update({0: [row(1, "Inactive", active=False)], 2: []})
    assert request("POST", directory + "/erp-a/sync").status_code == 202
    assert drain_roster()["users"] == []
    assert request("GET", store + "/products", "existing").status_code == 403
    people = request("GET", store + "/workforce/configuration").json()["people"]
    assert all(person["subject"] != "existing" for person in people)
    assert [
        s["id"] for s in request("GET", "/api/v1/me", "existing").json()["stores"]
    ] == ["team-a2"]

    # Advance the periodic worker schedule without a manual API request.
    pages[0] = [row(1, "Novo nome do ERP")]
    with Session.begin() as db:
        db.scalar(
            select(SyncStream).where(SyncStream.resource == USER_ROSTER)
        ).next_poll_at = now()
    worker.tick(provider)
    drain_roster()
    assert request("GET", store + "/products", "existing").status_code == 200
    assert any(
        m["name"] == "Novo nome do ERP"
        for m in request("GET", store + "/members").json()
    )
    assert request("DELETE", store + "/members/" + member["id"]).status_code == 200
    assert request("POST", directory + "/erp-a/sync").status_code == 202
    drain_roster()
    assert request("GET", store + "/products", "existing").status_code == 403
    with Session() as db:
        assert not any(
            "sensitive-document" in json.dumps(r.data)
            for r in db.scalars(select(Record))
        )
        assert (
            len(
                db.scalars(
                    select(Event).where(Event.kind == "membership.erp_linked")
                ).all()
            )
            == 1
        )


def test_erp_enrollment_uses_current_source_email_and_retries(monkeypatch, keycloak):
    with Session.begin() as db:
        db.get(Connection, "erp-a").config = {"resources": [USER_ROSTER]}
        db.add(
            SyncStream(
                tenant_id="org-a",
                store_id="team-a",
                connection_id="erp-a",
                resource=USER_ROSTER,
                status="completed",
                last_success_at=now(),
            )
        )
        db.add(
            Record(
                tenant_id="org-a",
                store_id="team-a",
                kind="erp_user",
                source_id="erp-a:6",
                data={"name": "Pessoa do ERP", "username": "pessoa-erp"},
            )
        )

    source_user = {
        "id": 6,
        "ativo": True,
        "idsEntidadesPermitidas": [9],
        "login": "pessoa-erp",
        "terceiro": {"id": 61, "nome": "Pessoa do ERP"},
    }
    party = {"id": 61, "emails": []}

    @contextmanager
    def provider(connection_id):
        assert connection_id == "erp-a"

        class Client:
            def fetch_one(self, resource, external_id):
                if resource.name == USER_ROSTER:
                    assert external_id == "6"
                    return source_user
                assert resource.name == "parties" and external_id == 61
                return party

        yield Client()

    monkeypatch.setattr(members, "VarejonlineClient", provider)
    fields = {"erp_user_key": "erp-a:6", "username": "pessoa-erp"}
    assert enroll(actor="employee", **fields).status_code == 403
    assert enroll(**fields, email="override@example.com").status_code == 422
    assert enroll(**fields).status_code == 409
    party["emails"] = ["pessoa@example.com", "another@example.com"]
    assert enroll(**fields).status_code == 409
    party["emails"] = ["existing@example.com"]
    assert enroll(**fields).status_code == 409
    party["emails"] = ["  Pessoa@Example.com  ", "pessoa@example.com"]
    source_user["idsEntidadesPermitidas"] = [22]
    assert enroll(**fields).status_code == 409
    source_user["idsEntidadesPermitidas"] = [9]
    assert keycloak["creates"] == 0 and not keycloak["emails"]

    keycloak["fail_mail"] = True
    assert enroll(**fields).status_code == 503
    assert not request("GET", "/api/v1/me", "provisioned").json()["stores"]
    keycloak["fail_mail"] = False
    assert enroll(**fields).status_code == 200
    assert enroll(**fields).status_code == 409
    assert keycloak["creates"] == 1 and len(keycloak["emails"]) == 2
    assert keycloak["users"]["pessoa@example.com"]["username"] == "pessoa-erp"
    assert [
        store["id"]
        for store in request("GET", "/api/v1/me", "provisioned").json()["stores"]
    ] == ["team-a"]
    with Session() as db:
        event = db.scalar(select(Event).where(Event.kind == "membership.erp_linked"))
        assert "pessoa@example.com" not in json.dumps(event.data)
