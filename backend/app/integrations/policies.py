"""Typed local policies kept separate from replaceable ERP observations."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import func, select, or_
from sqlalchemy.dialects.postgresql import insert
from ..auth import authorize, identity
from ..db import (
    Membership,
    Record,
    Session,
    StorefrontBrand,
    StorefrontBrandImage,
    StorefrontBrandMedia,
    StorefrontGalleryImage,
    Store,
    tenant_session,
    now,
)
from ..brand_media_key import brand_media_actor
from ..storefront import BRAND_PATTERN
from ..storefront_order import SCORE_ALGORITHM, score_config
from ..storefront_merchandising import ALGORITHM as MERCHANDISING_ALGORITHM
from .industry_profiles import projection_profiles
from ..catalog_configuration import CatalogRules, catalog_rules
from ..storefront_media import (
    BRAND_IMAGE_PATH, ROLE_PRIORITY, STORE_GALLERY_PATH, configured_image,
    photo_priority, store_gallery_image,
)
from .api import row_data
from .catalog import safe_image, media_key
from .extensions import Extensions

router = APIRouter(prefix="/api/v1/stores/{store_id}/policies")
brand_router = APIRouter(prefix="/api/v1/admin/storefront/brands/{brand_id}/policies")
Brand = Annotated[str, Path(max_length=60, pattern=BRAND_PATTERN)]


class Timed(BaseModel):
    model_config = ConfigDict(extra="forbid")
    starts_at: datetime
    expires_at: datetime

    @model_validator(mode="after")
    def valid_window(self):
        if (
            self.starts_at.tzinfo is None
            or self.expires_at.tzinfo is None
            or self.starts_at >= self.expires_at
        ):
            raise ValueError("A valid timezone-aware interval is required")
        return self


class ParentDiscount(Timed):
    reference: str = Field(min_length=1, max_length=100)
    percent: Decimal = Field(gt=0, le=100, max_digits=5, decimal_places=2)
    reapplied_from: str | None = Field(default=None, max_length=100)
    canceled: bool = False


class MediaPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reference: str = Field(min_length=1, max_length=100)
    selector: dict[str, str] = Field(default_factory=dict, max_length=20)
    images: list[str] = Field(default_factory=list, max_length=20)
    photo_roles: dict[str, Literal["model", "complete", "part"]] = Field(default_factory=dict, max_length=20)
    provenance: Literal["erp", "franchisor", "catalog", "manual"]
    approved: bool = False
    checked_at: datetime


    @model_validator(mode="after")
    def validate_photo_roles(self):
        if not self.photo_roles.keys() <= set(self.images):
            raise ValueError("Classifique somente fotos da galeria")
        return self


class ProductMedia(MediaPolicy):
    @field_validator("images")
    @classmethod
    def safe_images(cls, values):
        if any(not (v.startswith("https://") or STORE_GALLERY_PATH.fullmatch(v)) for v in values):
            raise ValueError("Use approved HTTPS/local media URLs")
        return values


class BrandMedia(MediaPolicy):
    videos: list[str] = Field(default_factory=list, max_length=10)

    @field_validator("reference")
    @classmethod
    def normalize_reference(cls, value):
        value = value.strip().upper()
        if not value or len(value) > 100:
            raise ValueError("Referência inválida")
        return value

    @model_validator(mode="after")
    def validate_gallery(self):
        if not self.images and not self.videos:
            raise ValueError("Informe uma imagem ou vídeo")
        if any(
            not 1 <= len(k) <= 100 or not 1 <= len(v) <= 100
            for k, v in self.selector.items()
        ):
            raise ValueError("Seletor de mídia inválido")
        return self


def remote_media(url):
    return url.startswith("https://") and safe_image(url)


@brand_router.get("/product_media")
def brand_media_summary(brand_id: Brand, c=Depends(brand_media_actor)):
    with Session() as db:
        if not db.get(StorefrontBrand, brand_id):
            raise HTTPException(404, "Marca não encontrada")
        galleries = db.scalar(
            select(func.count())
            .select_from(StorefrontBrandMedia)
            .where(StorefrontBrandMedia.brand_id == brand_id)
        )
        images = db.scalar(
            select(func.count())
            .select_from(StorefrontBrandImage)
            .where(StorefrontBrandImage.brand_id == brand_id)
        )
    return {"galleries": galleries, "managed_images": images}


def materialized_policy(policy, replacements, media):
    photos = list(dict.fromkeys(replacements.get(url, url) for url in policy.images))
    roles = {}
    priorities = {priority: role for role, priority in ROLE_PRIORITY.items()}
    for url in policy.images:
        path = replacements.get(url, url)
        priority = photo_priority(url, policy.photo_roles, media)
        if (role := priorities.get(priority)) and (
            path not in roles or ROLE_PRIORITY[roles[path]] > priority
        ):
            roles[path] = role
    return policy.model_copy(update={"images": photos, "photo_roles": roles})


def materialize_brand_media(brand_id, policies, subject):
    from ..storefront_assets import materialize_image, save_brand_image

    with Session() as db:
        brand = db.get(StorefrontBrand, brand_id)
        if not brand:
            raise HTTPException(404, "Marca não encontrada")
        media = CatalogRules.model_validate(brand.catalog_behavior or {}).media
    remote = set()
    for policy in policies:
        for url in policy.images:
            path = BRAND_IMAGE_PATH.fullmatch(url)
            if path and path[1] == brand_id:
                continue
            if not remote_media(url) and not configured_image(url, media):
                raise HTTPException(422, "Imagem fora das origens autorizadas")
            remote.add(url)
    if not remote:
        return policies
    replacements = {
        url: save_brand_image(brand_id, materialize_image(url), subject)["image"]
        for url in sorted(remote)
    }
    return [materialized_policy(policy, replacements, media) for policy in policies]


def materialize_store_media(access, value):
    from ..storefront_assets import materialize_image, save_gallery_image

    remote = set()
    with tenant_session(access) as db:
        store = db.get(Store, access.store_id)
        media = catalog_rules(db, store).media
        for url in value.images:
            if fingerprint := store_gallery_image(url, store.slug):
                if db.get(StorefrontGalleryImage, (store.id, fingerprint)) is None:
                    raise HTTPException(422, "Imagem gerenciada não encontrada")
            elif remote_media(url) or configured_image(url, media):
                remote.add(url)
            else:
                raise HTTPException(422, "Imagem fora das origens autorizadas")
    if not remote:
        return value
    # Upload each immutable blob outside the policy transaction.
    replacements = {}
    for url in sorted(remote):
        content = materialize_image(url)
        with tenant_session(access, write=True) as db:
            store = db.get(Store, access.store_id)
            replacements[url] = save_gallery_image(db, store, content)
    return materialized_policy(value, replacements, media)


@brand_router.put("/product_media")
def put_brand_media(
    brand_id: Brand,
    policies: Annotated[list[BrandMedia], Field(min_length=1, max_length=100)],
    c=Depends(brand_media_actor),
):
    for policy in policies:
        if policy.checked_at.utcoffset() is None:
            raise HTTPException(422, "Informe o fuso horário")
        for url in policy.videos:
            if not remote_media(url) or not urlsplit(url).path.lower().endswith((".mp4", ".webm")):
                raise HTTPException(422, "Use vídeos MP4 ou WebM de uma origem autorizada")
    if len({(p.reference, media_key(p.reference, p.selector)) for p in policies}) != len(policies):
        raise HTTPException(422, "Galeria duplicada")

    policies = materialize_brand_media(brand_id, policies, c["sub"])
    entries = {}
    digests = set()
    for policy in policies:
        key = (
            policy.reference,
            media_key(policy.reference, policy.selector).rsplit(":", 1)[1],
        )
        for url in policy.images:
            managed = BRAND_IMAGE_PATH.fullmatch(url)
            if not managed or managed[1] != brand_id:
                raise HTTPException(422, "Imagem fora das origens autorizadas")
            digests.add(managed[2])
        entries[key] = policy.model_dump(mode="json", exclude={"photo_roles"} if not policy.photo_roles else None)
    with Session.begin() as db:
        # Serialize catalog imports and edits to this brand.
        brand = db.get(StorefrontBrand, brand_id, with_for_update=True)
        if not brand:
            raise HTTPException(404, "Marca não encontrada")
        if (
            digests
            and set(
                db.scalars(
                    select(StorefrontBrandImage.digest).where(
                        StorefrontBrandImage.brand_id == brand_id,
                        StorefrontBrandImage.digest.in_(digests),
                    )
                )
            )
            != digests
        ):
            raise HTTPException(422, "Imagem gerenciada não encontrada")
        existing = {
            (item.reference, item.selector_key): item.data
            for item in db.scalars(
                select(StorefrontBrandMedia).where(
                    StorefrontBrandMedia.brand_id == brand_id,
                    StorefrontBrandMedia.reference.in_({ref for ref, _ in entries}),
                )
            )
        }
        timestamp = now()
        changes = [
            dict(
                brand_id=brand_id,
                reference=reference,
                selector_key=key,
                data=data,
                subject=c["sub"],
                updated_at=timestamp,
            )
            for (reference, key), data in entries.items()
            if existing.get((reference, key)) != data
        ]
        if changes:
            from ..storefront_index import queue_brand_catalog_refresh

            queue_brand_catalog_refresh(db, brand_id)
            stmt = insert(StorefrontBrandMedia).values(changes)
            db.execute(
                stmt.on_conflict_do_update(
                    index_elements=["brand_id", "reference", "selector_key"],
                    set_={
                        "data": stmt.excluded.data,
                        "subject": stmt.excluded.subject,
                        "updated_at": stmt.excluded.updated_at,
                    },
                )
            )
    return {"galleries": len(entries), "changed": len(changes)}


class RankingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    weights: dict[str, float]
    algorithm: str = Field(default="weighted", min_length=1, max_length=100)
    parameters: dict = Field(default_factory=dict, max_length=100)
    context: dict = Field(default_factory=dict, max_length=100)
    diversity_limits: dict[str, int] = Field(default_factory=dict, max_length=50)
    extensions: Extensions = Field(default_factory=dict)

    @model_validator(mode="after")
    def valid(self):
        import math

        if (
            not 1 <= len(self.weights) <= 50
            or any(not 1 <= len(k) <= 100 for k in self.weights)
            or any(
                not math.isfinite(v) or not 0 <= v <= 100 for v in self.weights.values()
            )
            or sum(self.weights.values()) <= 0
            or any(not 1 <= v <= 1000 for v in self.diversity_limits.values())
        ):
            raise ValueError(
                "Provide finite nonnegative weights and positive diversity limits"
            )
        if self.algorithm in (
            SCORE_ALGORITHM,
            MERCHANDISING_ALGORITHM,
        ) and not score_config(self.model_dump()):
            raise ValueError("Critérios de ordenação inválidos")
        return self


class RankingProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)
    config: RankingConfig
    archived: bool = False


class RankingSchedule(Timed):
    profile_id: str = Field(min_length=1, max_length=100)
    canceled: bool = False


class DailyTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")
    daily_value: Decimal = Field(ge=0, max_digits=20, decimal_places=8)
    valid_until: date


class IdentityLink(BaseModel):
    model_config = ConfigDict(extra="forbid")
    connection_id: str = Field(min_length=1, max_length=100)
    resource: Literal["sellers", "parties"] = "sellers"
    external_id: str = Field(min_length=1, max_length=100)
    subject: str = Field(min_length=1, max_length=200)


class StorefrontDisplay(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: str = Field(default="", max_length=120)
    show_prices: bool = True
    default_sort: Literal[
        "stock-desc",
        "name",
        "best-sellers",
        "price-asc",
        "price-desc",
        "newest",
        "discount-desc",
        "merchandising",
    ] = "stock-desc"
    greeting: str = Field(
        default="Olá! Gostaria de consultar estes itens:", max_length=300
    )
    default_profile_id: str | None = Field(default=None, max_length=100)


class StorefrontSettings(StorefrontDisplay):
    price_list_external_id: str | None = Field(default=None, max_length=100)
    catalog_profile: str | None = Field(default=None, max_length=60)
    context: dict = Field(default_factory=dict, max_length=100)
    extensions: Extensions = Field(default_factory=dict)

    @field_validator("catalog_profile")
    @classmethod
    def validate_projection(cls, value):
        if value not in (None, "generic", "configured") and value not in projection_profiles():
            raise ValueError("Perfil de catálogo desconhecido.")
        return value



SCHEMAS = {
    "storefront_settings": StorefrontSettings,
    "parent_discount": ParentDiscount,
    "product_media": ProductMedia,
    "ranking_profile": RankingProfile,
    "ranking_schedule": RankingSchedule,
    "daily_target": DailyTarget,
    "erp_identity_link": IdentityLink,
}


@router.get("/{kind}")
def read_policies(store_id: str, kind: str, c=Depends(identity)):
    if kind not in SCHEMAS:
        raise HTTPException(404)
    access = authorize(
        c,
        store_id,
        "connections:write"
        if kind == "erp_identity_link"
        else "targets:write"
        if kind == "daily_target"
        else "catalog:write",
    )
    with tenant_session(access) as db:
        rows = db.scalars(
            select(Record)
            .where(
                Record.tenant_id == access.tenant_id,
                Record.store_id == store_id,
                Record.kind == kind,
            )
            .order_by(Record.id)
            .limit(500)
        ).all()
        return {"items": [row_data(row) for row in rows]}


@router.put("/{kind}/{key}")
def put_policy(store_id: str, kind: str, key: str, payload: dict, c=Depends(identity)):
    if kind not in SCHEMAS:
        raise HTTPException(404)
    if not 1 <= len(key) <= 200:
        raise HTTPException(422)
    access = authorize(
        c,
        store_id,
        "connections:write"
        if kind == "erp_identity_link"
        else "targets:write"
        if kind == "daily_target"
        else "catalog:write",
    )
    try:
        value = SCHEMAS[kind].model_validate(payload)
    except ValueError:
        raise HTTPException(422, "Política inválida") from None
    if kind == "product_media":
        if key != media_key(value.reference, value.selector):
            raise HTTPException(422, "Referência divergente")
        value = materialize_store_media(access, value)
    return save_policy(access, kind, key, value)


def save_policy(access, kind, key, value):
    store_id = access.store_id
    with tenant_session(access, write=True) as db:
        from ..main import audit, lock_store

        store = lock_store(db, access)
        row = db.scalar(
            select(Record).where(
                Record.tenant_id == access.tenant_id,
                Record.store_id == store_id,
                Record.kind == kind,
                Record.source_id == key,
            )
        )
        data = value.model_dump(mode="json")
        if kind == "product_media":
            from ..storefront_index import queue_catalog_refresh

            if not row or row.data != data:
                queue_catalog_refresh(db, store.tenant_id, store.id)
        if kind == "storefront_settings":
            store.settings = {**store.settings, "storefront": data}
        if kind == "parent_discount" and key != value.reference:
            raise HTTPException(422, "Referência divergente")
        if kind == "product_media" and key != media_key(
            value.reference, value.selector
        ):
            raise HTTPException(422, "Referência divergente")
        if kind == "ranking_schedule":
            profile = db.scalar(
                select(Record).where(
                    Record.tenant_id == access.tenant_id,
                    Record.store_id == store_id,
                    Record.kind == "ranking_profile",
                    Record.source_id == value.profile_id,
                )
            )
            if not row and (not profile or profile.data.get("archived")):
                raise HTTPException(404, "Perfil indisponível")
            if row:
                if any(
                    data[field] != row.data[field]
                    for field in ("profile_id", "starts_at", "expires_at")
                ):
                    raise HTTPException(
                        409, "Crie outro agendamento para alterar período ou perfil"
                    )
                data["profile_name"] = row.data["profile_name"]
                data["config"] = row.data["config"]
            else:
                data["profile_name"] = profile.data["name"]
                data["config"] = profile.data["config"]
            if not value.canceled:
                for previous in db.scalars(
                    select(Record).where(
                        Record.tenant_id == access.tenant_id,
                        Record.store_id == store_id,
                        Record.kind == kind,
                        Record.source_id != key,
                    )
                ):
                    if (
                        not previous.data.get("canceled")
                        and datetime.fromisoformat(
                            previous.data["starts_at"].replace("Z", "+00:00")
                        )
                        < value.expires_at
                        and datetime.fromisoformat(
                            previous.data["expires_at"].replace("Z", "+00:00")
                        )
                        > value.starts_at
                    ):
                        raise HTTPException(409, "Agendamento sobreposto")
        if kind == "erp_identity_link":
            from .api import connection_for

            connection_for(db, access, value.connection_id)
            if (
                key
                != value.connection_id + ":" + value.resource + ":" + value.external_id
            ):
                raise HTTPException(422, "Identificador do vínculo inválido")
            member = db.scalar(
                select(Membership).where(
                    Membership.tenant_id == access.tenant_id,
                    Membership.subject == value.subject,
                    Membership.active.is_(True),
                    or_(Membership.store_id.is_(None), Membership.store_id == store_id),
                )
            )
            if not member:
                raise HTTPException(422, "Colaborador não pertence à loja")
        if row and row.data == data:
            return {"ok": True}
        if row:
            row.data = data
            row.updated_at = now()
        else:
            db.add(
                Record(
                    tenant_id=access.tenant_id,
                    store_id=store_id,
                    kind=kind,
                    source_id=key,
                    data=data,
                )
            )
        audit(db, access, "policy." + kind, {"key": key, "data": data})
    return {"ok": True}
