# Varejonline administrator setup

Set the platform client ID and secret in `.env`, and register the exact `VAREJONLINE_REDIRECT_URI` in the ERP developer console.

- Local: `http://localhost:3000/api/v1/oauth/varejonline/callback`
- Production: `https://app.franquiliza.com.br/api/v1/oauth/varejonline/callback`

In Integrações, choose Conectar, authorize in the ERP, then select an authorized store by name. Monitor imports in Saúde das integrações.

Host-specific production operations are documented in the private repository.
