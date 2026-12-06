# Keycloak and account onboarding

Local development uses the Keycloak service in Docker Compose. Open http://localhost:8080, create users, and assign the realm role `platform-admin` to the initial platform administrator.

Set `ALLOW_DEMO_AUTH=false` and empty both demo token variables in `.env`, then rebuild the frontend. Login subjects are Keycloak user IDs. Provision a tenant, store, and owner via `POST /api/v1/admin/tenants` using that administrator's access token.

Production identity is at https://auth.franquiliza.com.br. Host-specific operations are documented in the private repository.
