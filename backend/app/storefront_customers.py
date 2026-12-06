"""Public, device-scoped likes and a consented store marketing list."""

import hashlib
import hmac
import os
import re
import secrets
from typing import Annotated, Literal

from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    Path,
    Query,
    Request,
    Response,
)
from pydantic import BaseModel, Field, TypeAdapter, ValidationError
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.dialects.postgresql import distinct_on
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from .auth import authorize, identity
from .db import Session, Store, now, tenant_session
from .integrations.client import decrypt_credentials, encrypt_credentials
from .storefront_analytics import IngressLimit
from .storefront_analytics_limits import spend
from .storefront_customer_models import StorefrontCustomer as Customer
from .storefront_customer_models import StorefrontLike as Like
from .storefront_inventory import store_connections
from .storefront_paging import group_key

router = APIRouter(prefix="/api/v1")
gate = IngressLimit()
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")


class Registration(BaseModel):
    operation: Literal["register"]
    phone: str = Field(max_length=30)
    name: str | None = Field(default=None, max_length=100)
    marketing: bool


class Forget(BaseModel):
    operation: Literal["forget"]


class Favorite(BaseModel):
    operation: Literal["like"]
    sku: str = Field(min_length=1, max_length=200)
    liked: bool


payload = TypeAdapter(
    Annotated[Registration | Forget | Favorite, Field(discriminator="operation")]
)


def scoped(model, store):
    return model.tenant_id == store.tenant_id, model.store_id == store.id


def customer_for(db, store, token, *, lock=False, allow_unsubscribed=False):
    if not token or not TOKEN.fullmatch(token):
        raise HTTPException(401, "Informe seu celular para curtir peças.")
    key = hashlib.sha256(token.encode()).hexdigest()
    customer = db.get(Customer, (store.tenant_id, store.id, key), with_for_update=lock)
    if customer is None or (customer.unsubscribed_at and not allow_unsubscribed):
        raise HTTPException(401, "Informe seu celular para curtir peças.")
    return customer


def customer_likes(db, store, token):
    return active_likes(db, store, customer_for(db, store, token))


def active_likes(db, store, customer):
    return set(
        db.scalars(
            select(Like.product).where(
                *scoped(Like, store),
                Like.device == customer.device,
                Like.unliked_at.is_(None),
            )
        )
    )


def normalize_phone(raw):
    digits = re.sub(r"[ +().-]", "", raw)
    if len(digits) == 11:
        digits = "55" + digits
    if not re.fullmatch(r"55[1-9]{2}9[0-9]{8}", digits, re.ASCII):
        raise HTTPException(422, "Informe um celular brasileiro com DDD.")
    return "+" + digits


def operate(slug, value, token):
    from .integrations.catalog import read_catalog
    from .storefront import _local_storefront_products, asset_prefix, public_store_scope
    from .storefront_presentation import presentation_for

    clock = now()
    with Session.begin() as db:
        store = public_store_scope(db, slug)
        scope = {"tenant_id": store.tenant_id, "store_id": store.id}
        if isinstance(value, Registration):
            phone = normalize_phone(value.phone)
            name = (value.name or "").strip() or None
            key = hmac.new(
                os.environ["CREDENTIAL_KEY"].encode(),
                f"storefront:{store.id}:{phone}".encode(),
                hashlib.sha256,
            ).hexdigest()
            hour = clock.replace(minute=0, second=0, microsecond=0)
            if not spend(db, "registration:store:" + store.id, hour, 600) or not spend(
                db, "registration:phone:" + key, hour, 10
            ):
                raise HTTPException(429, "Tente novamente mais tarde.")
            token = secrets.token_urlsafe(32)
            db.add(
                Customer(
                    **scope,
                    device=hashlib.sha256(token.encode()).hexdigest(),
                    phone_key=key,
                    phone_encrypted=encrypt_credentials(phone),
                    name_encrypted=encrypt_credentials(name) if name else None,
                    marketing_at=clock if value.marketing else None,
                )
            )
            return {"token": token, "phone": phone, "name": name, "likes": []}

        customer = customer_for(
            db, store, token, lock=True, allow_unsubscribed=isinstance(value, Forget)
        )
        keys = (*scoped(Like, store), Like.device == customer.device)
        if isinstance(value, Forget):
            if customer.unsubscribed_at is None:
                customer.unsubscribed_at = clock
                db.execute(
                    update(Like)
                    .where(*keys, Like.unliked_at.is_(None))
                    .values(unliked_at=clock)
                )
            return {"ok": True}

        presentation = presentation_for(db, store)
        connections = store_connections(db, store)
        if connections:
            products = read_catalog(
                db,
                store,
                connections,
                storefront=True,
                presentation=presentation,
                record_ids=[value.sku],
                clock=clock,
            )["products"]
        else:
            products = _local_storefront_products(
                db,
                store,
                asset_prefix(db, store),
                presentation,
                False,
                ids=[value.sku],
            )
        if not products:
            raise HTTPException(404, "Esta peça não está disponível.")
        item = products[0]
        product = group_key(item)
        like = db.get(Like, (store.tenant_id, store.id, customer.device, product))
        if value.liked and (like is None or like.unliked_at is not None):
            if (
                db.scalar(
                    select(func.count())
                    .select_from(Like)
                    .where(*keys, Like.unliked_at.is_(None))
                )
                >= 500
            ):
                raise HTTPException(409, "Você atingiu o limite de peças curtidas.")
            if like is None:
                db.add(
                    Like(
                        **scope,
                        device=customer.device,
                        product=product,
                        name=" · ".join(
                            filter(
                                None,
                                [
                                    item.get("name") or "Produto",
                                    item.get("variant_summary"),
                                ],
                            )
                        )[:200],
                        created_at=clock,
                    )
                )
            else:
                like.unliked_at = None
        elif not value.liked and like is not None and like.unliked_at is None:
            like.unliked_at = clock
        return {"product": product, "liked": value.liked}


@router.post("/public/stores/{slug}/customer")
async def customer_action(
    slug: str,
    request: Request,
    response: Response,
    x_storefront_customer: str = Header(""),
):
    response.headers["Cache-Control"] = "no-store"
    if request.headers.get("sec-fetch-site") != "same-origin":
        raise HTTPException(403)
    if not gate.take():
        raise HTTPException(429)
    data = bytearray()
    try:
        async for chunk in request.stream():
            if len(data) + len(chunk) > 2048:
                raise HTTPException(413)
            data.extend(chunk)
    except ClientDisconnect:
        raise HTTPException(400) from None
    try:
        value = payload.validate_json(data)
    except ValidationError:
        raise HTTPException(422, "Confira os dados informados.") from None
    return await run_in_threadpool(operate, slug, value, x_storefront_customer)


@router.get("/public/stores/{slug}/customer")
def read_customer(
    slug: str, response: Response, x_storefront_customer: str = Header("")
):
    from .storefront import public_store_scope

    response.headers["Cache-Control"] = "no-store"
    with Session() as db:
        store = public_store_scope(db, slug)
        customer = customer_for(db, store, x_storefront_customer)
        return {
            "name": customer_name(customer),
            "likes": sorted(active_likes(db, store, customer)),
        }


def customer_name(customer):
    return (
        decrypt_credentials(customer.name_encrypted)
        if customer.name_encrypted
        else None
    )


def has_contact_record():
    return or_(
        Customer.marketing_at.is_not(None), Customer.unsubscribed_at.is_not(None)
    )


def contact_product_likes(store):
    # A phone contributes at most one observation per product. Any active
    # device keeps the phone's like active until that device removes it.
    return (
        select(
            Customer.phone_key,
            Like.product,
            func.max(Like.name).label("name"),
            func.bool_or(Like.unliked_at.is_(None)).label("liked"),
        )
        .select_from(Like)
        .join(
            Customer,
            and_(
                Customer.tenant_id == Like.tenant_id,
                Customer.store_id == Like.store_id,
                Customer.device == Like.device,
            ),
        )
        .where(*scoped(Like, store))
        .group_by(Customer.phone_key, Like.product)
    )


@router.get("/stores/{store_id}/storefront/interests")
def interests(
    store_id: str,
    response: Response,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    c=Depends(identity),
):
    access = authorize(c, store_id, "storefront_analytics:read")
    response.headers["Cache-Control"] = "no-store"
    with tenant_session(access) as db:
        store = db.get(Store, store_id)
        contacts = db.scalars(
            select(Customer)
            .where(*scoped(Customer, store), has_contact_record())
            .ext(distinct_on(Customer.phone_key))
            .order_by(
                Customer.phone_key,
                func.coalesce(Customer.unsubscribed_at, Customer.marketing_at).desc(),
                Customer.unsubscribed_at.desc().nulls_last(),
                Customer.device,
            )
            .limit(26)
            .offset((page - 1) * 25)
        ).all()
        counts = {}
        if contacts:
            history = (
                contact_product_likes(store)
                .where(Customer.phone_key.in_([row.phone_key for row in contacts[:25]]))
                .subquery()
            )
            counts = dict(
                db.execute(
                    select(
                        history.c.phone_key, func.count().filter(history.c.liked)
                    ).group_by(history.c.phone_key)
                ).all()
            )
        top = []
        if page == 1:
            history = contact_product_likes(store).subquery()
            liked = func.count().filter(history.c.liked)
            top = db.execute(
                select(func.max(history.c.name), liked, func.count() - liked)
                .group_by(history.c.product)
                .order_by(liked.desc(), history.c.product)
                .limit(20)
            ).all()
        return {
            "products": [
                {"name": name, "likes": likes, "unlikes": unlikes}
                for name, likes, unlikes in top
            ],
            "contacts": [
                {
                    "id": row.phone_key,
                    "name": customer_name(row),
                    "phone": decrypt_credentials(row.phone_encrypted),
                    "consented_at": row.marketing_at,
                    "unsubscribed_at": row.unsubscribed_at,
                    "likes": counts.get(row.phone_key, 0),
                }
                for row in contacts[:25]
            ],
            "next_page": page + 1 if len(contacts) > 25 else None,
        }


@router.get("/stores/{store_id}/storefront/interests/{contact_id}")
def contact_interests(
    store_id: str,
    contact_id: Annotated[str, Path(pattern=r"^[a-f0-9]{64}$")],
    response: Response,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    c=Depends(identity),
):
    access = authorize(c, store_id, "storefront_analytics:read")
    response.headers["Cache-Control"] = "no-store"
    with tenant_session(access) as db:
        store = db.get(Store, store_id)
        if (
            db.scalar(
                select(Customer.device)
                .where(
                    *scoped(Customer, store),
                    Customer.phone_key == contact_id,
                    has_contact_record(),
                )
                .limit(1)
            )
            is None
        ):
            raise HTTPException(404, "Contato não encontrado.")
        history = (
            contact_product_likes(store)
            .where(Customer.phone_key == contact_id)
            .subquery()
        )
        products = db.execute(
            select(history.c.product, history.c.name, history.c.liked)
            .order_by(history.c.name, history.c.product)
            .limit(26)
            .offset((page - 1) * 25)
        ).all()
        return {
            "products": [
                {"id": product, "name": name, "liked": liked}
                for product, name, liked in products[:25]
            ],
            "next_page": page + 1 if len(products) > 25 else None,
        }
