"""Synthetic identities and store for the disposable queue E2E stack."""

import json
import sys
from pathlib import Path

STORE = "queue-e2e"
TENANT = "queue-e2e-tenant"
PASSWORD = "local-queue-e2e"
USERS = {
    name: f"e10b7614-a018-4200-bb84-3442f2d2cb0{i}"
    for i, name in enumerate(("gestora", "operador", "visitante"), 1)
}


def realm(path, origin):
    source = Path(__file__).resolve().parents[2] / "infra/realm.json"
    config = json.loads(source.read_text())
    client = config["clients"][0]
    client["redirectUris"] = [origin + "/auth/callback"]
    client["webOrigins"] = [origin]
    client["attributes"]["post.logout.redirect.uris"] = origin
    config["users"] = [
        {
            "id": subject,
            "username": username,
            "enabled": True,
            "firstName": username.capitalize(),
            "lastName": "QA",
            "email": username + "@example.test",
            "emailVerified": True,
            "credentials": [
                {"type": "password", "value": PASSWORD, "temporary": False}
            ],
        }
        for username, subject in USERS.items()
    ]
    Path(path).write_text(json.dumps(config))


def seed():
    from app.db import Membership, Session, Store, Tenant, engine

    assert engine.url.database == "franquiliza_queue_e2e_test"
    assert engine.url.host == "127.0.0.1"
    with Session.begin() as db:
        db.add(
            Tenant(id=TENANT, name="Lista da vez QA", modules=["queue", "dashboard"])
        )
        db.flush()
        db.add(Store(id=STORE, slug=STORE, tenant_id=TENANT, name="Loja Centro"))
        db.flush()
        db.add_all(
            Membership(
                tenant_id=TENANT, store_id=STORE, subject=subject, name=name, role=role
            )
            for subject, name, role in (
                (USERS["gestora"], "Gestora QA", "owner"),
                (USERS["operador"], "Operador QA", "procurement"),
                ("bianca-local", "Bianca", "salesperson"),
                ("caio-local", "Caio", "salesperson"),
            )
        )


if __name__ == "__main__":
    if sys.argv[1] == "realm":
        realm(*sys.argv[2:])
    elif sys.argv[1] == "seed":
        seed()
    else:
        raise SystemExit("Expected realm or seed")
