# Franquiliza

> Public snapshot of a private, actively developed project; history and production data omitted.

Franchise operations workspace: performance, storefront, lista da vez, shifts, attendance and ERP administration. Portuguese interface, light UIarc components, Next.js + FastAPI + PostgreSQL + DuckDB.

## Production and operations

Production is live at https://app.franquiliza.com.br with Keycloak at https://auth.franquiliza.com.br. Host setup, backups, and production runbooks are documented in the private repository.

- [Agent instructions](AGENTS.md)
- [Keycloak and account onboarding](docs/runbooks/KEYCLOAK.md)
- [Varejonline administrator setup](docs/runbooks/VAREJONLINE.md): application registration, credentials and ERP access
- [Implementation notes](docs/IMPLEMENTATION.md)

Private Grafana fixtures used in some BI and design tests are not included in this snapshot. Those tests skip or fail without the fixtures.

## Local demo

Requires Docker Compose and Python 3.13.

```sh
python3 -m venv backend/.venv
backend/.venv/bin/pip install -r backend/requirements.lock
backend/.venv/bin/python scripts/dev-setup.py
docker compose up -d --build
docker compose run --rm migrate python -m app.seed
```

Open http://localhost:3000. Public storefront: http://localhost:3000/lojas/loja-demo. Demo mode is explicit, uses generated local secrets, and must never be publicly deployed. The seed is opt-in and synthetic.

## Real authentication

Set `ALLOW_DEMO_AUTH=false` and empty both demo token variables in `.env`, then rebuild the frontend. Open Keycloak on http://localhost:8080, create users, and assign the realm role `platform-admin` to the initial platform administrator. Login subjects are Keycloak user IDs. Provision a tenant/store/owner via `POST /api/v1/admin/tenants` using that administrator's access token. Owners add store members through the members API. API documentation is available through `/api/v1/docs`.

For Varejonline, set the platform client ID/secret and register the exact `VAREJONLINE_REDIRECT_URI` in the ERP developer console. The recommended production value is `https://app.franquiliza.com.br/api/v1/oauth/varejonline/callback` (`http://localhost:3000/api/v1/oauth/varejonline/callback` locally); deployment preserves your configured value. Keycloak keeps `/auth/callback`. In Integrações, choose Conectar, authorize in the ERP, then select an authorized store by name. Monitor imports separately in Saúde das integrações. The worker collects 40 resources with independent checkpoints, plus discovered price lists and fiscal XML. Supported webhooks use a durable inbox and reconciliation polling. The canonical model uses generic offerings/variants/classifications with versioned industry extensions; see [legacy BI compatibility](docs/PI-SERVER-COMPATIBILITY.md). See [ERP model, research and operation](docs/ERP.md) for canonical inventory/sales/financial/fiscal semantics, Omie/Bling/Protheus comparisons, backfill controls and recovery. Live response validation still requires an authorized ERP account.

## Verification

Use an isolated PostgreSQL database ending in `_test`, set `DATABASE_URL` to it, then run `cd backend && .venv/bin/python -m pytest -q`. Tests refuse any database with another name. Some BI tests expect private fixtures that are omitted here. Build/typecheck: `npm --prefix frontend run build` and `npm --prefix frontend run typecheck`.

## Deployment

Keep the web port behind a TLS reverse proxy. Keep PostgreSQL and analytics private. Use Keycloak production mode and real hostnames, disable demo auth, change all secrets, and rebuild. The top-level Compose file is for local development; infra/deploy contains a hosted Compose configuration.

See [implementation notes](docs/IMPLEMENTATION.md) for exact implemented behavior and remaining work.

Arc foundation and UI components are installed from the public registry and reused through shared workspace compositions. See [Arc architecture and source provenance](docs/ARC.md).
