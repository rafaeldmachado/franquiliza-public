"""Provision synthetic tenant accounts and run the real ERP worker on test data."""

import json
import os
import sys
import time
from datetime import timedelta
from pathlib import Path
from functools import partial

import httpx
from sqlalchemy import select

from app import worker
from app.db import Connection, Membership, Session, Store, Tenant, engine, now
from app.integrations.client import VarejonlineClient, encrypt_credentials


def setup_identity(origin):
    with httpx.Client(base_url=origin, timeout=10) as admin:
        token = (
            admin.post(
                "/realms/master/protocol/openid-connect/token",
                data={
                    "grant_type": "password",
                    "client_id": "admin-cli",
                    "username": "fqadmin",
                    "password": os.environ["FQ_MEMBERS_KEYCLOAK_PASSWORD"],
                },
            )
            .raise_for_status()
            .json()["access_token"]
        )
        admin.headers["Authorization"] = f"Bearer {token}"
        root = Path(__file__).resolve().parents[2]
        realm = json.loads((root / "infra/realm.json").read_text())
        web = realm["clients"][0]
        web["redirectUris"] = ["http://127.0.0.1:53187/auth/callback"]
        web["webOrigins"] = ["http://127.0.0.1:53187"]
        realm.update(
            {
                "sslRequired": "none",
                "duplicateEmailsAllowed": False,
                "smtpServer": {
                    "host": "fq-members-mail-test",
                    "port": "1025",
                    "from": "convites@example.test",
                },
            }
        )
        realm["clients"].append(
            {
                "clientId": "franquiliza-members",
                "enabled": True,
                "publicClient": False,
                "serviceAccountsEnabled": True,
                "standardFlowEnabled": False,
                "secret": os.environ["OIDC_MEMBERS_CLIENT_SECRET"],
            }
        )
        admin.post("/admin/realms", json=realm).raise_for_status()
        api = "/admin/realms/franquiliza"
        profile_path = api + "/users/profile"
        profile = admin.get(profile_path).raise_for_status().json()
        profile["attributes"].append(
            {
                "name": "fqEnrollmentKey",
                "permissions": {"view": ["admin"], "edit": ["admin"]},
            }
        )
        admin.put(profile_path, json=profile).raise_for_status()
        service_client = (
            admin.get(api + "/clients", params={"clientId": "franquiliza-members"})
            .raise_for_status()
            .json()[0]["id"]
        )
        management = (
            admin.get(api + "/clients", params={"clientId": "realm-management"})
            .raise_for_status()
            .json()[0]["id"]
        )
        service = (
            admin.get(api + f"/clients/{service_client}/service-account-user")
            .raise_for_status()
            .json()["id"]
        )
        role = (
            admin.get(api + f"/clients/{management}/roles/manage-users")
            .raise_for_status()
            .json()
        )
        admin.post(
            api + f"/users/{service}/role-mappings/clients/{management}", json=[role]
        ).raise_for_status()
        subjects = {}
        for user in ("owner", "existing", "employee", "delegate", "foreign-owner"):
            response = admin.post(
                api + "/users",
                json={
                    "username": user,
                    "email": f"{user}@example.test",
                    "emailVerified": True,
                    "firstName": user.capitalize(),
                    "lastName": "Fixture",
                    "enabled": True,
                    "credentials": [
                        {
                            "type": "password",
                            "value": "Local-fixture-7823!",
                            "temporary": False,
                        }
                    ],
                },
            ).raise_for_status()
            subjects[user] = response.headers["Location"].rsplit("/", 1)[-1]
        return subjects


def seed(subjects):
    with Session.begin() as db:
        assert db.scalar(select(Tenant.id).limit(1)) is None, (
            "E2E requires a fresh database"
        )
        db.add_all(
            [
                Tenant(id="e2e-org", name="Negócio E2E"),
                Tenant(id="e2e-foreign", name="Outro negócio"),
            ]
        )
        db.flush()
        for store_id, tenant, name in (
            ("e2e-a", "e2e-org", "Loja Centro"),
            ("e2e-b", "e2e-org", "Loja Norte"),
            ("e2e-private", "e2e-foreign", "Loja Privada"),
        ):
            db.add(Store(id=store_id, tenant_id=tenant, name=name, slug=store_id))
        db.flush()
        for user, site, role, extra in (
            ("owner", None, "owner", []),
            ("existing", "e2e-a", "operations", []),
            ("existing", "e2e-b", "operations", []),
            ("employee", "e2e-a", "salesperson", []),
            ("delegate", "e2e-a", "salesperson", ["members:write"]),
            ("foreign-owner", "e2e-private", "owner", []),
        ):
            db.add(
                Membership(
                    tenant_id="e2e-foreign" if user == "foreign-owner" else "e2e-org",
                    store_id=site,
                    name=user.capitalize(),
                    role=role,
                    permissions=extra,
                    subject=subjects[user],
                )
            )
        db.add(
            Connection(
                id="e2e-varejo",
                tenant_id="e2e-org",
                store_id="e2e-a",
                branch_id="9",
                status="connected",
                config={"resources": ["sellers"], "webhooks_enabled": False},
                credentials=encrypt_credentials(
                    {
                        "access_token": "local-fixture",
                        "expires_at": (now() + timedelta(hours=2)).isoformat(),
                    }
                ),
            )
        )


def provider(state, connection_id):
    def erp(request):
        roster = json.loads((state / "roster.json").read_text())
        path = request.url.path
        if path.endswith("/representantes"):
            return httpx.Response(200, json=[])
        if "/usuarios/" in path:
            selected = next(
                (row for row in roster if str(row["id"]) == path.rsplit("/", 1)[-1]),
                None,
            )
            return (
                httpx.Response(200, json=selected) if selected else httpx.Response(404)
            )
        if "/terceiros/" in path:
            party_id = int(path.rsplit("/", 1)[-1])
            if not any(row["terceiro"]["id"] == party_id for row in roster):
                return httpx.Response(404)
            return httpx.Response(
                200,
                json={
                    "id": party_id,
                    "emails": [f"erp-staff-{party_id}@example.test"],
                    "ativo": True,
                },
            )
        assert path.endswith("/usuarios")
        assert request.url.params["entidades"] == "9"
        assert request.url.params["status"] == "ATIVO"
        start = int(request.url.params["inicio"])
        size = int(request.url.params["quantidade"])
        return httpx.Response(200, json=roster[start : start + size])

    return VarejonlineClient(connection_id, transport=httpx.MockTransport(erp))


def main():
    if engine.url.host != "127.0.0.1" or not engine.url.database.endswith("_test"):
        raise SystemExit("Use a disposable local *_test database")
    state = Path(sys.argv[1])
    local_provider = partial(provider, state)
    if sys.argv[2:] == ["api"]:
        import uvicorn
        from app import members
        from app.main import app

        members.VarejonlineClient = local_provider
        uvicorn.run(app, host="127.0.0.1", port=58187, access_log=False)
        return

    os.environ["ERP_PAGE_SIZE"] = "2"
    seed(setup_identity("http://127.0.0.1:58087"))
    (state / "roster.json").write_text("[]")
    (state / "ready").touch()
    while True:
        if not worker.tick(local_provider):
            time.sleep(0.25)


if __name__ == "__main__":
    main()
