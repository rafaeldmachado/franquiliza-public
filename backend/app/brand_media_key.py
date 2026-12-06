"""Authorize a platform administrator or a short-lived, brand-bound import."""

import argparse
from datetime import timedelta
from hashlib import sha256
from hmac import compare_digest
from secrets import token_urlsafe

from fastapi import Header, HTTPException

from .auth import identity
from .db import Session, StorefrontBrand, StorefrontBrandImportKey, now
from .storefront import platform_admin

KEY_PREFIX = "fq_brand_asset_"
LIFETIME = timedelta(hours=1)


def brand_media_actor(brand_id: str, authorization: str = Header(default="")):
    token = authorization.removeprefix("Bearer ")
    if token == authorization or not token.startswith(KEY_PREFIX):
        return platform_admin(identity(authorization))
    with Session() as db:
        key = db.get(StorefrontBrandImportKey, brand_id)
        if (
            key is None
            or key.expires_at <= now()
            or not compare_digest(key.digest, sha256(token.encode()).hexdigest())
        ):
            raise HTTPException(401, "Credencial de mídia inválida ou expirada")
    return {"sub": f"brand-media-import:{brand_id}"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("brand_id")
    parser.add_argument("--revoke", action="store_true")
    args = parser.parse_args()
    with Session.begin() as db:
        if not db.get(StorefrontBrand, args.brand_id, with_for_update=True):
            parser.error("Brand does not exist")
        current = db.get(StorefrontBrandImportKey, args.brand_id)
        if args.revoke:
            if current:
                db.delete(current)
            return
        if current and current.expires_at > now():
            parser.error("This brand already has an active import key")
        token = KEY_PREFIX + token_urlsafe(32)
        db.merge(
            StorefrontBrandImportKey(
                brand_id=args.brand_id,
                digest=sha256(token.encode()).hexdigest(),
                expires_at=now() + LIFETIME,
            )
        )
    print(token)


if __name__ == "__main__":
    main()
