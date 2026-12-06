"""OAuth-first setup, account discovery and immutable store binding."""

from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from sqlalchemy import func, select
from test_operations import client, data, HEAD  # noqa: F401
from test_erp import erp_environment  # noqa: F401
from app.db import Connection, Job, OAuthState, Session, Tenant
from app.erp_models import SyncStream
from app.integrations import onboarding as ob, oauth
from app.integrations.client import StreamUnavailable
from app.worker import schedule

BASE = "/api/v1/stores/a"
CALLBACK = "https://app.franquiliza.com.br/api/v1/oauth/varejonline/callback"


@pytest.fixture
def grant(monkeypatch):
    monkeypatch.setenv("VAREJONLINE_REDIRECT_URI", CALLBACK)
    original = httpx.Client
    requests = []

    def exchange(request):
        requests.append(request)
        if request.url.path.endswith("/oauth/token"):
            assert parse_qs(request.content.decode())["redirect_uri"] == [CALLBACK]
            return httpx.Response(
                200,
                json={
                    "access_token": "grant-access",
                    "refresh_token": "grant-refresh",
                    "expires_in": 1800,
                    "cnpj_empresa": "company-a",
                },
            )
        return httpx.Response(
            200, json={"id": 1, "nome": "Loja existente", "ativa": True}
        )

    monkeypatch.setattr(oauth, "acquire_rate_slot", lambda: None)
    monkeypatch.setattr(
        oauth.httpx,
        "Client",
        lambda **kwargs: original(transport=httpx.MockTransport(exchange), **kwargs),
    )
    return requests


def start():
    response = client.post(BASE + "/integrations/varejonline/authorize", headers=HEAD)
    assert response.status_code == 200, response.text
    value = response.json()
    return (
        value["connection_id"],
        parse_qs(urlsplit(value["url"]).query)["state"][0],
        value["url"],
    )


def approve(state):
    response = client.get(
        "/api/v1/oauth/varejonline/callback",
        params={"code": "test-code", "state": state},
        follow_redirects=False,
    )
    assert response.status_code == 303, response.text
    return response


class BranchClient:
    def __init__(self, connection_id):
        self.connection_id = connection_id

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def fetch(self, resource, params):
        assert resource.name == "branches" and params["status"] == "ATIVO"
        return (
            [
                {"id": 7, "nome": "Loja Centro", "ativa": True},
                {"id": 8, "nome": "Inativa", "ativa": False},
                {"id": 9, "nome": "Excluída", "ativa": True, "excluida": True},
            ]
            if params["inicio"] == 0
            else []
        )

    def fetch_one(self, resource, external_id):
        if external_id == "999":
            raise StreamUnavailable("http_403")
        return {
            "id": int(external_id),
            "nome": "Loja Centro",
            "ativa": external_id != "8",
            "excluida": False,
        }


def test_oauth_starts_without_store_identifier_and_waits_for_source_selection(
    grant, monkeypatch
):
    id, state, url = start()
    assert state.startswith("vo.") and len(state) > 40
    assert urlsplit(url).hostname == "integrador.varejonline.com.br"
    assert parse_qs(urlsplit(url).query)["redirect_uri"] == [CALLBACK]
    with Session() as db:
        row = db.get(Connection, id)
        assert (
            row.branch_id == ""
            and row.status == "awaiting_authorization"
            and not row.credentials
        )
    response = approve(state)
    target = urlsplit(response.headers["location"])
    assert target.path == "/integracoes"
    assert parse_qs(target.query) == {
        "store_id": ["a"],
        "connection_id": [id],
        "oauth": ["authorized"],
    }
    assert (
        len(grant) == 1
    )  # no preselected branch or full company backfill during callback
    with Session.begin() as db:
        row = db.get(Connection, id)
        assert row.status == "branch_selection_required" and row.credentials
    schedule()
    with Session() as db:
        assert (
            db.scalar(
                select(func.count())
                .select_from(SyncStream)
                .where(SyncStream.connection_id == id)
            )
            == 0
        )
        assert (
            db.scalar(
                select(func.count()).select_from(Job).where(Job.connection_id == id)
            )
            == 0
        )
    monkeypatch.setattr(ob, "VarejonlineClient", BranchClient)
    result = client.get(BASE + f"/connections/{id}/branches", headers=HEAD)
    assert result.json() == {
        "items": [{"id": "7", "name": "Loja Centro"}],
        "next_offset": 100,
    }
    assert (
        client.get(
            BASE + f"/connections/{id}/branches?offset=100", headers=HEAD
        ).json()["next_offset"]
        is None
    )
    response = client.post(
        BASE + f"/connections/{id}/branch", json={"branch_id": "7"}, headers=HEAD
    )
    assert response.status_code == 200, response.text
    with Session.begin() as db:
        row = db.get(Connection, id)
        assert row.branch_id == "7" and row.status == "connected"
        assert row.config["source"]["branch_name"] == "Loja Centro"
    schedule()
    with Session() as db:
        assert (
            db.scalar(
                select(func.count()).select_from(Job).where(Job.connection_id == id)
            )
            > 0
        )
    # Existing data/branch scope cannot be retargeted by posting another identifier.
    assert (
        client.post(
            BASE + f"/connections/{id}/branch", json={"branch_id": "8"}, headers=HEAD
        ).status_code
        == 409
    )
    assert (
        client.delete(BASE + f"/connections/{id}/onboarding", headers=HEAD).status_code
        == 409
    )
    assert (
        client.get(BASE + "/connections", headers=HEAD).json()[-1].get("credentials")
        is None
    )


def test_setup_is_scoped_and_cannot_select_before_authorization(grant, monkeypatch):
    id, state, _ = start()
    monkeypatch.setattr(ob, "VarejonlineClient", BranchClient)
    assert (
        client.get(BASE + f"/connections/{id}/branches", headers=HEAD).status_code
        == 409
    )
    assert (
        client.get(
            f"/api/v1/stores/b/connections/{id}/branches", headers=HEAD
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/stores/b/integrations/varejonline/authorize", headers=HEAD
        ).status_code
        == 403
    )
    assert client.get(BASE + "/integrations").status_code == 401
    approve(state)
    assert (
        client.post(
            BASE + f"/connections/{id}/branch", json={"branch_id": "999"}, headers=HEAD
        ).status_code
        == 502
    )
    assert (
        client.post(
            BASE + f"/connections/{id}/branch", json={"branch_id": "8"}, headers=HEAD
        ).status_code
        == 422
    )
    with Session() as db:
        assert db.get(Connection, id).branch_id == ""


def test_cancel_is_one_use_and_restarting_invalidates_previous_nonce(grant):
    id, first, _ = start()
    same, second, _ = start()
    assert id == same and first != second
    assert (
        client.get(
            "/api/v1/oauth/varejonline/callback",
            params={"state": first, "code": "stale"},
        ).status_code
        == 400
    )
    response = client.get(
        "/api/v1/oauth/varejonline/callback",
        params={"state": second, "error": "access_denied"},
        follow_redirects=False,
    )
    assert (
        response.status_code == 303 and "oauth=canceled" in response.headers["location"]
    )
    with Session() as db:
        assert db.get(OAuthState, second) is None
        assert db.get(Connection, id).status == "disconnected"
    assert not grant
    assert (
        client.get(
            "/api/v1/oauth/varejonline/callback",
            params={"state": second, "error": "access_denied"},
        ).status_code
        == 400
    )


def test_provisional_grant_can_be_discarded_without_changing_bound_connections(grant):
    id, state, _ = start()
    approve(state)
    assert (
        client.delete(BASE + f"/connections/{id}/onboarding", headers=HEAD).status_code
        == 200
    )
    with Session() as db:
        assert db.get(Connection, id).credentials == ""
        assert db.get(Connection, id).status == "disconnected"
        assert db.get(Connection, "conn-a").branch_id == "1"
    assert (
        client.delete(BASE + "/connections/conn-a/onboarding", headers=HEAD).status_code
        == 409
    )


def test_catalog_is_honest_about_planned_providers_and_missing_platform_configuration(
    monkeypatch,
):
    monkeypatch.delenv("VAREJONLINE_CLIENT_SECRET")
    monkeypatch.setenv("CREDENTIAL_KEY", "catalog-test-key")
    values = client.get(BASE + "/integrations", headers=HEAD).json()["items"]
    assert [(p["id"], p["type"], p["logo_path"]) for p in values] == [
        ("varejonline", "erp", "/integration-logos/varejonline.png"),
        ("omie", "erp", "/integration-logos/omie.png"),
        ("bling", "erp", "/integration-logos/bling.png"),
        ("totvs-protheus", "erp", "/integration-logos/totvs-protheus.png"),
        ("inter", "bank", "/integration-logos/inter.svg"),
    ]
    assert [p["id"] for p in values if p["implemented"]] == ["varejonline", "inter"]
    assert [p["id"] for p in values if p["configured"]] == ["inter"]
    assert (
        client.post(
            BASE + "/integrations/varejonline/authorize", headers=HEAD
        ).status_code
        == 503
    )
    assert (
        client.post(BASE + "/integrations/omie/authorize", headers=HEAD).status_code
        == 422
    )
    with Session.begin() as db:
        db.get(Tenant, "a").modules = []
    response = client.get(BASE + "/integrations", headers=HEAD)
    assert response.status_code == 200
    assert {p["type"] for p in response.json()["items"]} == {"erp"}


def test_config_updates_keep_verified_source_label(grant, monkeypatch):
    id, state, _ = start()
    approve(state)
    monkeypatch.setattr(ob, "VarejonlineClient", BranchClient)
    assert (
        client.post(
            BASE + f"/connections/{id}/branch", json={"branch_id": "7"}, headers=HEAD
        ).status_code
        == 200
    )
    response = client.patch(
        BASE + f"/connections/{id}",
        json={"config": {"resources": ["products"]}},
        headers=HEAD,
    )
    assert response.status_code == 200
    with Session() as db:
        assert db.get(Connection, id).config["source"]["branch_name"] == "Loja Centro"


def test_provider_failure_returns_to_setup_without_reusing_the_code(grant, monkeypatch):
    id, state, _ = start()
    monkeypatch.setattr(
        oauth,
        "validate_token",
        lambda *_: (_ for _ in ()).throw(ValueError("invalid response")),
    )
    response = client.get(
        "/api/v1/oauth/varejonline/callback",
        params={"code": "test-code", "state": state},
        follow_redirects=False,
    )
    assert (
        response.status_code == 303 and "oauth=failed" in response.headers["location"]
    )
    assert "invalid response" not in response.headers["location"]
    with Session() as db:
        assert db.get(OAuthState, state) is None
        assert not db.get(Connection, id).credentials


def test_same_company_and_branch_cannot_be_linked_twice_to_one_store(
    grant, monkeypatch
):
    monkeypatch.setattr(ob, "VarejonlineClient", BranchClient)
    first, state, _ = start()
    approve(state)
    assert (
        client.post(
            BASE + f"/connections/{first}/branch", json={"branch_id": "7"}, headers=HEAD
        ).status_code
        == 200
    )
    second, state, _ = start()
    approve(state)
    assert first != second
    response = client.post(
        BASE + f"/connections/{second}/branch", json={"branch_id": "7"}, headers=HEAD
    )
    assert response.status_code == 409
    with Session() as db:
        assert db.get(Connection, second).branch_id == ""
        assert db.get(Connection, second).status == "branch_selection_required"


def test_renewing_an_existing_binding_preserves_scope_and_refreshes_its_name(grant):
    response = client.post(BASE + "/connections/conn-a/authorize", headers=HEAD)
    assert response.status_code == 200
    state = parse_qs(urlsplit(response.json()["url"]).query)["state"][0]
    approve(state)
    with Session() as db:
        connection = db.get(Connection, "conn-a")
        assert connection.status == "connected" and connection.branch_id == "1"
        assert connection.config["source"]["branch_name"] == "Loja existente"
    assert len(grant) == 2
