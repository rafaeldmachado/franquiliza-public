"""Loopback test server and realm. Every external provider call is replaced."""

import json
import os
from pathlib import Path
import sys


def main():
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root / "backend"))
    sys.path.insert(0, str(root / "backend" / "tests"))
    from crm_fixture import TENANT, USERS, add_paging_records, seed

    if sys.argv[1] == "realm":
        realm = json.loads((root / "infra" / "realm.json").read_text())
        origin = sys.argv[3]
        realm["clients"][0]["redirectUris"] = [origin + "/auth/callback"]
        realm["clients"][0]["webOrigins"] = [origin]
        realm["clients"][0]["attributes"]["post.logout.redirect.uris"] = origin
        realm["users"] = [
            {
                "id": sub,
                "username": name,
                "firstName": name.capitalize(),
                "lastName": "CRM QA",
                "email": name + "@example.test",
                "emailVerified": True,
                "enabled": True,
                "credentials": [
                    {
                        "type": "password",
                        "value": "crm-fixture-only",
                        "temporary": False,
                    }
                ],
            }
            for name, sub in USERS.items()
        ]
        Path(sys.argv[2]).write_text(json.dumps(realm))
        return
    from app.db import Session, engine, uid
    from app.crm_models import EnrichmentAccount
    from app.integrations.client import encrypt_credentials

    assert engine.url.database == "franquiliza_crm_browser_test"
    assert engine.url.host == "127.0.0.1"
    if sys.argv[1] == "seed":
        with Session.begin() as db:
            seed(db, channels=True)
            add_paging_records(db)
            db.add(
                EnrichmentAccount(
                    tenant_id=TENANT,
                    enabled=True,
                    credentials=encrypt_credentials(
                        {
                            "access_token": "synthetic-fixture-only",
                            "token_id": "synthetic-fixture-only",
                        }
                    ),
                )
            )
        return
    assert sys.argv[1] == "api"
    import uvicorn
    from app import crm_channels, crm_drafts, crm_inbox, crm_providers
    from app.integrations import bigdatacorp
    from app.main import app

    def refuse_external(*args, **kwargs):
        raise AssertionError("CRM browser fixture attempted external provider access")

    def model_choice(context):
        return crm_drafts.Choice(
            action="clarify",
            product=None,
            template=None,
            greeting=True,
            short=True,
            contractions=False,
            emoji=False,
        )

    crm_providers.request = refuse_external
    crm_channels.template_page = lambda channel, **kwargs: {
        "items": [],
        "next_cursor": None,
    }
    crm_inbox.provider_send = lambda *args: "synthetic-" + uid()
    crm_drafts.model_choice = model_choice
    bigdatacorp.request_person = lambda *args: (
        "success",
        None,
        None,
        {"name": "Nome cadastral de teste", "registration_status": "REGULAR"},
    )
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ["CRM_API_PORT"]))


if __name__ == "__main__":
    main()
