"""Keycloak account enrollment with a dedicated realm service account."""

import os
from dataclasses import dataclass
from hashlib import sha256
from urllib.parse import quote, urlsplit

import httpx
from fastapi import HTTPException


def invitations_configured():
    return bool(os.getenv("OIDC_MEMBERS_CLIENT_SECRET"))


@dataclass(frozen=True)
class Account:
    subject: str
    needs_invitation: bool


def identity_unavailable():
    return HTTPException(503, "Serviço de contas indisponível. Tente novamente.")


def response_json(response, expected_type):
    try:
        result = response.json()
    except ValueError:
        raise identity_unavailable() from None
    if not isinstance(result, expected_type):
        raise identity_unavailable()
    return result


class MemberIdentity:
    def __init__(self, client):
        secret = os.getenv("OIDC_MEMBERS_CLIENT_SECRET")
        if not secret:
            raise HTTPException(503, "Convites indisponíveis nesta instalação")
        self.client = client
        base = os.getenv("OIDC_ADMIN_BASE_URL", "http://keycloak:8080").rstrip("/")
        realm = quote(os.environ["OIDC_ISSUER"].rstrip("/").rsplit("/", 1)[-1], safe="")
        self.users = f"{base}/admin/realms/{realm}/users"
        response = self.request(
            "POST",
            f"{base}/realms/{realm}/protocol/openid-connect/token",
            status=200,
            data={"grant_type": "client_credentials"},
            auth=("franquiliza-members", secret),
        )
        token = response_json(response, dict)
        if not isinstance(token.get("access_token"), str) or not token["access_token"]:
            raise identity_unavailable()
        client.headers["Authorization"] = "Bearer " + token["access_token"]

    def request(self, method, url, *, status, **kwargs):
        try:
            response = self.client.request(method, url, **kwargs)
        except httpx.HTTPError:
            raise identity_unavailable() from None
        if response.status_code not in (
            status if isinstance(status, tuple) else (status,)
        ):
            raise identity_unavailable()
        return response

    def lookup(self, email):
        users = response_json(
            self.request(
                "GET",
                self.users,
                status=200,
                params={
                    "email": email,
                    "exact": "true",
                    "max": 2,
                    "briefRepresentation": "false",
                },
            ),
            list,
        )
        if not users:
            return None
        if len(users) != 1:
            raise HTTPException(409, "Não foi possível vincular este e-mail")
        user = users[0]
        if not isinstance(user, dict):
            raise identity_unavailable()
        subject = user.get("id")
        address = user.get("email")
        if (
            not isinstance(subject, str)
            or not (0 < len(subject) <= 200)
            or not isinstance(address, str)
            or address.lower() != email
            or user.get("enabled") is not True
        ):
            raise HTTPException(409, "Não foi possível vincular este e-mail")
        return user

    def account_for(self, email, name, username=None, *, erp_enrollment=None):
        legacy_username = "fq-" + sha256(email.encode()).hexdigest()
        username = username or legacy_username
        enrollment = erp_enrollment or legacy_username
        marker = {"fqEnrollmentKey": [enrollment]}
        user = self.lookup(email)
        if user is None:
            first, _, last = name.rpartition(" ")
            response = self.request(
                "POST",
                self.users,
                status=(201, 409),
                json={
                    "username": username,
                    "email": email,
                    "firstName": first or name,
                    "lastName": last if first else name,
                    "enabled": True,
                    "attributes": marker,
                    "requiredActions": ["VERIFY_EMAIL", "UPDATE_PASSWORD"],
                },
            )
            if response.status_code == 201:
                subject = urlsplit(response.headers.get("Location", "")).path.rsplit(
                    "/", 1
                )[-1]
                if not subject:
                    raise identity_unavailable()
                return Account(subject, True)
            user = self.lookup(email)
            if not user:
                raise HTTPException(409, "Este nome de usuário já está em uso")

        attributes = user.get("attributes") or {}
        owned = user.get("username") == username and attributes.get(
            "fqEnrollmentKey"
        ) == [enrollment]
        verified = user.get("emailVerified") is True
        if erp_enrollment and not owned:
            raise HTTPException(
                409, "Este e-mail já pertence a outra conta no Franquiliza"
            )
        if (
            not erp_enrollment
            and not verified
            and not owned
            and user.get("username") != legacy_username
        ):
            raise HTTPException(409, "Não foi possível vincular este e-mail")
        needs_password = owned and "UPDATE_PASSWORD" in (
            user.get("requiredActions") or []
        )
        return Account(user["id"], not verified or needs_password)

    def invite(self, subject):
        try:
            self.request(
                "PUT",
                f"{self.users}/{quote(subject, safe='')}/execute-actions-email",
                status=204,
                params={"lifespan": 86400},
                json=["VERIFY_EMAIL", "UPDATE_PASSWORD"],
            )
        except HTTPException:
            raise HTTPException(
                503, "Não foi possível enviar o convite. Tente novamente."
            ) from None
