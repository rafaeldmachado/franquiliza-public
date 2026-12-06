"""Authorization codes and OAuth states must not appear in access logs."""

import logging
from urllib.parse import urlsplit


class OAuthAccessFilter(logging.Filter):
    def filter(self, record):
        # Uvicorn's access-log arguments: remote, method, path+query, HTTP version, status.
        if isinstance(record.args, tuple) and len(record.args) == 5:
            target = record.args[2]
            if isinstance(target, str) and urlsplit(target).path.startswith(
                "/api/v1/webhooks/"
            ):
                args = list(record.args)
                args[2] = "/api/v1/webhooks/[redacted]"
                record.args = tuple(args)
            elif isinstance(target, str) and (
                urlsplit(target).path.startswith(
                    ("/api/v1/oauth/", "/api/v1/crm/webhooks/", "/api/v1/tenants/")
                )
                or "/crm/" in urlsplit(target).path
            ):
                args = list(record.args)
                args[2] = urlsplit(target).path
                record.args = tuple(args)
        return True


class ProviderRequestFilter(logging.Filter):
    def filter(self, record):
        # HTTPX logs the full target at INFO. Graph's exchange uses credentials in its query.
        return "/oauth/access_token" not in record.getMessage()


def install_redaction():
    logging.getLogger("uvicorn.access").addFilter(OAuthAccessFilter())
    logging.getLogger("httpx").addFilter(ProviderRequestFilter())
