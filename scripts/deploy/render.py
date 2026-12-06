#!/usr/bin/env python3
"""Render a release without printing credentials. Host-side files stay outside Git."""

import argparse
import base64
import json
import re
import secrets
import shutil
from pathlib import Path


def domain(value):
    if len(value) > 253 or not re.fullmatch(
        r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?",
        value,
    ):
        raise ValueError("Use a lowercase public DNS hostname without scheme or path")
    return value


def scope(value):
    if value != "production" and not re.fullmatch(r"pr-[1-9][0-9]{0,7}", value):
        raise ValueError("Scope must be production or pr-N")
    return value


def image(value):
    if not re.fullmatch(r"ghcr\.io/[a-z0-9][a-z0-9._/-]*@sha256:[a-f0-9]{64}", value):
        raise ValueError("Deploy requires an immutable GHCR image digest")
    return value


def read_env(path):
    values = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if not line or line.startswith("#"):
                continue
            key, sep, value = line.partition("=")
            if not sep:
                raise ValueError("Invalid environment file")
            values[key] = value
    return values


def write_env(path, values):
    # Dotenv quoting/interpolation and shell syntax are deliberately excluded.
    if any(
        not re.fullmatch(r"[A-Z][A-Z0-9_]*", k)
        or any(c in v for c in "\n\r\x00'\"`$\\ #")
        for k, v in values.items()
    ):
        raise ValueError(
            "Environment values must be single-line unquoted tokens without shell/Compose interpolation"
        )
    path.write_text("".join(f"{k}={v}\n" for k, v in values.items()))
    path.chmod(0o600)


def render(
    root, source, environment, app_domain, auth_domain, backend, web, sha, generation
):
    scope(environment)
    domain(app_domain)
    domain(auth_domain)
    image(backend)
    image(web)
    if app_domain == auth_domain:
        raise ValueError("App and auth domains must differ")
    if not re.fullmatch(r"[a-f0-9]{40}", sha) or generation < 1:
        raise ValueError("Invalid release identity")
    root = Path(root).resolve()
    source = Path(source).resolve()
    edge_mode = (
        (root / "edge.mode").read_text().strip()
        if (root / "edge.mode").exists()
        else "direct"
    )
    if edge_mode not in ("direct", "tunnel"):
        raise ValueError("edge.mode must be direct or tunnel")
    stack = root / "stacks" / environment
    stack.mkdir(parents=True, exist_ok=True)
    stack.chmod(0o700)
    credentials = stack / ".env"
    values = read_env(credentials)
    if values:
        if (
            values.get("APP_DOMAIN") != app_domain
            or values.get("AUTH_DOMAIN") != auth_domain
        ):
            raise ValueError(
                "Domain changes require an explicit identity-provider migration"
            )
        if (
            values.get("ALLOW_DEMO_AUTH") != "false"
            or values.get("DEMO_TOKEN")
            or values.get("NEXT_PUBLIC_DEMO_TOKEN")
        ):
            raise ValueError("Demo authentication is forbidden on deployment hosts")
        if values.get("FQ_ENV") != (
            "production" if environment == "production" else "preview"
        ):
            raise ValueError("Environment kind mismatch")
    else:
        password = secrets.token_urlsafe(32)
        values = {
            "POSTGRES_PASSWORD": password,
            "APP_DATABASE_PASSWORD": secrets.token_urlsafe(32),
            "DATABASE_URL": f"postgresql+psycopg://franquiliza:{password}@postgres:5432/franquiliza",
            "INTERNAL_API_KEY": secrets.token_urlsafe(32),
            "CREDENTIAL_KEY": base64.urlsafe_b64encode(
                secrets.token_bytes(32)
            ).decode(),
            "ALLOW_DEMO_AUTH": "false",
            "DEMO_TOKEN": "",
            "NEXT_PUBLIC_DEMO_TOKEN": "",
            "FQ_ENV": "production" if environment == "production" else "preview",
            "APP_DOMAIN": app_domain,
            "AUTH_DOMAIN": auth_domain,
            "OIDC_ISSUER": f"https://{auth_domain}/realms/franquiliza",
            "OIDC_JWKS_URL": "http://keycloak:8080/realms/franquiliza/protocol/openid-connect/certs",
            "OIDC_AUDIENCE": "franquiliza-api",
            "KEYCLOAK_ADMIN_PASSWORD": secrets.token_urlsafe(32),
            "VAREJONLINE_CLIENT_ID": "",
            "VAREJONLINE_CLIENT_SECRET": "",
            "VAREJONLINE_REDIRECT_URI": f"https://{app_domain}/api/v1/oauth/varejonline/callback",
        }
        if environment != "production":
            defaults = read_env(root / "preview.defaults")
            if not defaults.get("PREVIEW_OWNER_PASSWORD"):
                raise ValueError(
                    "Set PREVIEW_OWNER_PASSWORD in preview.defaults before enabling previews"
                )
            values["PREVIEW_OWNER_PASSWORD"] = defaults["PREVIEW_OWNER_PASSWORD"]
        write_env(credentials, values)
    if not values.get("APP_DATABASE_PASSWORD"):
        values["APP_DATABASE_PASSWORD"] = secrets.token_urlsafe(32)
        write_env(credentials, values)
    release = stack / "releases" / f"{generation}-{sha}"
    release.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source / "infra/deploy/compose.yml", release / "compose.yml")
    realm = json.loads((source / "infra/realm.json").read_text())
    for client in realm["clients"]:
        if client["clientId"] == "franquiliza-web":
            client["redirectUris"] = [f"https://{app_domain}/auth/callback"]
            client["webOrigins"] = [f"https://{app_domain}"]
            client["attributes"]["post.logout.redirect.uris"] = f"https://{app_domain}"
    realm["sslRequired"] = "external"
    (release / "realm.json").write_text(json.dumps(realm, indent=2) + "\n")
    (release / "realm.json").chmod(0o644)
    # Import is bootstrap-only. A per-release bind source made Compose recreate
    # Keycloak even when its configuration and initialized realm were unchanged.
    realm_import = stack / "realm.json"
    if not realm_import.exists():
        shutil.copyfile(release / "realm.json", realm_import)
        realm_import.chmod(0o644)
    release_values = {
        "STACK_SCOPE": environment,
        "STACK_ENV_FILE": str(credentials),
        "BACKEND_IMAGE": backend,
        "WEB_IMAGE": web,
        "RELEASE_SHA": sha,
        "AUTH_DOMAIN": auth_domain,
        "REALM_IMPORT_FILE": str(realm_import),
    }
    if environment != "production":
        release_values.update(
            DB_MEMORY="256m",
            API_MEMORY="256m",
            ANALYTICS_MEMORY="512m",
            WORKER_MEMORY="256m",
            WEB_MEMORY="256m",
            AUTH_MEMORY="768m",
        )
    write_env(release / "release.env", release_values)
    integration_settings = {
        "ERP_WEBHOOK_PUBLIC_BASE_URL": values.get(
            "ERP_WEBHOOK_PUBLIC_BASE_URL",
            f"https://{app_domain}" if environment == "production" else "",
        ),
        "ERP_MEDIA_ALLOWED_HOSTS": values.get("ERP_MEDIA_ALLOWED_HOSTS", ""),
        "ERP_EGRESS_GROUP": values.get("ERP_EGRESS_GROUP", "default"),
        "ERP_REQUEST_INTERVAL_SECONDS": values.get(
            "ERP_REQUEST_INTERVAL_SECONDS", "0.25"
        ),
        "ERP_PAGE_SIZE": values.get("ERP_PAGE_SIZE", "300"),
        "ERP_PAGES_PER_JOB": values.get("ERP_PAGES_PER_JOB", "10"),
        "ERP_WORKER_CONCURRENCY": values.get("ERP_WORKER_CONCURRENCY", "2"),
        "ERP_MAX_RESPONSE_BYTES": values.get("ERP_MAX_RESPONSE_BYTES", "33554432"),
    }
    erp_keys = (
        "VAREJONLINE_CLIENT_ID",
        "VAREJONLINE_CLIENT_SECRET",
        "VAREJONLINE_REDIRECT_URI",
        "CREDENTIAL_KEY",
    )
    api_values = {
        k: values[k]
        for k in (
            *erp_keys,
            "INTERNAL_API_KEY",
            "FQ_ENV",
            "ALLOW_DEMO_AUTH",
            "OIDC_ISSUER",
            "OIDC_JWKS_URL",
            "OIDC_AUDIENCE",
        )
    }
    api_values["DATABASE_URL"] = (
        f"postgresql+psycopg://franquiliza_app:{values['APP_DATABASE_PASSWORD']}@postgres:5432/franquiliza"
    )
    api_values.update(integration_settings)
    if environment == "production":
        api_values.update({
            key: values[key]
            for key in (
                "STOREFRONT_ANALYTICS_KEY", "STOREFRONT_ANALYTICS_STORES",
            )
            if values.get(key)
        })
        if edge_mode == "tunnel":
            api_values.update({key: values[key] for key in (
                "STOREFRONT_ANALYTICS_EDGE_KEY", "STOREFRONT_IPSTACK_KEY",
                "STOREFRONT_IPSTACK_MONTHLY_LIMIT",
            ) if values.get(key)})
        api_values["STOREFRONT_ANALYTICS_ORIGIN"] = f"https://{app_domain}"
        if values.get("STOREFRONT_POSTHOG_KEY") and values.get("STOREFRONT_POSTHOG_HOST") in (
            "https://us.i.posthog.com", "https://eu.i.posthog.com",
        ):
            api_values["STOREFRONT_POSTHOG_ENABLED"] = "true"
        api_values.update({
            key: values[key]
            for key in (
                "CRM_META_APP_ID", "CRM_META_APP_SECRET", "CRM_META_CONFIG_ID",
                "CRM_META_GRAPH_VERSION", "CRM_META_VERIFY_TOKEN", "CRM_META_RATE_CARD_B64",
                "CRM_WAHA_URL", "CRM_WAHA_KEY", "CRM_WEBHOOK_BASE_URL",
                "CRM_LLM_MODEL", "CRM_LLM_API_KEY", "BDC_IDENTITY_KEY",
            )
            if values.get(key)
        })
    if values.get("OIDC_MEMBERS_CLIENT_SECRET"):
        api_values["OIDC_MEMBERS_CLIENT_SECRET"] = values["OIDC_MEMBERS_CLIENT_SECRET"]
        api_values["OIDC_ADMIN_BASE_URL"] = "http://keycloak:8080"
    write_env(release / "api.env", api_values)
    worker_values = {
        **{
            k: values[k]
            for k in (*erp_keys, "DATABASE_URL", "ALLOW_DEMO_AUTH", "FQ_ENV")
        },
        **integration_settings,
    }
    if environment == "production":
        worker_values.update(
            STOREFRONT_MONITOR_ORIGIN=f"https://{app_domain}",
            UPTIMEROBOT_API_KEY=values.get("UPTIMEROBOT_API_KEY", ""),
            UPTIMEROBOT_ALERT_CONTACT_ID=values.get("UPTIMEROBOT_ALERT_CONTACT_ID", ""),
        )
        if api_values.get("STOREFRONT_POSTHOG_ENABLED") == "true":
            worker_values.update({key: values[key] for key in (
                "STOREFRONT_POSTHOG_KEY", "STOREFRONT_POSTHOG_HOST",
            )})
    write_env(release / "worker.env", worker_values)
    write_env(
        release / "analytics.env",
        {k: values[k] for k in ("DATABASE_URL", "INTERNAL_API_KEY")},
    )

    metadata = {
        "scope": environment,
        "generation": generation,
        "sha": sha,
        "backend": backend,
        "web": web,
        "app_domain": app_domain,
        "auth_domain": auth_domain,
    }
    (release / "release.json").write_text(json.dumps(metadata, indent=2) + "\n")
    site = f"""{app_domain} {{
    encode zstd gzip
    reverse_proxy fq-{environment}-web:3000
}}
{auth_domain} {{
    reverse_proxy fq-{environment}-auth:8080
}}
"""
    if edge_mode == "tunnel":
        # The tunnel terminates public HTTPS. Its local origin is loopback HTTP;
        # forward the public scheme/port to Next.js and Keycloak explicitly.
        forwarded = "header_up X-Forwarded-Proto https\n        header_up X-Forwarded-Port 443"
        edge_route = ""
        if environment == "production":
            edge_route = f"""
    @storefront_activity path_regexp ^/api/v1/public/stores/[^/]+/analytics$
    route @storefront_activity {{
        request_body {{
            max_size 16384
        }}
        reverse_proxy fq-{environment}-web:3000 {{
            header_up X-Forwarded-Proto https
            header_up X-Forwarded-Port 443
            header_up X-FQ-Analytics-IP {{http.request.header.CF-Connecting-IP}}
            header_up X-FQ-Analytics-Edge {{http.request.header.X-FQ-Tunnel-Proof}}
            header_up -X-FQ-Tunnel-Proof
        }}
    }}"""
        site = f"""http://{app_domain} {{{edge_route}
    reverse_proxy fq-{environment}-web:3000 {{
        {forwarded}
        header_up -X-FQ-Analytics-*
        header_up -X-FQ-Tunnel-Proof
    }}
}}
http://{auth_domain} {{
    reverse_proxy fq-{environment}-auth:8080 {{
        {forwarded}
    }}
}}
"""
    (release / "site.caddy").write_text(site)
    if environment != "production":
        (stack / ".preview").write_text(environment + "\n")
    return release


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for arg in (
        "root",
        "source",
        "scope",
        "app-domain",
        "auth-domain",
        "backend",
        "web",
        "sha",
    ):
        parser.add_argument("--" + arg, required=True)
    parser.add_argument("--generation", type=int, required=True)
    args = parser.parse_args()
    print(
        render(
            args.root,
            args.source,
            args.scope,
            args.app_domain,
            args.auth_domain,
            args.backend,
            args.web,
            args.sha,
            args.generation,
        )
    )
