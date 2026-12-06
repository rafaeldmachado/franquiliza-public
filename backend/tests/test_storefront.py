from datetime import timedelta
from io import BytesIO

from PIL import Image
from sqlalchemy import select

from app.auth import identity
from app.db import (
    Event,
    Record,
    Session,
    Store,
    StorefrontAssetKey,
    StorefrontBrandChange,
    Tenant,
    now,
)
from app.main import app
from test_operations import HEAD, client, data  # noqa: F401

from catalog_fixture import PROFILE

BRAND = "/api/v1/admin/storefront/brands/milon"
STORE = "/api/v1/stores/a"
PUBLIC = "/api/v1/public/stores/a"
IMAGE = STORE + "/products/coat/image"
KEY = STORE + "/storefront/key"
TARGETS = STORE + "/storefront/assets"


def brand_payload(**overrides):
    return {
        "name": "Milon",
        "asset_prefix": "milon/catalogo",
        "theme": {
            "heading_font": "serif",
            "product_columns": 4,
            "header_alignment": "center",
        },
        "catalog_behavior": PROFILE["behavior"],
        "catalog_normalization": PROFILE["normalization"],
        "version": 0,
        **overrides,
    }


def add_products():
    with Session.begin() as db:
        for product_id, store, published, active in (
            ("coat", "a", False, True),
            ("inactive", "a", True, False),
            ("foreign", "b", True, True),
        ):
            db.add(
                Record(
                    id=product_id,
                    tenant_id=store,
                    store_id=store,
                    kind="product",
                    source_id="erp:" + product_id,
                    data={
                        "name": "Casaco " + product_id,
                        "published": published,
                        "active": active,
                        "private": "do not expose",
                    },
                )
            )


def test_brand_permissions_shared_theme_and_assignment(monkeypatch):
    add_products()
    with Session.begin() as db:
        db.add(
            Store(id="same-brand", tenant_id="b", name="Outra loja", slug="outra-loja")
        )
    assert client.get(PUBLIC).json()["brand"] is None
    assert client.put(BRAND, json=brand_payload()).status_code == 401
    with monkeypatch.context() as patch:
        patch.setitem(app.dependency_overrides, identity, lambda: {"sub": "demo-owner"})
        assert client.put(BRAND, json=brand_payload()).status_code == 403
        assert client.get("/api/v1/admin/storefront").status_code == 403
        assert (
            client.put(STORE + "/storefront", json={"brand_id": "missing"}).status_code
            == 404
        )
    assert (
        client.put(
            BRAND,
            json=brand_payload(
                theme={"background": "#CCCCCC", "foreground": "#CCCCCC"}
            ),
            headers=HEAD,
        ).status_code
        == 422
    )
    assert (
        client.put(
            BRAND,
            json=brand_payload(theme={"logo_url": "http://example.test/logo.png"}),
            headers=HEAD,
        ).status_code
        == 422
    )
    assert client.put(BRAND, json=brand_payload(), headers=HEAD).json() == {
        "version": 1
    }
    assert (
        client.put(BRAND, json=brand_payload(name="Changed"), headers=HEAD).status_code
        == 409
    )
    assert client.put(BRAND, json=brand_payload(), headers=HEAD).json() == {
        "version": 1
    }

    with monkeypatch.context() as patch:
        patch.setitem(app.dependency_overrides, identity, lambda: {"sub": "demo-owner"})
        assert (
            client.put(
                STORE + "/storefront",
                json={"brand_id": "milon", "theme": {}},
                headers=HEAD,
            ).status_code
            == 422
        )
        assert (
            client.put(STORE + "/storefront", json={"brand_id": "milon"}).status_code
            == 200
        )
        assert (
            client.put(
                "/api/v1/stores/b/storefront", json={"brand_id": "milon"}
            ).status_code
            == 403
        )
    assert (
        client.put(
            "/api/v1/admin/stores/same-brand/storefront",
            json={"brand_id": "milon"},
            headers=HEAD,
        ).status_code
        == 200
    )
    assert (
        client.get(STORE + "/storefront", headers=HEAD).json()["asset_prefix"]
        == "milon/catalogo"
    )
    updated = brand_payload(
        name="Milon Kids",
        version=1,
        theme={
            "product_columns": 2,
            "catalog_style": "editorial",
            "body_font_size": 15,
            "heading_font_size": 44,
            "announcement": " Faça parte da coleção. ",
            "catalog_heading": "A nova coleção",
            "catalog_emphasis": "chegou.",
        },
    )
    assert client.put(BRAND, json=updated, headers=HEAD).json() == {"version": 2}
    for slug in ("a", "outra-loja"):
        brand = client.get("/api/v1/public/stores/" + slug).json()["brand"]
        assert brand["name"] == "Milon Kids"
        assert brand["theme"]["product_columns"] == 2
        assert brand["theme"]["catalog_style"] == "editorial"
        assert brand["theme"]["body_font_size"] == 15
        assert brand["theme"]["heading_font_size"] == 44
        assert brand["theme"]["announcement"] == "Faça parte da coleção."
        assert brand["theme"]["catalog_heading"] == "A nova coleção"
        assert brand["theme"]["catalog_emphasis"] == "chegou."
        assert set(brand) == {"name", "theme"}
    assert (
        client.put(
            BRAND,
            json=brand_payload(version=2, theme={"heading_font_size": 90}),
            headers=HEAD,
        ).status_code
        == 422
    )
    with Session() as db:
        assert db.scalars(
            select(StorefrontBrandChange.version).order_by(
                StorefrontBrandChange.version
            )
        ).all() == [1, 2]


def test_storefront_copy_is_store_scoped_and_editable(monkeypatch):
    endpoint = STORE + "/storefront/copy"
    copy = {"announcement": " Em São Paulo ", "catalog_intro": "Da nossa boutique"}
    with Session.begin() as db:
        db.get(Store, "a").settings = {"storefront": {"show_prices": False}}
    assert client.put(endpoint, json=copy).status_code == 401
    with monkeypatch.context() as patch:
        patch.setitem(app.dependency_overrides, identity, lambda: {"sub": "seller"})
        assert client.put(endpoint, json=copy).status_code == 403
    assert (
        client.put(
            "/api/v1/stores/b/storefront/copy", json=copy, headers=HEAD
        ).status_code
        == 403
    )
    assert (
        client.put(endpoint, json={"announcement": "x" * 121}, headers=HEAD).status_code
        == 422
    )
    for _ in range(2):
        assert client.put(endpoint, json=copy, headers=HEAD).status_code == 200
    expected = {**copy, "announcement": "Em São Paulo"}
    public = client.get(PUBLIC).json()
    assert public["copy"] == expected
    assert public["show_prices"] is False
    assert client.get(STORE + "/storefront", headers=HEAD).json()["copy"] == expected
    assert client.get("/api/v1/public/stores/b").json()["copy"] == {
        "announcement": "",
        "catalog_intro": "",
    }
    with Session() as db:
        changes = db.scalars(
            select(Event).where(Event.kind == "storefront.copy_updated")
        ).all()
        assert len(changes) == 1
        assert {key: changes[0].data[key] for key in expected} == expected
    assert client.put(endpoint, json={}, headers=HEAD).status_code == 200
    assert not any(client.get(PUBLIC).json()["copy"].values())



def test_url_upload_preserves_the_copy_if_the_source_disappears(monkeypatch):
    add_products()
    with Session.begin() as db:
        coat = db.get(Record, "coat")
        coat.data = {**coat.data, "stock": 1}
    monkeypatch.setenv("ERP_MEDIA_ALLOWED_HOSTS", "example.org")
    source = "https://example.org/product.jpg"
    image = BytesIO()
    Image.new("RGB", (30, 40), "red").save(image, "PNG")
    fetched = []

    def get_image(url):
        fetched.append(url)
        return image.getvalue()

    monkeypatch.setattr("app.storefront_assets.download_image", get_image)
    agent = {"Authorization": "Bearer " + client.post(KEY, headers=HEAD).json()["token"]}
    endpoint = IMAGE + "/link"
    first = client.put(endpoint, json={"url": source}, headers=agent)
    assert first.status_code == 200, first.text
    assert first.json()["image_uploaded"]
    assert first.json()["image"].endswith(".webp")
    assert client.put(endpoint, json={"url": source}, headers=agent).json() == first.json()
    assert fetched == [source]
    assert client.get(first.json()["image"]).headers["content-type"] == "image/webp"
    from fastapi import HTTPException

    def failed_download(url):
        raise HTTPException(422, "A origem não forneceu a imagem.")

    monkeypatch.setattr("app.storefront_assets.download_image", failed_download)
    assert client.put(endpoint, json={"url": "https://example.org/gone.jpg"}, headers=agent).status_code == 422
    assert client.get(PUBLIC).json()["products"][0]["image"] == first.json()["image"]


def test_agent_uploads_follow_stock_and_asset_prefix(
    monkeypatch,
):
    monkeypatch.setenv("ERP_MEDIA_ALLOWED_HOSTS", "example.org")
    add_products()
    client.put(BRAND, json=brand_payload(), headers=HEAD)
    client.put(STORE + "/storefront", json={"brand_id": "milon"}, headers=HEAD)
    grant = client.post(KEY, headers=HEAD)
    assert grant.headers["cache-control"] == "no-store"
    agent = {"Authorization": "Bearer " + grant.json()["token"]}
    result = client.get(TARGETS, params={"limit": 1}, headers=agent).json()
    assert result["asset_prefix"] == "milon/catalogo"
    assert result["products"][0]["source_id"] == "erp:coat"
    assert (
        client.get(
            TARGETS, params={"after": result["next_after"]}, headers=agent
        ).json()["products"][0]["id"]
        == "inactive"
    )
    assert (
        client.get(TARGETS, params={"q": "erp:coat"}, headers=agent).json()["products"][
            0
        ]["id"]
        == "coat"
    )
    assert (
        client.get("/api/v1/stores/b/storefront/assets", headers=agent).status_code
        == 401
    )
    assert (
        client.put(
            STORE + "/products/foreign/image/link",
            headers=agent,
            json={"url": "https://example.org/p.jpg"},
        ).status_code
        == 404
    )
    assert (
        client.put(
            STORE + "/products/coat", headers=agent, json={"published": True}
        ).status_code
        == 401
    )
    assert client.post(KEY, headers=agent).status_code == 401
    assert client.put(IMAGE, content=b"<svg/>", headers=agent).status_code == 422
    assert (
        client.put(
            IMAGE, content=b"x" * (5 * 1024 * 1024 + 1), headers=agent
        ).status_code
        == 413
    )

    image = BytesIO()
    Image.new("RGB", (30, 40), "red").save(image, format="PNG")
    for _ in range(2):
        response = client.put(
            IMAGE,
            content=image.getvalue(),
            headers={
                **agent,
                "Content-Type": "image/png",
                "X-Source-URL": "https://example.org/p.png",
            },
        )
        assert response.json() == {"image": None, "image_uploaded": True}
    assert client.get(PUBLIC).json()["products"] == []
    assert client.get(IMAGE).status_code == 401
    assert client.get(IMAGE, headers=HEAD).headers["content-type"] == "image/webp"
    with Session() as db:
        changes = db.scalars(
            select(Event).where(Event.kind == "storefront.image_updated")
        ).all()
        assert len(changes) == 1

    assert (
        client.put(
            STORE + "/products/coat", headers=HEAD, json={"published": True}
        ).status_code
        == 200
    )
    assert client.get(PUBLIC).json()["products"] == []
    with Session.begin() as db:
        coat = db.get(Record, "coat")
        coat.data = {**coat.data, "stock": 3}
    product = client.get(PUBLIC).json()["products"][0]
    image_path = product["image"]
    assert image_path.startswith(PUBLIC + "/assets/milon/catalogo/")
    assert "source_url" not in product and "private" not in product
    delivered = client.get(image_path)
    assert delivered.headers["cache-control"] == "no-store"
    assert delivered.headers["content-type"] == "image/webp"
    assert Image.open(BytesIO(delivered.content)).size == (30, 40)
    assert client.get(image_path.replace("/a/assets/", "/b/assets/")).status_code == 404

    assert (
        client.put(
            BRAND,
            json=brand_payload(version=1, asset_prefix="milon/fotos"),
            headers=HEAD,
        ).status_code
        == 200
    )
    new_image_path = client.get(PUBLIC).json()["products"][0]["image"]
    assert "/assets/milon/fotos/" in new_image_path
    assert client.get(image_path).status_code == 404
    assert client.get(new_image_path).status_code == 200

    with Session.begin() as db:
        coat = db.get(Record, "coat")
        coat.data = {**coat.data, "stock": 0}
    assert client.get(PUBLIC).json()["products"] == []
    assert client.get(new_image_path).status_code == 404
    monkeypatch.setattr("app.storefront_assets.download_image", lambda _: image.getvalue())
    unavailable = client.put(
        IMAGE + "/link", headers=agent, json={"url": "https://example.org/p.jpg"}
    )
    assert unavailable.json() == {"image": None, "image_uploaded": True}
    assert client.delete(IMAGE, headers=agent).json()["image"] is None


def test_agent_keys_rotate_expire_revoke_and_follow_entitlement():
    def issue():
        return {
            "Authorization": "Bearer " + client.post(KEY, headers=HEAD).json()["token"]
        }

    old, current = issue(), issue()
    assert client.get(TARGETS, headers=old).status_code == 401
    assert client.get(TARGETS, headers=current).status_code == 200
    with Session.begin() as db:
        db.get(StorefrontAssetKey, "a").expires_at = now() - timedelta(seconds=2)
    assert client.get(TARGETS, headers=current).status_code == 401
    current = issue()
    assert client.delete(KEY, headers=HEAD).status_code == 200
    assert client.get(TARGETS, headers=current).status_code == 401
    current = issue()
    with Session.begin() as db:
        db.get(Tenant, "a").modules = []
    assert client.get(TARGETS, headers=current).status_code == 403
    assert client.get(PUBLIC).status_code == 404


def test_reference_discount_without_a_catalog_lookup_retains_history():
    endpoint = STORE + "/storefront/discounts"
    add_products()
    with Session.begin() as db:
        row = db.get(Record, "coat")
        row.data = {**row.data, "reference": "REF/1", "stock": 5, "price": 100}
    start = now() - timedelta(minutes=1)
    offer = {
        "reference": "REF/1",
        "percent": "20.00",
        "starts_at": start.isoformat(),
        "expires_at": (start + timedelta(days=1)).isoformat(),
    }
    assert client.put(endpoint, json=offer).status_code == 401
    assert client.put(endpoint, json=offer, headers=HEAD).status_code == 200
    assert client.put(endpoint, json=offer, headers=HEAD).status_code == 200
    products = client.get(PUBLIC + "?page=1&sort=discount").json()["products"]
    assert [(row["price"], row["original_price"]) for row in products] == [(80, 100)]
    feedback = client.get(endpoint, headers=HEAD).json()
    assert feedback["discounts"][0]["status"] == "active"
    assert len(feedback["history"]) == 1
    assert (
        client.put(endpoint, json={**offer, "canceled": True}, headers=HEAD).status_code
        == 200
    )
    reopened = client.get(PUBLIC + "?page=1").json()["products"]
    assert reopened[0]["price"] == 100
    feedback = client.get(endpoint, headers=HEAD).json()
    assert feedback["discounts"][0]["status"] == "canceled"
    assert len(feedback["history"]) == 2


def test_customer_likes_and_marketing_consent_are_store_scoped(monkeypatch):
    from cryptography.fernet import Fernet
    from app.storefront_customer_models import StorefrontCustomer

    monkeypatch.setenv("CREDENTIAL_KEY", Fernet.generate_key().decode())
    add_products()
    with Session.begin() as db:
        product = db.get(Record, "coat")
        product.data = {**product.data, "stock": 2}
    endpoint = PUBLIC + "/customer"
    same_origin = {"Sec-Fetch-Site": "same-origin"}
    registration = {
        "operation": "register", "phone": "(11) 98888-1234", "name": " Ana Lima ", "marketing": True
    }
    assert client.post(endpoint, json=registration).status_code == 403
    enrolled = client.post(endpoint, json=registration, headers=same_origin)
    assert enrolled.status_code == 200, enrolled.text
    assert enrolled.json()["name"] == "Ana Lima"
    customer_token = enrolled.json()["token"]
    capability = {**same_origin, "X-Storefront-Customer": customer_token}
    with Session() as db:
        customer = db.scalar(select(StorefrontCustomer))
        assert "988881234" not in customer.phone_encrypted
        assert "Ana Lima" not in customer.name_encrypted
        assert customer_token != customer.device
    assert client.get(endpoint, headers=capability).json() == {"name": "Ana Lima", "likes": []}
    assert client.get(endpoint.replace("/a/", "/b/"), headers=capability).status_code == 401
    assert client.post(endpoint, json={"operation": "like", "sku": "foreign", "liked": True},
                       headers=capability).status_code == 404
    like = {"operation": "like", "sku": "coat", "liked": True}
    for _ in range(2):
        assert client.post(endpoint, json=like, headers=capability).json() == {
            "liked": True, "product": "sku:coat"
        }
    assert client.get(PUBLIC + "?page=1&liked=true").status_code == 401
    filtered = client.get(PUBLIC + "?page=1&liked=true", headers=capability)
    assert filtered.status_code == 200
    assert [product["id"] for product in filtered.json()["products"]] == ["coat"]
    other = client.post(
        endpoint, json={**registration, "name": "", "marketing": False}, headers=same_origin
    ).json()
    other_capability = {**same_origin, "X-Storefront-Customer": other["token"]}
    assert client.get(endpoint, headers=other_capability).json() == {"name": None, "likes": []}
    assert client.post(endpoint, json=like, headers=other_capability).status_code == 200

    report = STORE + "/storefront/interests"
    assert client.get(report).status_code == 401
    result = client.get(report, headers=HEAD).json()
    assert result["products"] == [{"name": "Casaco coat", "likes": 1, "unlikes": 0}]
    (contact,) = result["contacts"]
    assert (contact["phone"], contact["name"], contact["likes"]) == ("+5511988881234", "Ana Lima", 1)
    assert contact["unsubscribed_at"] is None
    detail = report + "/" + contact["id"]
    assert client.get(detail).status_code == 401
    assert client.get(detail.replace("/a/", "/b/"), headers=HEAD).status_code == 403

    unlike = {**like, "liked": False}
    assert client.post(endpoint, json=unlike, headers=capability).json()["liked"] is False
    assert client.get(PUBLIC + "?page=1&liked=true", headers=capability).json()["products"] == []
    assert client.get(report, headers=HEAD).json()["products"][0]["likes"] == 1
    assert client.post(endpoint, json=unlike, headers=other_capability).status_code == 200
    assert client.get(report, headers=HEAD).json()["products"] == [
        {"name": "Casaco coat", "likes": 0, "unlikes": 1}
    ]
    assert client.get(detail, headers=HEAD).json() == {
        "products": [{"id": "sku:coat", "name": "Casaco coat", "liked": False}],
        "next_page": None,
    }
    assert client.post(endpoint, json=like, headers=capability).status_code == 200
    assert client.get(detail, headers=HEAD).json()["products"][0]["liked"] is True

    for _ in range(2):
        assert client.post(endpoint, json={"operation": "forget"}, headers=capability).json() == {"ok": True}
    assert client.get(endpoint, headers=capability).status_code == 401
    assert client.get(PUBLIC + "?page=1&liked=true", headers=capability).status_code == 401
    (withdrawn,) = client.get(report, headers=HEAD).json()["contacts"]
    assert withdrawn["id"] == contact["id"] and withdrawn["consented_at"] == contact["consented_at"]
    assert withdrawn["unsubscribed_at"] and withdrawn["likes"] == 0
    assert client.get(detail, headers=HEAD).json()["products"][0]["liked"] is False

    renewal = client.post(endpoint, json=registration, headers=same_origin)
    assert renewal.status_code == 200
    (renewed,) = client.get(report, headers=HEAD).json()["contacts"]
    assert renewed["id"] == contact["id"] and renewed["unsubscribed_at"] is None
    assert client.get(detail, headers=HEAD).json()["products"][0]["liked"] is False

    with Session.begin() as db:
        db.add(Record(
            id="vest", tenant_id="a", store_id="a", kind="product",
            source_id="erp:vest", data={"name": "Colete", "stock": 1},
        ))
    renewed_capability = {**same_origin, "X-Storefront-Customer": renewal.json()["token"]}
    assert client.post(endpoint, json={**like, "sku": "vest"}, headers=renewed_capability).status_code == 200
    assert client.get(report, headers=HEAD).json()["products"] == [
        {"name": "Colete", "likes": 1, "unlikes": 0},
        {"name": "Casaco coat", "likes": 0, "unlikes": 1},
    ]
