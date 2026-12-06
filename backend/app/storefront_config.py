"""Storefront configuration reads and writes through scoped policy records."""

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import ValidationError
from sqlalchemy import select

from .auth import authorize, identity
from .db import Event, Record, Store, now, tenant_session
from .integrations.policies import ParentDiscount, StorefrontDisplay, save_policy
from .operations import audit, lock_store
from .storefront_order import policy_date, policy_rows, score_config

router = APIRouter(prefix="/api/v1/stores/{store_id}/storefront")


def display_settings(store):
    settings = store.settings.get("storefront", {})
    return StorefrontDisplay.model_validate(
        {
            key: settings[key]
            for key in StorefrontDisplay.model_fields
            if key in settings
        }
    )


@router.get("/merchandising")
def merchandising_settings(store_id: str, response: Response, c=Depends(identity)):
    access = authorize(c, store_id, "catalog:write")
    response.headers["Cache-Control"] = "no-store"
    with tenant_session(access) as db:
        store = db.get(Store, store_id)
        records = db.scalars(
            policy_rows(store, "ranking_profile", "ranking_schedule").order_by(
                Record.updated_at.desc(), Record.id
            )
        ).all()
        return {
            "display": display_settings(store),
            "profiles": [
                {**row.data, "id": row.source_id}
                for row in records
                if row.kind == "ranking_profile"
                and score_config(row.data.get("config"))
            ],
            "schedules": [
                {**row.data, "id": row.source_id}
                for row in records
                if row.kind == "ranking_schedule"
                and score_config(row.data.get("config"))
            ],
        }


@router.patch("/display")
def update_display(store_id: str, patch: dict, c=Depends(identity)):
    access = authorize(c, store_id, "catalog:write")
    with tenant_session(access, write=True) as db:
        store = lock_store(db, access)
        try:
            value = StorefrontDisplay.model_validate(
                {**display_settings(store).model_dump(), **patch}
            )
        except ValidationError:
            raise HTTPException(422, "Configuração da vitrine inválida.") from None
        if (
            "default_sort" in patch or "default_profile_id" in patch
        ) and value.default_sort == "merchandising":
            profile = db.scalar(
                policy_rows(store, "ranking_profile").where(
                    Record.source_id == value.default_profile_id
                )
            )
            if (
                not profile
                or profile.data.get("archived")
                or not score_config(profile.data.get("config"))
            ):
                raise HTTPException(422, "Selecione um perfil disponível.")
        current = store.settings.get("storefront", {})
        data = {**current, **value.model_dump(mode="json")}
        if current != data:
            store.settings = {**store.settings, "storefront": data}
            audit(
                db, access, "storefront.display_updated", value.model_dump(mode="json")
            )
    return {"ok": True}


def discount_status(discount, clock):
    if discount.get("canceled"):
        return "canceled"
    start = policy_date(discount.get("starts_at"))
    end = policy_date(discount.get("expires_at"))
    if not start or not end or clock >= end:
        return "expired"
    return "scheduled" if clock < start else "active"


@router.get("/discounts")
def read_discounts(store_id: str, response: Response, c=Depends(identity)):
    access = authorize(c, store_id, "catalog:write")
    response.headers["Cache-Control"] = "no-store"
    clock = now()
    with tenant_session(access) as db:
        store = db.get(Store, store_id)
        entries = [
            {**row.data, "status": discount_status(row.data, clock)}
            for row in db.scalars(
                policy_rows(store, "parent_discount")
                .order_by(Record.updated_at.desc(), Record.id)
                .limit(500)
            )
        ]
        history = [
            {**row.data["data"], "event_id": row.id, "saved_at": row.created_at}
            for row in db.scalars(
                select(Event)
                .where(
                    Event.tenant_id == access.tenant_id,
                    Event.store_id == store_id,
                    Event.kind == "policy.parent_discount",
                )
                .order_by(Event.created_at.desc(), Event.id.desc())
                .limit(50)
            )
        ]
    return {"discounts": entries, "history": history}


@router.put("/discounts")
def update_discount(store_id: str, value: ParentDiscount, c=Depends(identity)):
    access = authorize(c, store_id, "catalog:write")
    reference = value.reference.strip()
    if not reference:
        raise HTTPException(422, "Informe a referência do ERP.")
    return save_policy(
        access,
        "parent_discount",
        reference,
        value.model_copy(update={"reference": reference}),
    )
