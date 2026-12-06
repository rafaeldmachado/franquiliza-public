"""Store access administration and ERP user enrollment."""

from datetime import timedelta
from hashlib import sha256
import re

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import or_, select, text

from .auth import (
    MODULES,
    PERMISSIONS,
    ROLES,
    authorize,
    effective_permissions,
    identity,
)
from .db import Connection, Membership, Record, Tenant, now, tenant_session
from .erp_models import SyncStream
from .integrations.api import connection_for, queue_stream_refresh
from .integrations.client import (
    ERPError,
    RetryLater,
    VarejonlineClient,
    connection_lock_key,
)
from .integrations.user_roster import (
    DIRECTORY,
    directory_item,
    has_roster,
    roster_enabled,
    roster_scope,
)
from .integrations.varejonline import (
    DEFAULT_RESOURCES,
    PROVIDER,
    RESOURCES,
    USER_ROSTER,
)
from .member_identity import MemberIdentity, invitations_configured
from .operations import audit, lock_store

router = APIRouter(prefix="/api/v1/stores/{store_id}")
MANAGE = "members:write"
USERNAME_PATTERN = r"^[a-zA-Z0-9_.-]{3,100}$"
EMAIL_PATTERN = r"^[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-zA-Z0-9-]+(\.[a-zA-Z0-9-]+)+$"


class MemberGrants(BaseModel):
    model_config = {"str_strip_whitespace": True, "extra": "forbid"}
    name: str = Field(min_length=1, max_length=100)
    role: str
    permissions: list[str] = Field(default_factory=list, max_length=50)

    @field_validator("role")
    @classmethod
    def valid_role(cls, value):
        if value not in ROLES:
            raise ValueError("Papel inválido")
        return value

    @field_validator("permissions")
    @classmethod
    def valid_permissions(cls, value):
        if not set(value).issubset(PERMISSIONS):
            raise ValueError("Permissão inválida")
        return value


class MemberInput(MemberGrants):
    model_config = {"extra": "ignore"}
    subject: str = Field(min_length=1, max_length=200)


class InvitationInput(MemberGrants):
    email: str = Field(
        max_length=254,
        pattern=EMAIL_PATTERN,
    )
    username: str | None = Field(default=None, pattern=USERNAME_PATTERN)

    @field_validator("email")
    @classmethod
    def normalized_email(cls, value):
        local, _ = value.rsplit("@", 1)
        if (
            len(local) > 64
            or local.startswith(".")
            or local.endswith(".")
            or ".." in local
        ):
            raise ValueError("E-mail inválido")
        return value.lower()


class ErpEnrollmentInput(MemberGrants):
    erp_user_key: str = Field(min_length=3, max_length=160)
    username: str | None = Field(default=None, pattern=USERNAME_PATTERN)
    subject: str | None = Field(default=None, min_length=1, max_length=200)

    @model_validator(mode="after")
    def exactly_one_account(self):
        if (self.username is None) == (self.subject is None):
            raise ValueError("Escolha um nome de usuário novo ou um acesso existente")
        return self


def grants(role, permissions=()):
    return set(PERMISSIONS if role == "owner" else ROLES.get(role, ())) | set(
        permissions
    )


def member_scope(access):
    return (
        Membership.tenant_id == access.tenant_id,
        or_(Membership.store_id == access.store_id, Membership.store_id.is_(None)),
    )


def actor_grants(db, access):
    memberships = db.scalars(
        select(Membership).where(
            *member_scope(access),
            Membership.subject == access.subject,
        )
    )
    return set(
        effective_permissions(
            memberships, access.tenant_id, access.store_id, set(MODULES.values())
        )
    )


def check_grants(allowed, proposed, existing=None):
    required = grants(proposed.role, proposed.permissions) if proposed else set()
    if existing:
        required |= grants(existing.role, existing.permissions)
    if MANAGE not in allowed or not required.issubset(allowed):
        raise HTTPException(
            403, "Você não pode conceder ou alterar permissões que não possui"
        )


def store_member(db, access, subject):
    return db.scalar(
        select(Membership).where(
            Membership.tenant_id == access.tenant_id,
            Membership.store_id == access.store_id,
            Membership.subject == subject,
        )
    )


@router.get("/members")
def list_members(store_id: str, c=Depends(identity)):
    access = authorize(c, store_id, MANAGE)
    with tenant_session(access) as db:
        modules = db.get(Tenant, access.tenant_id).modules
        return [
            {
                "id": member.id,
                "subject": member.subject,
                "name": member.name,
                "role": member.role,
                "permissions": member.permissions,
                "store_id": member.store_id,
                "active": member.active,
                "erp_managed": member.erp_user_key is not None,
                "effective_permissions": effective_permissions(
                    [member], access.tenant_id, store_id, modules
                ),
            }
            for member in db.scalars(select(Membership).where(*member_scope(access)))
        ]


@router.get("/permissions")
def permissions_catalog(store_id: str, c=Depends(identity)):
    access = authorize(c, store_id, MANAGE)
    with tenant_session(access) as db:
        allowed = actor_grants(db, access)
    return {
        "permissions": PERMISSIONS,
        "roles": {role: sorted(grants(role)) for role in ROLES},
        "grantable_permissions": sorted(allowed),
        "grantable_roles": [role for role in ROLES if grants(role).issubset(allowed)],
        "invitations_configured": invitations_configured(),
    }


@router.put("/members")
def member_update(store_id: str, p: MemberInput, c=Depends(identity)):
    access = authorize(c, store_id, MANAGE)
    with tenant_session(access, write=True) as db:
        lock_store(db, access)
        member = store_member(db, access, p.subject)
        check_grants(actor_grants(db, access), p, member)
        if p.subject == access.subject and (p.role != "owner" or p.permissions):
            raise HTTPException(409, "Não remova seu próprio acesso de proprietário")
        if member:
            if member.erp_user_key and (p.role == "owner" or p.name != member.name):
                raise HTTPException(
                    409, "O nome vem do ERP. Altere apenas as permissões deste acesso."
                )
            member.name = p.name
            member.role = p.role
            member.permissions = p.permissions
        else:
            db.add(
                Membership(
                    tenant_id=access.tenant_id, store_id=store_id, **p.model_dump()
                )
            )
        audit(db, access, "membership.updated", p.model_dump())
    return {"ok": True}


@router.delete("/members/{membership_id}")
def revoke_member(store_id: str, membership_id: str, c=Depends(identity)):
    access = authorize(c, store_id, MANAGE)
    with tenant_session(access, write=True) as db:
        lock_store(db, access)
        member = db.get(Membership, membership_id)
        if not member or (member.tenant_id, member.store_id) != (
            access.tenant_id,
            store_id,
        ):
            raise HTTPException(404)
        if member.subject == access.subject:
            raise HTTPException(409, "Não remova seu próprio acesso")
        check_grants(actor_grants(db, access), None, member)
        audit(
            db,
            access,
            "membership.revoked",
            {
                "subject": member.subject,
                "membership_id": member.id,
                "role": member.role,
            },
        )
        db.delete(member)
    return {"ok": True}


def roster_stream(db, connection):
    return db.scalar(
        select(SyncStream).where(
            SyncStream.tenant_id == connection.tenant_id,
            SyncStream.store_id == connection.store_id,
            SyncStream.connection_id == connection.id,
            SyncStream.resource == USER_ROSTER,
        )
    )


def can_link(connection, stream):
    if (
        not roster_enabled(connection)
        or connection.paused
        or connection.status != "connected"
    ):
        return False
    interval = max(RESOURCES[USER_ROSTER].interval, connection.interval_seconds)
    return bool(
        stream
        and not stream.error
        and stream.last_success_at
        and stream.last_success_at >= now() - timedelta(seconds=2 * interval)
    )


def selected_erp_user(db, access, key):
    connection_id, _, _ = key.rpartition(":")
    connection = connection_for(db, access, connection_id)
    if not can_link(connection, roster_stream(db, connection)):
        raise HTTPException(
            409, "Atualize os usuários do ERP antes de vincular o acesso"
        )
    row = db.scalar(
        select(Record).where(
            *roster_scope(connection, DIRECTORY), Record.source_id == key
        )
    )
    if not row:
        raise HTTPException(409, "Este usuário não está ativo no ERP para esta loja")
    return connection, row


def erp_enrollment_email(db, connection, user_id):
    # Match the worker's connection lock without holding a row lock during token rotation.
    if not db.scalar(
        text("SELECT pg_try_advisory_xact_lock(:key)"),
        {"key": connection_lock_key(connection.id)},
    ):
        raise HTTPException(409, "Sincronização em andamento. Tente novamente.")
    db.refresh(connection)
    if connection.paused or connection.status != "connected":
        raise HTTPException(409, "A conexão com o Varejonline precisa estar ativa")
    try:
        with VarejonlineClient(connection.id) as client:
            user = client.fetch_one(RESOURCES[USER_ROSTER], user_id)
            profile = directory_item(user, connection.branch_id)
            if not profile or profile[0] != user_id:
                raise HTTPException(
                    409, "Este usuário não está ativo no ERP para esta loja"
                )
            third_party = user.get("terceiro")
            party_id = third_party.get("id") if isinstance(third_party, dict) else None
            if type(party_id) is not int or party_id <= 0:
                raise HTTPException(
                    409, "Vincule o cadastro da pessoa ao usuário no Varejonline"
                )
            party = client.fetch_one(RESOURCES["parties"], party_id)
    except RetryLater as error:
        raise HTTPException(
            503,
            "O Varejonline está ocupado. Tente novamente.",
            headers={"Retry-After": str(int(error.seconds))},
        ) from None
    except ERPError:
        raise HTTPException(
            502, "Não foi possível consultar o usuário no Varejonline"
        ) from None

    emails = party.get("emails")
    if (
        party.get("id") != party_id
        or party.get("excluido") is True
        or party.get("ativo") is False
    ):
        raise HTTPException(409, "Verifique o cadastro da pessoa no Varejonline")
    addresses = set()
    if isinstance(emails, list):
        for value in emails:
            if (
                isinstance(value, str)
                and re.fullmatch(EMAIL_PATTERN, value.strip())
                and len(value) <= 254
            ):
                try:
                    addresses.add(InvitationInput.normalized_email(value.strip()))
                except ValueError:
                    continue
    if len(addresses) != 1:
        raise HTTPException(
            409, "Cadastre um único e-mail válido para a pessoa no Varejonline"
        )
    return addresses.pop()


@router.post("/members/erp-users/enroll")
def enroll_erp_user(store_id: str, p: ErpEnrollmentInput, c=Depends(identity)):
    access = authorize(c, store_id, MANAGE)
    with tenant_session(access, write=True) as db:
        lock_store(db, access)
        allowed = actor_grants(db, access)
        check_grants(allowed, p)
        if p.role == "owner":
            raise HTTPException(
                422, "O acesso de proprietário é gerenciado no Franquiliza"
            )
        connection, erp_user = selected_erp_user(db, access, p.erp_user_key)
        linked = db.scalar(
            select(Membership).where(
                Membership.tenant_id == access.tenant_id,
                Membership.store_id == store_id,
                Membership.erp_user_key == p.erp_user_key,
            )
        )
        if linked:
            check_grants(allowed, None, linked)
            if p.subject == linked.subject:
                return {"ok": True}
            raise HTTPException(409, "Este usuário do ERP já tem acesso vinculado")

        name = erp_user.data["name"]
        invitation_sent = False
        if p.subject:
            member = store_member(db, access, p.subject)
            if (
                not member
                or member.erp_user_key
                or member.role == "owner"
                or member.subject == access.subject
            ):
                raise HTTPException(409, "Escolha um acesso disponível nesta loja")
            check_grants(allowed, None, member)
            member.name = name
            member.erp_user_key = p.erp_user_key
        else:
            user_id = erp_user.source_id.rsplit(":", 1)[-1]
            email = erp_enrollment_email(db, connection, user_id)
            enrollment = sha256(
                f"{access.tenant_id}/{store_id}/{p.erp_user_key}".encode()
            ).hexdigest()
            with httpx.Client(timeout=5, trust_env=False) as client:
                directory = MemberIdentity(client)
                account = directory.account_for(
                    email, name, p.username.lower(), erp_enrollment=enrollment
                )
                if store_member(db, access, account.subject):
                    raise HTTPException(
                        409, "Escolha a opção de vincular um acesso existente"
                    )
                member = Membership(
                    tenant_id=access.tenant_id,
                    store_id=store_id,
                    subject=account.subject,
                    name=name,
                    role=p.role,
                    permissions=p.permissions,
                    erp_user_key=p.erp_user_key,
                )
                db.add(member)
                db.flush()
                if account.needs_invitation:
                    directory.invite(account.subject)
                    invitation_sent = True
        audit(
            db,
            access,
            "membership.erp_linked",
            {
                "subject": member.subject,
                "role": member.role,
                "erp_user_key": p.erp_user_key,
                "invitation_sent": invitation_sent,
            },
        )
    return {"ok": True}


@router.post("/members")
def invite_member(store_id: str, p: InvitationInput, c=Depends(identity)):
    access = authorize(c, store_id, MANAGE)
    with tenant_session(access, write=True) as db:
        lock_store(db, access)
        allowed = actor_grants(db, access)
        check_grants(allowed, p)
        with httpx.Client(timeout=5, trust_env=False) as client:
            directory = MemberIdentity(client)
            account = directory.account_for(
                p.email, p.name, p.username.lower() if p.username else None
            )
            member = store_member(db, access, account.subject)
            check_grants(allowed, p, member)
            if member:
                if (member.role, set(member.permissions)) != (
                    p.role,
                    set(p.permissions),
                ):
                    raise HTTPException(
                        409,
                        "Esta conta já tem acesso. Use Editar acesso para alterá-lo.",
                    )
                return {"ok": True}
            db.add(
                Membership(
                    tenant_id=access.tenant_id,
                    store_id=store_id,
                    subject=account.subject,
                    name=p.name,
                    role=p.role,
                    permissions=p.permissions,
                )
            )
            db.flush()
            if account.needs_invitation:
                directory.invite(account.subject)
        audit(
            db,
            access,
            "membership.created",
            {
                "subject": account.subject,
                "role": p.role,
                "invitation_sent": account.needs_invitation,
            },
        )
    return {"ok": True}


@router.get("/members/erp-users")
def erp_users(store_id: str, c=Depends(identity)):
    access = authorize(c, store_id, MANAGE)
    with tenant_session(access) as db:
        connections = db.scalars(
            select(Connection)
            .where(
                Connection.tenant_id == access.tenant_id,
                Connection.store_id == store_id,
                Connection.provider == PROVIDER,
                Connection.branch_id != "",
            )
            .order_by(Connection.branch_id, Connection.id)
        ).all()
        linked_keys = set(
            db.scalars(select(Membership.erp_user_key).where(*member_scope(access)))
        )
        result = []
        for connection in connections:
            stream = roster_stream(db, connection)
            result.append(
                {
                    "id": connection.id,
                    "branch_id": connection.branch_id,
                    "paused": connection.paused,
                    "connected": connection.status == "connected",
                    "enabled": roster_enabled(connection),
                    "can_link": can_link(connection, stream),
                    "status": stream.status if stream else None,
                    "has_error": bool(stream and stream.error),
                    "last_sync": stream.last_success_at if stream else None,
                    "users": [
                        {
                            "key": row.source_id,
                            "name": row.data["name"],
                            "username": row.data.get("username"),
                            "external_id": row.source_id.rsplit(":", 1)[-1],
                        }
                        for row in db.scalars(
                            select(Record).where(*roster_scope(connection, DIRECTORY))
                        )
                        if row.source_id not in linked_keys
                    ],
                }
            )
        return result


@router.post("/members/erp-users/{connection_id}/sync", status_code=202)
def sync_erp_users(store_id: str, connection_id: str, c=Depends(identity)):
    access = authorize(c, store_id, MANAGE)
    with tenant_session(access, write=True) as db:
        connection = connection_for(db, access, connection_id, lock=True)
        if (
            not has_roster(connection)
            or connection.paused
            or connection.status != "connected"
        ):
            raise HTTPException(
                409, "A conexão ERP precisa estar ativa para sincronizar a equipe"
            )
        if not roster_enabled(connection):
            resources = connection.config.get("resources", DEFAULT_RESOURCES)
            connection.config = {
                **connection.config,
                "resources": [*resources, USER_ROSTER],
            }
        queue_stream_refresh(db, connection, USER_ROSTER, full_refresh=True)
        audit(
            db,
            access,
            "membership.erp_sync_requested",
            {"connection_id": connection_id},
        )
    return {"ok": True}
