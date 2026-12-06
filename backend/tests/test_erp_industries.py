"""Business-neutral contracts: no apparel schema changes for another industry."""

from catalog_fixture import PROFILE
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select
from test_operations import data, client, HEAD  # noqa: F401
from test_erp import erp_environment, ingest, product, balance  # noqa: F401
from app.db import Record, Session, Store, now
from app.erp_models import Product, SourceRecord, SyncStream
from app.integrations.extensions import EXTENSIONS
from app.integrations.storage import validate_row


@pytest.mark.parametrize(
    "name,unit,traits,classifications,extra",
    [
        (
            "Coffee",
            "KG",
            {"ROAST": "medium", "ORIGIN": "Cerrado"},
            [("FOOD_GROUP", "Coffee")],
            {
                "componentes": [{"idProduto": 5, "quantidade": Decimal("0.025")}],
                "unidadesProporcao": [{"unidade": "G", "proporcao": 1000}],
            },
        ),
        (
            "Pump",
            "UN",
            {"VOLTAGE": "220V", "CAPACITY": "2HP"},
            [("EQUIPMENT_CLASS", "Pumps")],
            {"peso": Decimal("4.125"), "garantiaMeses": 24},
        ),
        (
            "Meal kit",
            "UN",
            {"PORTIONS": "4", "DIET": "vegan"},
            [("MENU", "Dinner")],
            {"componentes": [{"idProduto": 2, "quantidade": Decimal("0.75")}]},
        ),
    ],
)
def test_industry_traits_are_preserved_without_specialized_columns(
    name, unit, traits, classifications, extra
):
    payload = product(
        descricao=name,
        unidade=unit,
        valorAtributos=[{"nome": k, "valor": v} for k, v in traits.items()],
        categorias=[{"nivel": k, "nome": v} for k, v in classifications],
        **extra,
    )
    ingest("products", [payload])
    with Session() as db:
        item = db.scalar(select(Product))
        assert (
            item.name == name
            and item.unit == unit
            and item.variant_attributes == traits
        )
        assert [
            (c["scheme"], c["name"]) for c in item.classifications
        ] == classifications
        source = db.get(SourceRecord, item.id)
        for key, value in extra.items():
            assert source.payload[key] == value
        assert not {"color", "size", "collection", "gender"} & set(
            Product.__table__.c.keys()
        )


def refresh_inventory():
    with Session.begin() as db:
        db.add(
            SyncStream(
                tenant_id="a",
                store_id="a",
                connection_id="conn-a",
                resource="inventory_current",
                last_success_at=now(),
            )
        )


def test_catalog_accepts_fractional_inventory_and_services_without_inventing_stock(monkeypatch):
    monkeypatch.setattr("app.storefront_assets.download_image", fixture_media)
    ingest(
        "products",
        [
            product(
                permiteVenda=True,
                unidade="KG",
                codigoReferenciaBase="COFFEE",
                codigoSKU="COFFEE-SKU",
                codigoInterno="COFFEE-INTERNAL",
            )
        ],
    )
    ingest(
        "inventory_current", [balance(saldoAtual="0.750", quantidadeReservada="0.125")]
    )
    # Overlapping product/service IDs are separate ERP resources and separate editorial records.
    ingest(
        "services",
        [
            {
                "id": 1,
                "descricao": "Consultation",
                "ativo": True,
                "unidade": "H",
                "tempoExecucaoMinimo": 45,
                "precoVariavel": True,
            }
        ],
    )
    refresh_inventory()
    ingest(
        "price_lists",
        [
            {
                "id": 1,
                "nome": "Default",
                "ativo": True,
                "disponivel": True,
                "permanente": True,
            }
        ],
    )
    ingest("prices:1", [{"produto": {"id": 1}, "preco": 100, "ativo": True}])
    with Session.begin() as db:
        for name in ("price_lists", "prices:1"):
            stream = db.scalar(
                select(SyncStream).where(
                    SyncStream.connection_id == "conn-a", SyncStream.resource == name
                )
            )
            if stream:
                stream.last_success_at = now()
            else:
                db.add(
                    SyncStream(
                        tenant_id="a",
                        store_id="a",
                        connection_id="conn-a",
                        resource=name,
                        last_success_at=now(),
                    )
                )
    targets = client.get(
        "/api/v1/stores/a/storefront/assets", params={"q": "COFFEE-SKU"}, headers=HEAD
    ).json()["products"]
    (coffee,) = targets
    assert coffee["sku"] == "COFFEE-SKU" and coffee["reference"] == "COFFEE"
    photo = "https://ik.imagekit.io/example/coffee.jpg"
    assert (
        client.put(
            "/api/v1/stores/a/products/" + coffee["id"] + "/image/link",
            json={"url": photo},
            headers=HEAD,
        ).status_code
        == 200
    )
    response = client.get("/api/v1/public/stores/a/catalog")
    assert response.status_code == 200, response.text
    rows = {r["offeringType"]: r for r in response.json()["products"]}
    assert Decimal(rows["good"]["stock"]) == Decimal("0.625")
    assert rows["good"]["price"] == "100.00"
    (stored_photo,) = rows["good"]["images"]
    assert stored_photo.endswith(".webp") and client.get(stored_photo).status_code == 200
    assert (
        rows["service"]["stock"] is None
        and rows["service"]["availabilityMode"] == "untracked"
    )
    assert (
        rows["service"]["price"] is None
    )  # no quote fabricated from another resource's price
    assert all("size" not in r and "color" not in r for r in rows.values())
    with Session() as db:
        assert (
            len(db.scalars(select(Record).where(Record.kind == "product")).all()) == 2
        )
    with Session.begin() as db:
        clock = now()
        db.add(
            Record(
                tenant_id="a",
                store_id="a",
                kind="parent_discount",
                source_id="COFFEE",
                data={
                    "percent": 20,
                    "starts_at": (clock - timedelta(minutes=1)).isoformat(),
                    "expires_at": (clock + timedelta(hours=1)).isoformat(),
                },
            )
        )
    public = client.get("/api/v1/public/stores/a").json()
    coffee = next(item for item in public["products"] if item["reference"] == "COFFEE")
    assert public["show_prices"] is True
    assert (coffee["original_price"], coffee["price"]) == (100, 80)
    with Session.begin() as db:
        db.get(Store, "a").settings = {"storefront": {"show_prices": False}}
    public = client.get("/api/v1/public/stores/a").json()
    coffee = next(item for item in public["products"] if item["reference"] == "COFFEE")
    assert public["show_prices"] is False
    assert coffee["original_price"] is None and coffee["price"] is None
    # No stock stream is required to list an untracked service.
    with Session.begin() as db:
        db.delete(
            db.scalar(
                select(SyncStream).where(SyncStream.resource == "inventory_current")
            )
        )
    assert client.get("/api/v1/public/stores/a/catalog").status_code == 200


def test_apparel_projection_is_an_explicit_local_choice():
    ingest(
        "products",
        [
            product(
                permiteVenda=True,
                codigoReferenciaBase="DRESS",
                valorAtributos=[{"nome": "TAMANHO", "valor": "M"}],
            )
        ],
    )
    ingest("inventory_current", [balance()])
    refresh_inventory()
    assert (
        "size"
        not in client.get("/api/v1/public/stores/a/catalog").json()["products"][0]
    )
    with Session.begin() as db:
        db.get(Store, "a").settings = {"storefront": {"catalog_profile": "pi-apparel"}}
    assert (
        client.get("/api/v1/public/stores/a/catalog").json()["products"][0]["size"]
        == "M"
    )


def test_versioned_extensions_and_ranking_are_open_to_other_industries():
    extensions = {
        "food.traceability": {
            "schema_version": 1,
            "data": {"allergens": ["milk"], "shelf_life_days": 14},
        },
        "services.booking": {
            "schema_version": 2,
            "data": {"duration_minutes": 45, "resources": ["room", "practitioner"]},
        },
        "equipment.rental": {
            "schema_version": 1,
            "data": {"serial_tracking": True, "billing_period": "day"},
        },
    }
    assert set(EXTENSIONS.validate_python(extensions)) == set(extensions)
    validate_row(
        Product, {"attributes": {"extensions": extensions}, "offering_type": "rental"}
    )
    for invalid in (
        {"apparel": {"schema_version": 1, "data": {}}},
        {"food.traceability": {"schema_version": 0, "data": {}}},
    ):
        with pytest.raises(ValueError):
            validate_row(Product, {"attributes": {"extensions": invalid}})
    response = client.put(
        "/api/v1/stores/a/policies/ranking_profile/food",
        headers=HEAD,
        json={
            "name": "Food priority",
            "config": {
                "weights": {"expiry_proximity": 60, "local_demand": 40},
                "parameters": {"expiry_window_days": 7},
                "context": {"menu": "lunch"},
                "diversity_limits": {"food_group": 3},
                "extensions": {"food.traceability": extensions["food.traceability"]},
            },
        },
    )
    assert response.status_code == 200, response.text
    response = client.put(
        "/api/v1/stores/a/policies/ranking_profile/bad",
        headers=HEAD,
        json={"name": "Bad", "config": {"weights": {"expiry": -1}}},
    )
    assert response.status_code == 422


@pytest.mark.parametrize(
    "method,expected",
    [
        ("ESTOCAVEL", "quantity"),
        ("LOTE", "lot"),
        ("SERIE", "serial"),
        ("NAO_ESTOCAVEL", "none"),
        ("future-type", "unknown"),
    ],
)
def test_tracking_methods_preserve_non_stock_lot_and_serial_semantics(method, expected):
    ingest("products", [product(metodoControle=method, controlaValidadeLote=True)])
    with Session() as db:
        row = db.scalar(select(Product))
        assert row.tracking_mode == expected and row.stock_control == method
        assert row.attributes["tracks_lot_expiry"] is True


def fixture_media(url):
    from hashlib import sha256
    from io import BytesIO
    from PIL import Image

    output = BytesIO()
    Image.new("RGB", (24, 32), tuple(sha256(url.encode()).digest()[:3])).save(output, "PNG")
    return output.getvalue()


def test_generic_media_selectors_support_arbitrary_variant_dimensions(monkeypatch):
    from app.integrations.catalog import media_key

    monkeypatch.setattr("app.storefront_assets.download_image", fixture_media)

    ingest(
        "products",
        [
            product(
                permiteVenda=True,
                codigoReferenciaBase="PUMP",
                valorAtributos=[{"nome": "VOLTAGE", "valor": "220V"}],
            )
        ],
    )
    ingest("inventory_current", [balance()])
    refresh_inventory()
    selector = {"VOLTAGE": "220V"}
    image = "https://ik.imagekit.io/example/pump.jpg"
    alternate = "https://ik.imagekit.io/example/pump-side.jpg"
    response = client.put(
        "/api/v1/stores/a/policies/product_media/" + media_key("PUMP", selector),
        headers=HEAD,
        json={
            "reference": "PUMP",
            "selector": selector,
            "images": [image, alternate],
            "approved": True,
            "provenance": "manual",
            "checked_at": now().isoformat(),
        },
    )
    assert response.status_code == 200, response.text
    row = client.get("/api/v1/public/stores/a/catalog").json()["products"][0]
    assert row["variantAttributes"] == selector
    assert len(row["images"]) == 2
    assert all(url.startswith("/api/v1/public/stores/a/gallery/") for url in row["images"])
    assert all(client.get(url).headers["content-type"] == "image/webp" for url in row["images"])
    assert client.get(row["images"][0].replace("/a/", "/b/")).status_code == 404
    public_product = client.get("/api/v1/public/stores/a").json()["products"][0]
    assert public_product["images"] == row["images"]


def test_milon_uses_whole_pieces_active_saleable_variants_and_fresh_store_stock():
    brand = client.put(
        "/api/v1/admin/storefront/brands/milon",
        headers=HEAD,
        json={
            "catalog_behavior": PROFILE["behavior"],
            "name": "Milon",
            "asset_prefix": "milon/catalogo",
            "theme": {
                "logo_url": "/brand-assets/milon-logo.svg",
                "background": "#FFFDFA",
                "surface": "#FAF7F2",
                "foreground": "#433C3C",
                "accent": "#653F00",
                "body_font": "arial",
                "heading_font": "serif",
                "product_columns": 4,
            },
            "version": 0,
        },
    )
    assert brand.status_code == 200, brand.text
    assert (
        client.put(
            "/api/v1/stores/a/storefront", headers=HEAD, json={"brand_id": "milon"}
        ).status_code
        == 200
    )
    items = [
        (1, "Stocked", "MILON", 2.75, {}),
        (2, "No stock", "Milon", 0, {}),
        (3, "Fraction", "Milon", 0.75, {}),
        (4, "Inactive", "Milon", 5, {"ativo": False}),
        (5, "Not for sale", "Milon", 5, {"permiteVenda": False}),
        (6, "Family", "Milon", 5, {"mercadoriaBase": True}),
        (7, "Other brand", "Other", 5, {}),
        (8, "Other store", "Milon", 5, {}),
    ]
    ingest(
        "products",
        [
            product(
                id=product_id,
                descricao=name,
                codigoReferenciaBase=f"REF-{product_id}",
                categorias=[
                    {"nivel": "MARCA", "nome": label},
                    {"nivel": "GÊNERO", "nome": "FEMININO"},
                ],
                valorAtributos=[{"nome": "TAMANHO", "valor": "3M"}],
                **{"permiteVenda": True, **flags},
            )
            for product_id, name, label, _, flags in items
        ],
    )
    ingest(
        "inventory_current",
        [
            balance(
                produto={"id": product_id},
                entidade={"id": 2 if product_id == 8 else 1},
                saldoAtual=stock,
                quantidadeReservada=3 if product_id == 1 else 0,
            )
            for product_id, _, _, stock, _ in items
        ],
    )
    assert client.get("/api/v1/public/stores/a").status_code == 503
    refresh_inventory()
    public = client.get("/api/v1/public/stores/a")
    assert public.status_code == 200, public.text
    assert public.json()["brand"]["theme"]["logo_url"] == "/brand-assets/milon-logo.svg"
    (item,) = public.json()["products"]
    assert public.json()["presentation"] == {
        **PROFILE["behavior"]["presentation"], "filter_groups": {},
    }
    assert item["facets"]["audience"] == ["Meninas", "Bebês"]
    assert item["name"] == "Stocked" and item["stock"] == 2 and item["price"] is None
    (canonical,) = client.get("/api/v1/public/stores/a/catalog").json()["products"]
    assert canonical["reference"] == "REF-1"
    assert Decimal(canonical["stock"]) == 2
    target = client.get(
        "/api/v1/stores/a/storefront/assets", params={"q": "REF-1"}, headers=HEAD
    ).json()["products"][0]
    assert target["available"] is True and target["id"] == item["id"]
    with Session.begin() as db:
        source = db.scalar(
            select(SourceRecord).where(
                SourceRecord.resource == "inventory_current",
                SourceRecord.external_id == "1:1",
            )
        )
        source.observed_at = now() - timedelta(hours=25)
    # Unchanged SKU balances survive a successful incremental cycle.
    assert len(client.get("/api/v1/public/stores/a").json()["products"]) == 1
    ingest(
        "inventory_current",
        [balance(saldoAtual=0, quantidadeReservada=0)],
    )
    assert client.get("/api/v1/public/stores/a").json()["products"] == []


def test_catalog_search_and_cursor_use_only_scoped_editorial_rows():
    ingest(
        "products",
        [
            product(id=sku, permiteVenda=True, codigoReferenciaBase=f"SKU-{sku}")
            for sku in range(1, 5)
        ],
    )
    ingest(
        "inventory_current",
        [
            balance(produto={"id": sku}, saldoAtual=sku, quantidadeReservada=0)
            for sku in range(1, 5)
        ],
    )
    refresh_inventory()
    with Session.begin() as db:
        products = db.execute(
            select(Product.id, SourceRecord.external_id)
            .join(SourceRecord, SourceRecord.id == Product.id)
            .order_by(Product.id)
        ).all()
        missing, *visible = products
        editorial = db.scalar(
            select(Record).where(Record.source_id == f"conn-a:{missing.external_id}")
        )
        db.delete(editorial)
        # A record at another tenant must never fill in the missing local ID.
        db.add(
            Record(
                tenant_id="b",
                store_id="b",
                kind="product",
                source_id=editorial.source_id,
                data={"description": "Private other store"},
            )
        )
        match = db.scalar(
            select(Record).where(
                Record.source_id == f"conn-a:{visible[-1].external_id}"
            )
        )
        match.data = {**match.data, "description": "Limited 50% Edition"}

    endpoint = "/api/v1/public/stores/a"
    filtered = client.get(endpoint, params={"q": "50% edition"})
    assert filtered.status_code == 200, filtered.text
    assert [item["description"] for item in filtered.json()["products"]] == [
        "Limited 50% Edition"
    ]
    seen = []
    after = ""
    for _ in visible:
        response = client.get(
            endpoint + "/catalog", params={"after": after, "limit": 1}
        )
        assert response.status_code == 200, response.text
        page = response.json()
        (variant,) = page["products"]
        seen.append(variant["id"])
        after = page["next_cursor"]
    assert after is None
    assert seen == [variant.id for variant in visible]


def test_store_can_choose_toy_filters_and_quick_add_dimension():
    endpoint = "/api/v1/stores/a/storefront/presentation"
    config = {
        "primary_filter": "classification:FAIXA ETÁRIA",
        "secondary_filters": ["category", "variant:EDIÇÃO"],
        "quick_add": "variant:EDIÇÃO",
    }
    ingest(
        "products",
        [
            product(
                id=i,
                descricao="Robô",
                permiteVenda=True,
                codigoReferenciaBase="ROBO",
                valorAtributos=[
                    {"nome": "EDIÇÃO", "valor": edition},
                    {"nome": "COR", "valor": color},
                ],
                categorias=[
                    {"nivel": "CATEGORIA", "nome": "Robótica"},
                    {"nivel": "Faixa etária", "nome": "6+"},
                ],
            )
            for i, edition, color in (
                (1, "Clássica", "Azul"),
                (2, "Deluxe", "Azul"),
                (3, "Clássica", "Verde"),
            )
        ],
    )
    ingest("inventory_current", [balance(produto={"id": i}) for i in (1, 2, 3)])
    refresh_inventory()
    discovered = client.get(endpoint, headers=HEAD)
    assert discovered.status_code == 200, discovered.text
    assert {field["key"] for field in discovered.json()["fields"]} >= {
        "category",
        "classification:FAIXA ETÁRIA",
        "variant:EDIÇÃO",
        "variant:COR",
    }
    assert (
        client.put(
            endpoint, headers=HEAD, json={**config, "quick_add": "category"}
        ).status_code
        == 422
    )
    assert (
        client.put(
            endpoint,
            headers=HEAD,
            json={**config, "primary_filter": "variant:INDISPONÍVEL"},
        ).status_code
        == 422
    )
    assert client.put(endpoint, json=config).status_code == 401
    assert (
        client.put(
            "/api/v1/stores/b/storefront/presentation", headers=HEAD, json=config
        ).status_code
        == 403
    )
    assert client.put(endpoint, headers=HEAD, json=config).status_code == 200
    response = client.get("/api/v1/public/stores/a")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert {key: payload["presentation"][key] for key in config} == config
    assert payload["presentation"]["remembered_filter"] is None
    assert payload["field_labels"]["classification:FAIXA ETÁRIA"] == "Faixa etária"
    blue = [row for row in payload["products"] if row["variant_summary"] == "Cor Azul"]
    assert len(blue) == 2 and blue[0]["group_id"] == blue[1]["group_id"]
    assert {row["facets"]["variant:EDIÇÃO"][0] for row in blue} == {
        "Clássica",
        "Deluxe",
    }
    assert all(row["facets"]["classification:FAIXA ETÁRIA"] == ["6+"] for row in blue)
    green = next(
        row for row in payload["products"] if row["variant_summary"] == "Cor Verde"
    )
    assert green["group_id"] != blue[0]["group_id"]
    assert (
        client.get("/api/v1/public/stores/b").json()["presentation"]["primary_filter"]
        is None
    )

    endpoint = "/api/v1/public/stores/a"
    first = client.get(endpoint, params={"page": 1, "limit": 1}).json()
    assert first["next_page"] == 2
    second = client.get(endpoint, params={"page": 2, "limit": 1}).json()
    assert second["next_page"] is None
    assert sorted(len(page["products"]) for page in (first, second)) == [1, 2]
    assert {
        product["id"] for page in (first, second) for product in page["products"]
    } == {product["id"] for product in payload["products"]}
    assert {option["label"] for option in first["facet_options"]["variant:EDIÇÃO"]} == {
        "Clássica",
        "Deluxe",
    }
    filtered = client.get(
        endpoint,
        params={
            "page": 1,
            "q": "classica",
            "facets": '{"classification:FAIXA ETÁRIA":"value:6+"}',
        },
    ).json()
    assert len(filtered["products"]) == 2
    assert all(
        product["facets"]["variant:EDIÇÃO"] == ["Clássica"]
        for product in filtered["products"]
    )
    assert filtered["next_page"] is None
    sku = second["products"][0]["id"]
    assert (
        client.get(endpoint, params={"sku": sku}).json()["products"]
        == second["products"][:1]
    )
    assert (
        client.get("/api/v1/public/stores/b", params={"sku": sku}).json()["products"]
        == []
    )
    assert (
        client.get(endpoint, params={"page": 1, "facets": '["unknown"]'}).status_code
        == 422
    )


def test_brand_media_matches_new_milon_stores_by_exact_color_and_ean(monkeypatch):
    from io import BytesIO

    from PIL import Image

    from app.brand_media_key import KEY_PREFIX
    from app.db import Connection, StorefrontBrandImportKey
    from app.integrations.catalog import media_key
    from app.integrations.storage import persist_page
    from app.integrations.varejonline import resource_for

    monkeypatch.setattr("app.storefront_assets.download_image", fixture_media)

    brand = "/api/v1/admin/storefront/brands/milon"
    endpoint = brand + "/policies/product_media"
    upload = brand + "/assets/image"
    assert (
        client.put(
            brand,
            json={"name": "Milon", "asset_prefix": "milon", "theme": {}, "version": 0, "catalog_behavior": PROFILE["behavior"]},
            headers=HEAD,
        ).status_code
        == 200
    )
    image_file = BytesIO()
    Image.new("RGB", (24, 32), "#83ad34").save(image_file, "PNG")
    assert client.put(upload, content=image_file.getvalue()).status_code == 401
    with monkeypatch.context() as patch:
        patch.setattr("app.brand_media_key.identity", lambda _: {"sub": "demo-owner"})
        assert client.put(upload, content=image_file.getvalue()).status_code == 403
        assert client.put(endpoint, json=[{}]).status_code == 403
    from hashlib import sha256

    token = KEY_PREFIX + "test-milon-import"
    agent = {"Authorization": "Bearer " + token}
    with Session.begin() as db:
        db.add(
            StorefrontBrandImportKey(
                brand_id="milon",
                digest=sha256(token.encode()).hexdigest(),
                expires_at=now() + timedelta(minutes=5),
            )
        )
    assert (
        client.get(endpoint.replace("/milon/", "/other/"), headers=agent).status_code
        == 401
    )
    assert client.get("/api/v1/admin/storefront", headers=agent).status_code == 401
    response = client.put(upload, content=image_file.getvalue(), headers=agent)
    assert response.status_code == 200, response.text
    photo = response.json()["image"]
    assert client.put(upload, content=image_file.getvalue(), headers=HEAD).json() == {
        "image": photo
    }
    assert client.get(photo).headers["content-type"] == "image/webp"
    assert client.get(photo.replace("/milon/", "/other/")).status_code == 404
    external = (
        "https://sults-bucket.s3.amazonaws.com/milon/MarketingModelo/12/100_RED.jpg"
    )
    video = "https://ik.imagekit.io/example/demo.mp4"
    shared = {
        "reference": "100",
        "selector": {"$milon_color": "RED"},
        "images": [photo, external],
        "videos": [video],
        "approved": True,
        "provenance": "franchisor",
        "checked_at": now().isoformat(),
    }
    ean = {**shared, "selector": {"$barcode": "7891234567895"}, "images": [external]}
    assert client.put(endpoint, json=[shared, shared], headers=HEAD).status_code == 422
    assert (
        client.put(
            endpoint,
            json=[{**shared, "images": [photo.replace("/milon/", "/other/")]}],
            headers=HEAD,
        ).status_code
        == 422
    )
    assert client.put(endpoint, json=[shared, ean], headers=agent).json() == {
        "galleries": 2,
        "changed": 2,
    }
    assert client.put(endpoint, json=[shared, ean], headers=HEAD).json() == {
        "galleries": 2,
        "changed": 0,
    }
    assert client.get(endpoint, headers=HEAD).json() == {
        "galleries": 2,
        "managed_images": 2,
    }

    with Session.begin() as db:
        db.get(StorefrontBrandImportKey, "milon").expires_at = now() - timedelta(
            seconds=1
        )
    assert client.get(endpoint, headers=agent).status_code == 401

    seed = {
        "codigoReferenciaBase": "100",
        "permiteVenda": True,
        "categorias": [{"nivel": "MARCA", "nome": "Milon"}],
    }
    assert (
        client.put(
            "/api/v1/stores/a/storefront", json={"brand_id": "milon"}, headers=HEAD
        ).status_code
        == 200
    )
    ingest("products", [product(codigoInterno="100.RED.2", **seed)])
    ingest("inventory_current", [balance()])
    refresh_inventory()

    with Session.begin() as db:
        db.add(
            Connection(
                id="conn-b",
                tenant_id="b",
                store_id="b",
                branch_id="2",
                status="connected",
            )
        )
        db.flush()
        connection = db.get(Connection, "conn-b")
        persist_page(
            db,
            connection,
            resource_for("products"),
            [
                product(8, codigoInterno="100-RED-9", **seed),
                product(9, codigoInterno="9387", codigoBarras="7891234567895", **seed),
                product(10, codigoInterno="100.BLUE.9", **seed),
            ],
        )
        persist_page(
            db,
            connection,
            resource_for("inventory_current"),
            [
                balance(produto={"id": index}, entidade={"id": 2})
                for index in (8, 9, 10)
            ],
        )
        db.add(
            SyncStream(
                connection_id="conn-b",
                tenant_id="b",
                store_id="b",
                resource="inventory_current",
                last_success_at=now(),
            )
        )
    assert all(
        not item["images"]
        for item in client.get("/api/v1/public/stores/b/catalog").json()["products"]
    )
    assert (
        client.put(
            "/api/v1/admin/stores/b/storefront",
            json={"brand_id": "milon"},
            headers=HEAD,
        ).status_code
        == 200
    )
    new_store = client.get("/api/v1/public/stores/b?page=1").json()["products"]
    assert sorted(len(row["images"]) for row in new_store) == [0, 1, 2]
    assert sum(row.get("videos") == [video] for row in new_store) == 2
    images = client.get("/api/v1/public/stores/a").json()["products"][0]["images"]
    managed_model = images[0]
    assert managed_model.startswith("/api/v1/public/brands/milon/images/")
    assert images == [managed_model, photo]
    assert client.get(managed_model).headers["content-type"] == "image/webp"

    override = "https://ik.imagekit.io/example/override.jpg"
    assert (
        client.put(
            "/api/v1/stores/a/policies/product_media/" + media_key("100", {}),
            headers=HEAD,
            json={
                key: value
                for key, value in {
                    **shared,
                    "selector": {},
                    "images": [override],
                }.items()
                if key != "videos"
            },
        ).status_code
        == 200
    )
    images = client.get("/api/v1/public/stores/a").json()["products"][0]["images"]
    assert len(images) == 2 and images[0] == managed_model
    assert images[1].startswith("/api/v1/public/stores/a/gallery/")
    assert any(
        photo in row["images"]
        for row in client.get("/api/v1/public/stores/b").json()["products"]
    )

    with Session.begin() as db:
        db.get(Store, "b").storefront_brand_id = None
    assert all(
        not row["images"]
        for row in client.get("/api/v1/public/stores/b").json()["products"]
    )


def test_milon_grupo_facet_uses_brand_category_rules(monkeypatch):
    import json

    from app import storefront_index
    from app.integrations import catalog
    from test_storefront import BRAND, brand_payload

    monkeypatch.setattr(storefront_index, "REFRESH_DELAY", timedelta())
    assert client.put(BRAND, json=brand_payload(), headers=HEAD).status_code == 200
    assert (
        client.put(
            "/api/v1/stores/a/storefront", json={"brand_id": "milon"}, headers=HEAD
        ).status_code
        == 200
    )
    groups = ["SHORT-SAIA INFANTIL", "SHORT-SAIA JUVENIL", "ACESSÓRIOS"]
    ingest(
        "products",
        [
            product(
                id=product_id,
                descricao=f"Peça {product_id}",
                permiteVenda=True,
                categorias=[
                    {"nivel": "MARCA", "nome": "Milon"},
                    {"nivel": "GRUPO", "nome": raw},
                    {"nivel": "COLEÇÃO", "nome": "VERÃO 2026"},
                ],
            )
            for product_id, raw in enumerate(groups, start=1)
        ],
    )
    ingest(
        "inventory_current",
        [
            balance(produto={"id": product_id}, saldoAtual=5)
            for product_id in range(1, len(groups) + 1)
        ],
    )
    refresh_inventory()
    group = "classification:GRUPO"
    collection = "classification:COLEÇÃO"
    assert (
        client.put(
            "/api/v1/stores/a/storefront/presentation",
            json={"secondary_filters": [group, collection]},
            headers=HEAD,
        ).status_code
        == 200
    )

    def browse(**params):
        response = client.get("/api/v1/public/stores/a", params={"page": 1, **params})
        assert response.status_code == 200, response.text
        return response.json()

    def verify():
        result = browse()
        assert result["field_labels"][group] == "Grupo"
        assert result["facet_options"][group] == [
            {"value": "value:outros", "label": "Outros"},
            {"value": "value:short-saia", "label": "Short-saia"},
        ]
        assert [item["label"] for item in result["facet_options"][collection]] == [
            "VERÃO 2026"
        ]
        filtered = browse(facets=json.dumps({group: "value:short-saia"}))
        assert {item["name"] for item in filtered["products"]} == {"Peça 1", "Peça 2"}
        assert all(
            item["category"] == "Short-saia" and item["facets"][group] == ["Short-saia"]
            for item in filtered["products"]
        )
        assert browse(q="Short-saia")["products"] == filtered["products"]

    verify()
    assert storefront_index.refresh_one_catalog()

    def reject_live(*args, **kwargs):
        raise AssertionError("The published index should serve these queries")

    monkeypatch.setattr(catalog, "_live_storefront_page", reject_live)
    verify()
    with Session() as db:
        assert {
            item["name"]
            for row in db.scalars(select(Product))
            for item in row.classifications
            if item["scheme"] == "GRUPO"
        } == set(groups)


def test_storefront_groups_option_values_by_a_normalized_catalog_field(monkeypatch):
    import json

    from app import storefront_index
    from app.integrations import catalog

    monkeypatch.setattr(storefront_index, "REFRESH_DELAY", timedelta())
    source = "classification:USO"
    target = "variant:VOLUME"
    assert client.put("/api/v1/admin/storefront/brands/utensilios", headers=HEAD, json={
        "name": "Utensílios", "asset_prefix": "utensilios/catalogo", "theme": {}, "version": 0,
        "catalog_normalization": {"field_rules": {source: {"format": "lowercase"}}},
    }).status_code == 200
    assert client.put("/api/v1/stores/a/storefront", headers=HEAD, json={
        "brand_id": "utensilios",
    }).status_code == 200
    endpoint = "/api/v1/stores/a/storefront/presentation"
    empty = client.get(endpoint + "/options", headers=HEAD, params={"field": "category"})
    assert empty.status_code == 200, empty.text
    assert empty.json() == {"options": []}

    ingest("products", [
        product(id=i, descricao=name, permiteVenda=True, codigoReferenciaBase=f"ITEM-{i}",
                categorias=[{"nivel": "USO", "nome": usage}, {"nivel": "CATEGORIA", "nome": name}],
                valorAtributos=[{"nome": "VOLUME", "valor": "500"}, {"nome": "MATERIAL", "valor": material}])
        for i, name, usage, material in (
            (1, "Garrafa", "COZINHA", "Vidro"), (2, "Copo", "CAMPING", "Metal"),
            (3, "Vaso", "DECORAÇÃO", "Vidro"), (4, "Frasco", "LABORATÓRIO", "Vidro"),
        )
    ])
    ingest("inventory_current", [balance(produto={"id": i}, saldoAtual=5) for i in (1, 2, 3)])
    refresh_inventory()

    category_options = client.get(endpoint + "/options", headers=HEAD, params={"field": "category"})
    assert category_options.status_code == 200, category_options.text
    assert {item["label"] for item in category_options.json()["options"]} == {"Garrafa", "Copo", "Vaso", "Frasco"}
    options = client.get(endpoint + "/options", headers=HEAD, params={"field": source})
    assert options.status_code == 200, options.text
    assert {choice["label"] for choice in options.json()["options"]} == {
        "cozinha", "camping", "decoração", "laboratório",
    }
    settings = {
        "primary_filter": "category", "secondary_filters": [target], "multi_select": [target],
        "filter_group_fields": {target: source, "category": "variant:MATERIAL"},
        "remembered_filter": target,
        "filter_groups": {
            target: [
                {"label": "Casa", "values": ["cozinha"]},
                {"label": "Viagem", "values": ["camping"]},
            ],
            "category": [{"label": "Materiais de vidro", "values": ["Vidro"]}],
        },
    }
    saved = client.put(endpoint, headers=HEAD, json=settings)
    assert saved.status_code == 200, saved.text

    def browse(**params):
        response = client.get("/api/v1/public/stores/a", params={"page": 1, **params})
        assert response.status_code == 200, response.text
        return response.json()

    def verify():
        result = browse()
        sizes = {choice["group"]: choice["value"] for choice in result["facet_options"][target]}
        assert {*sizes} == {"Casa", "Viagem", None}
        assert len(set(sizes.values())) == 3
        categories = {item["label"]: item for item in result["facet_options"]["category"]}
        assert categories["Garrafa"]["group"] == "Materiais de vidro"
        assert categories["Copo"]["group"] is None
        cup = browse(facets=json.dumps({"category": categories["Copo"]["value"]}))
        assert [item["name"] for item in cup["products"]] == ["Copo"]
        assert [item["group"] for item in cup["facet_options"][target]] == ["Viagem"]
        assert source not in result["field_labels"]
        assert browse(q="cozinha")["products"] == []
        scoped = browse(facets=json.dumps({target: [sizes["Casa"]]}))
        assert [product["name"] for product in scoped["products"]] == ["Garrafa"]
        assert scoped["products"][0]["remembered_values"] == [sizes["Casa"]]
        assert source not in scoped["products"][0]["facets"]
        assert [item["label"] for item in scoped["facet_options"]["category"]] == ["Garrafa"]
        combined = browse(facets=json.dumps({target: [sizes["Casa"], sizes["Viagem"]]}))
        assert {product["name"] for product in combined["products"]} == {"Garrafa", "Copo"}
        legacy = browse(facets=json.dumps({target: ["value:500"]}))
        assert {product["name"] for product in legacy["products"]} == {"Garrafa", "Copo", "Vaso"}

    verify()
    assert storefront_index.refresh_one_catalog()

    def reject_live(*args, **kwargs):
        raise AssertionError("The published index should serve grouped options")

    monkeypatch.setattr(catalog, "_live_storefront_page", reject_live)
    verify()


def test_persisted_storefront_index_parity_and_source_invalidation(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from app.integrations import catalog
    from app.storefront_index import State, Variant, refresh_one_catalog
    from app import storefront_index

    monkeypatch.setattr(storefront_index, "REFRESH_DELAY", timedelta())
    endpoint = "/api/v1/public/stores/a"
    config = {
        "primary_filter": "category",
        "secondary_filters": ["variant:TAMANHO"],
        "quick_add": "variant:TAMANHO",
    }
    ingest(
        "products",
        [
            product(
                id=i,
                descricao=name,
                codigoReferenciaBase=reference,
                permiteVenda=True,
                valorAtributos=[{"nome": "TAMANHO", "valor": size}],
                categorias=[{"nivel": "CATEGORIA", "nome": "02 - Acessórios" if i < 3 else "Calçados"}],
            )
            for i, name, reference, size in (
                (1, "Tênis 2", "TENIS-2", "20"),
                (2, "Tênis 2", "TENIS-2", "22"),
                (3, "Tênis 10", "TENIS-10", "20"),
            )
        ],
    )
    ingest(
        "inventory_current",
        [
            balance(produto={"id": i}, saldoAtual=stock)
            for i, stock in ((1, 7), (2, 8), (3, 12))
        ],
    )
    refresh_inventory()
    assert (
        client.put(
            "/api/v1/stores/a/storefront/presentation", headers=HEAD, json=config
        ).status_code
        == 200
    )

    def get(**params):
        response = client.get(endpoint, params={"page": 1, **params})
        assert response.status_code == 200, response.text
        return response.json()

    cases = [
        {"limit": 1},
        {"page": 2, "limit": 1},
        {"sort": "name", "limit": 1},
        {
            "q": "tenis",
            "facets": '{"category":"value:acessorios","variant:TAMANHO":"value:20"}',
        },
        {"facets": '{"category":"value:acessorios","variant:TAMANHO":["value:20","value:22"]}'},
        {"q": "missing"},
        {"page": 10**30},
    ]
    canonical = [get(**params) for params in cases]
    assert {item["label"] for item in canonical[3]["facet_options"]["category"]} == {"Acessórios", "Calçados"}
    assert {item["label"] for item in canonical[3]["facet_options"]["variant:TAMANHO"]} == {"20", "22"}
    assert len(canonical[4]["products"]) == 2
    price_order = get(sort="price-asc")
    assert canonical[2]["products"][0]["name"] == "Tênis 2"
    assert refresh_one_catalog()
    with Session() as db:
        state = db.get(State, "a")
        assert state.published_revision == state.revision
        assert (
            len(db.scalars(select(Variant).where(Variant.store_id == "a")).all()) == 3
        )
        assert db.get(State, "b") is None

    def reject_live(*args, **kwargs):
        raise AssertionError("A current index should serve this page")

    with monkeypatch.context() as patch:
        patch.setattr(catalog, "_live_storefront_page", reject_live)
        assert [get(**params) for params in cases] == canonical
    assert get(sort="price-asc") == price_order
    assert get(q="\x00")["products"] == []

    # A newer source transaction can commit during a rebuild. The worker must
    # leave its request pending, and reads must reflect the newer stock.
    ingest("inventory_current", [balance(produto={"id": 3}, saldoAtual=20)])
    built, release = Event(), Event()
    snapshot = storefront_index._snapshot

    def delayed_snapshot(*args):
        result = snapshot(*args)
        built.set()
        assert release.wait(10)
        return result

    with monkeypatch.context() as patch, ThreadPoolExecutor(max_workers=1) as pool:
        patch.setattr(storefront_index, "_snapshot", delayed_snapshot)
        refresh = pool.submit(refresh_one_catalog)
        try:
            assert built.wait(10)
            ingest("inventory_current", [balance(produto={"id": 3}, saldoAtual=0)])
            assert {row["reference"] for row in get()["products"]} == {"TENIS-2"}
        finally:
            release.set()
        assert not refresh.result(10)
    with Session() as db:
        state = db.get(State, "a")
        assert state.published_revision != state.revision
    assert refresh_one_catalog()
    with monkeypatch.context() as patch:
        patch.setattr(catalog, "_live_storefront_page", reject_live)
        assert {row["reference"] for row in get()["products"]} == {"TENIS-2"}

    with Session.begin() as db:
        stream = db.scalar(
            select(SyncStream).where(SyncStream.connection_id == "conn-a")
        )
        stream.last_success_at = now() - timedelta(hours=25)
    assert client.get(endpoint, params={"page": 1}).status_code == 503


def test_storefront_config_avoids_product_queries_and_ranks_the_published_index(
    monkeypatch,
):
    from sqlalchemy import event
    from app.db import engine
    from app.integrations import catalog
    from app import storefront_index

    monkeypatch.setattr(storefront_index, "REFRESH_DELAY", timedelta())
    root = "/api/v1/stores/a"
    config = root + "/storefront"
    public = "/api/v1/public/stores/a?page=1&limit=1"
    clock = now()
    ingest(
        "products",
        [
            product(
                1,
                descricao="Estoque antigo",
                permiteVenda=True,
                codigoReferenciaBase="ANTIGO",
                dataCriacao=(clock - timedelta(days=300)).isoformat(),
                valorAtributos=[{"nome": "EDIÇÃO", "valor": "Clássica"}],
            ),
            product(
                2,
                descricao="Cadastro recente",
                permiteVenda=True,
                codigoReferenciaBase="RECENTE",
                dataCriacao=(clock - timedelta(days=2)).isoformat(),
            ),
        ],
    )
    ingest(
        "inventory_current",
        [
            balance(produto={"id": 1}, saldoAtual=20),
            balance(produto={"id": 2}, saldoAtual=4),
        ],
    )
    refresh_inventory()
    assert client.get(public).json()["products"][0]["reference"] == "ANTIGO"

    statements = []

    def record_query(conn, cursor, statement, params, context, many):
        statements.append(statement.lower())

    event.listen(engine, "before_cursor_execute", record_query)
    try:
        settings = client.get(config + "/presentation", headers=HEAD).json()
        assert "variant:EDIÇÃO" in {item["key"] for item in settings["fields"]}
        assert (
            client.put(
                config + "/presentation",
                headers=HEAD,
                json={
                    **settings["presentation"],
                    "secondary_filters": ["category", "variant:EDIÇÃO"],
                },
            ).status_code
            == 200
        )
        assert client.get(config + "/discounts", headers=HEAD).status_code == 200
        for key, stock, recent in (("stock", 100, 0), ("recent", 0, 100)):
            response = client.put(
                root + "/policies/ranking_profile/" + key,
                headers=HEAD,
                json={
                    "name": key,
                    "config": {
                        "algorithm": "stock-recency-v1",
                        "weights": {"stock": stock, "recent": recent},
                        "parameters": {"stock_target": 100000, "recent_days": 3650},
                    },
                },
            )
            assert response.status_code == 200, response.text
        result = client.patch(
            config + "/display",
            headers=HEAD,
            json={
                "default_sort": "merchandising",
                "default_profile_id": "recent",
                "display_name": "Vitrine Configurada",
                "show_prices": False,
            },
        )
        assert result.status_code == 200, result.text
        assert (
            client.get(config + "/merchandising", headers=HEAD).json()["display"][
                "show_prices"
            ]
            is False
        )
        assert client.get(config + "/merchandising").status_code == 401
        assert (
            client.get(
                "/api/v1/stores/b/storefront/merchandising", headers=HEAD
            ).status_code
            == 403
        )
    finally:
        event.remove(engine, "before_cursor_execute", record_query)
    assert statements and not any(
        "erp_products" in sql
        or "erp_inventory_balances" in sql
        or "storefront_catalog_variants" in sql
        for sql in statements
    )

    live = client.get(public)
    assert live.status_code == 200, live.text
    assert live.json()["products"][0]["reference"] == "RECENTE"
    assert live.json()["name"] == "Vitrine Configurada"
    assert storefront_index.refresh_one_catalog()

    def fail_live(*args, **kwargs):
        raise AssertionError("Merchandising should use the current storefront index")

    monkeypatch.setattr(catalog, "_live_storefront_page", fail_live)

    def get_first(query=""):
        result = client.get(public + query)
        assert result.status_code == 200, result.text
        return result.json()["products"][0]["reference"]

    assert get_first() == "RECENTE"
    assert get_first("&sort=name") == "RECENTE"

    schedule = root + "/policies/ranking_schedule/current"
    window = {
        "starts_at": (clock - timedelta(minutes=1)).isoformat(),
        "expires_at": (clock + timedelta(hours=1)).isoformat(),
        "profile_id": "stock",
    }
    assert client.put(schedule, json=window, headers=HEAD).status_code == 200
    assert get_first() == "ANTIGO"
    assert (
        client.put(
            schedule, json={**window, "canceled": True}, headers=HEAD
        ).status_code
        == 200
    )
    assert get_first() == "RECENTE"


def test_storefront_sorts_sales_and_recency_with_photoless_cards_last(monkeypatch):
    import json

    from app import storefront_index
    from app.integrations import catalog
    from test_erp import order

    monkeypatch.setattr(storefront_index, "REFRESH_DELAY", timedelta())
    products = [(1, "A", 50), (2, "B", 3), (3, "C", 1)]
    ingest("products", [
        product(id_, descricao=reference, codigoReferenciaBase=reference, permiteVenda=True,
                categorias=[{"nivel": "CATEGORIA", "nome": "Acessórios"}],
                dataCriacao=(now() - timedelta(days=days)).isoformat())
        for id_, reference, days in products
    ])
    ingest("inventory_current", [
        balance(produto={"id": id_}, saldoAtual=id_ * 10) for id_, _, _ in products
    ])
    ingest("sales_orders", [order(data=(now() - timedelta(days=1)).isoformat(), itens=[
        {"produto": {"id": id_}, "quantidade": quantity, "valorTotal": "100.01"}
        for id_, quantity in ((1, 8), (2, 1), (3, 99))
    ])])
    refresh_inventory()
    with Session.begin() as db:
        for reference in ("A", "B"):
            db.add(Record(tenant_id="a", store_id="a", kind="product_media",
                          source_id=reference, data={"reference": reference, "approved": True,
                              "images": [f"https://ik.imagekit.io/test/{reference}.jpg"]}))

        db.add(Record(
            tenant_id="a", store_id="a", kind="product_media", source_id="C",
            data={"reference": "C", "approved": True, "images": ["/media/unavailable.jpg"]},
        ))

    def names(sort, **params):
        facets = json.dumps({"category": ["value:acessorios"]})
        response = client.get("/api/v1/public/stores/a", params={"sort": sort, "page": 1, "facets": facets, **params})
        assert response.status_code == 200, response.text
        return [product["name"] for product in response.json()["products"]]

    assert names("best-sellers") == ["A", "B", "C"]
    assert names("newest") == ["B", "A", "C"]
    assert names("newest", limit=1) == ["B"]
    assert storefront_index.refresh_one_catalog()
    assert names("newest") == ["B", "A", "C"]
    assert names("newest", limit=1, page=3) == ["C"]
    assert names("default", limit=1, page=3) == ["C"]

    def reject_live_scan(*args, **kwargs):
        pytest.fail("Best sellers should rank the current storefront snapshot")

    monkeypatch.setattr(catalog, "_live_storefront_page", reject_live_scan)
    assert names("best-sellers") == ["A", "B", "C"]
    assert names("best-sellers", limit=1, page=3) == ["C"]


def test_excluded_remote_photo_sorts_last_before_pagination(monkeypatch):
    from app import storefront_index

    monkeypatch.setattr(storefront_index, "REFRESH_DELAY", timedelta())
    stale = "https://ik.imagekit.io/fixtures/Old%20Photo.jpg"
    fresh = "https://ik.imagekit.io/fixtures/Current.jpg"
    ingest("products", [
        product(
            id=product_id, descricao=name, permiteVenda=True,
            codigoReferenciaBase=f"REF-{product_id}",
            urlsFotosProduto=[url],
            categorias=[{"nivel": "CATEGORIA", "nome": "Acessórios"}],
        )
        for product_id, name, url in (
            (1, "Peça A", stale + "?signature=rotates"),
            (2, "Peça B", fresh),
        )
    ])
    ingest("inventory_current", [
        balance(produto={"id": product_id}, saldoAtual=10)
        for product_id in (1, 2)
    ])
    refresh_inventory()
    assert client.put(
        "/api/v1/stores/a/catalog-configuration",
        headers=HEAD,
        json={"version": 0, "rules": {"media": {"excluded_image_paths": [stale]}}},
    ).status_code == 200

    def verify():
        endpoint = "/api/v1/public/stores/a"
        params = {
            "limit": 1, "q": "Peça", "sort": "name",
            "facets": '{"category":["value:acessorios"]}',
        }
        first = client.get(endpoint, params={"page": 1, **params})
        assert first.status_code == 200, first.text
        (shown,) = first.json()["products"]
        assert (shown["name"], shown["images"]) == ("Peça B", [fresh])
        second = client.get(endpoint, params={"page": 2, **params})
        assert second.status_code == 200, second.text
        (last,) = second.json()["products"]
        assert (last["name"], last["images"]) == ("Peça A", [])
        detail = client.get(endpoint, params={"detail": last["id"]})
        assert detail.json()["products"][0]["images"] == []

    verify()
    assert storefront_index.refresh_one_catalog()
    verify()
