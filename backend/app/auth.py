import os
from dataclasses import dataclass
from functools import lru_cache
import jwt
from fastapi import Header, HTTPException
from sqlalchemy import select
from .db import Session, Membership, Store, Tenant
from .bi.catalog import PERMISSIONS as BI_PERMISSIONS, ROLE_GRANTS

ROLES = {
    "owner": {"*"},
    "manager": {
        "crm:read",
        "crm:manage",
        "crm:enrich",
        "dashboard:read",
        "catalog:read",
        "catalog:write",
        "storefront_analytics:read",
        "receiving:read",
        "receiving:write",
        "queue:read",
        "queue:write",
        "shifts:read",
        "shifts:write",
        "attendance:read",
        "attendance:write",
        "attendance:correct",
        "team:read",
        "targets:write",
        "store:read",
        "store:write",
    },
    "coordinator": {
        "dashboard:read",
        "queue:read",
        "queue:write",
        "shifts:read",
        "shifts:write",
        "attendance:read",
        "attendance:self",
        "team:read",
    },
    "salesperson": {
        "crm:read",
        "dashboard:self",
        "catalog:read",
        "queue:read",
        "queue:self",
        "shifts:self",
        "attendance:self",
    },
    "operations": {
        "catalog:read", "queue:read", "shifts:read", "attendance:self",
        "receiving:read", "receiving:write",
    },
    "procurement": {
        "catalog:read", "dashboard:read", "attendance:self",
        "receiving:read", "receiving:write", "receiving:terms",
    },
}
for _role, _grants in ROLE_GRANTS.items():
    ROLES.setdefault(_role, set()).update(_grants)
ROLES["procurement"].update({"seasonal:read", "seasonal:write"})


@lru_cache
def keys():
    return jwt.PyJWKClient(os.environ["OIDC_JWKS_URL"])


def identity(authorization: str = Header(default="")) -> dict:
    token = authorization.removeprefix("Bearer ")
    if (
        os.getenv("ALLOW_DEMO_AUTH") == "true"
        and token == os.getenv("DEMO_TOKEN")
        and token
    ):
        return {"sub": "demo-owner", "name": "Rafael Machado", "platform_admin": True}
    try:
        claims = jwt.decode(
            token,
            keys().get_signing_key_from_jwt(token).key,
            algorithms=["RS256"],
            audience=os.environ["OIDC_AUDIENCE"],
            issuer=os.environ["OIDC_ISSUER"],
            options={"require": ["exp", "sub", "iss", "aud"]},
        )
        claims["platform_admin"] = "platform-admin" in claims.get(
            "realm_access", {}
        ).get("roles", [])
        return claims
    except Exception:
        raise HTTPException(401, "Sessão inválida ou expirada")


@dataclass
class Access:
    tenant_id: str
    store_id: str
    subject: str
    role: str
    own_only: bool


PERMISSIONS = {
    "crm:read": "Consultar carteira e operar conversas atribuídas",
    "crm:manage": "Gerenciar carteira, equipe, políticas e canais de relacionamento",
    "crm:enrich": "Consultar dados cadastrais complementares de clientes autorizados",
    "erp:read": "Consultar inventário, documentos e financeiro do ERP",
    "dashboard:read": "Ver resultados da loja",
    "dashboard:self": "Ver apenas os próprios resultados",
    "targets:write": "Definir metas de vendas",
    "catalog:read": "Consultar produtos",
    "catalog:write": "Publicar produtos",
    "storefront_analytics:read": "Consultar atividade da vitrine pública",
    "receiving:read": "Consultar conferência de compras e estoque",
    "receiving:write": "Conferir pedidos, notas fiscais e volumes",
    "receiving:terms": "Consultar e definir condições de pagamento da compra",
    "queue:read": "Consultar fila de atendimento",
    "queue:write": "Gerenciar atendimentos da equipe",
    "queue:self": "Gerenciar apenas os próprios atendimentos",
    "shifts:read": "Consultar escalas da equipe",
    "shifts:write": "Planejar e publicar escalas",
    "shifts:self": "Consultar apenas os próprios turnos",
    "attendance:read": "Consultar presença da equipe",
    "attendance:write": "Registrar presença",
    "attendance:correct": "Corrigir registros de presença da equipe",
    "attendance:self": "Consultar e registrar a própria presença",
    "team:read": "Consultar colaboradores da loja",
    "members:write": "Gerenciar acessos e permissões",
    "connections:write": "Gerenciar conexões ERP",
    "store:read": "Consultar configurações da loja",
    "store:write": "Editar configurações da loja",
    "seasonal:read": "Simular compras sazonais e consultar custos, margens e rascunhos",
    "seasonal:write": "Salvar rascunhos de compras sazonais",
}
MODULES = {
    "crm": "dashboard",
    "dashboard": "dashboard",
    "targets": "dashboard",
    "catalog": "catalog",
    "storefront_analytics": "catalog",
    "receiving": "catalog",
    "queue": "queue",
    "shifts": "shifts",
    "attendance": "shifts",
    "seasonal": "catalog",
}
SELF_ACTIONS = {
    "bi_sales:read",
    "dashboard:read",
    "shifts:read",
    "attendance:read",
    "attendance:write",
    "queue:read",
    "queue:write",
}
PERMISSIONS.update(BI_PERMISSIONS)
MODULES.update({permission.split(":")[0]: "dashboard" for permission in BI_PERMISSIONS})


def effective_permissions(memberships, tenant_id, store_id, modules):
    grants = set()
    for m in memberships:
        if m.active and m.tenant_id == tenant_id and m.store_id in (None, store_id):
            grants.update(ROLES.get(m.role, set()))
            grants.update(m.permissions)
    if "*" in grants:
        grants = set(PERMISSIONS)
    return sorted(
        p
        for p in grants
        if p in PERMISSIONS
        and (
            MODULES.get(p.split(":")[0]) is None or MODULES[p.split(":")[0]] in modules
        )
    )


def store_access(claims, store_id):
    """Resolve current membership and module-filtered grants once per BFF request."""
    with Session() as db:
        store = db.get(Store, store_id)
        if not store:
            raise HTTPException(404, "Loja não encontrada")
        memberships = db.scalars(
            select(Membership).where(
                Membership.subject == claims["sub"],
                Membership.tenant_id == store.tenant_id,
                Membership.active.is_(True),
            )
        ).all()
        scoped = [m for m in memberships if m.store_id in (None, store_id)]
        grants = effective_permissions(
            scoped, store.tenant_id, store_id, db.get(Tenant, store.tenant_id).modules
        )
        role = next(
            (m.role for m in scoped if m.role == "owner"),
            scoped[0].role if scoped else "",
        )
        if scoped:
            return Access(
                store.tenant_id, store_id, claims["sub"], role, False
            ), frozenset(grants)
    raise HTTPException(403, "Sem permissão para esta ação")


def authorize(claims, store_id, permission):
    access, grants = store_access(claims, store_id)
    if permission in grants:
        return access
    if permission in SELF_ACTIONS and permission.split(":")[0] + ":self" in grants:
        access.own_only = True
        return access
    raise HTTPException(403, "Sem permissão para esta ação")
