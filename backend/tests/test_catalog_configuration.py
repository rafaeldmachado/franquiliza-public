from app.db import Record, Session, Store, StorefrontBrand
from app.storefront_index_models import StorefrontCatalogField
from test_operations import HEAD, client, data  # noqa: F401


def test_brand_defaults_store_overrides_and_catalog_labels_are_data():
    field = "variant:EMBALAGEM"
    brand = "/api/v1/admin/storefront/brands/presentes"
    payload = {
        "name": "Presentes",
        "asset_prefix": "presentes",
        "theme": {},
        "catalog_normalization": {
            "replacements": [{"source": "gift box", "label": "Caixa presenteável"}],
            "field_rules": {
                field: {"rules": [{"label": "Papel", "contains": ["KRAFT"]}]}
            },
        },
        "catalog_behavior": {
            "presentation": {
                "secondary_filters": ["category", field],
                "multi_select": [field],
                "remembered_filter": field,
                "retention_months": 3,
            },
            "field_labels": {field: "Embalagem"},
        },
        "version": 0,
    }
    assert client.put(brand, json=payload, headers=HEAD).status_code == 200
    assert (
        client.put(
            "/api/v1/stores/a/storefront", json={"brand_id": "presentes"}, headers=HEAD
        ).status_code
        == 200
    )
    with Session.begin() as db:
        db.add(
            Record(
                id="gift",
                tenant_id="a",
                store_id="a",
                kind="product",
                source_id="gift",
                data={
                    "name": "Gift Box floral",
                    "category": "Kits",
                    "variant_attributes": {"EMBALAGEM": "KRAFT 300"},
                    "stock": 0.75,
                },
            )
        )

    public = "/api/v1/public/stores/a"
    query = {
        "page": 1,
        "q": "gift box",
        "facets": '{"variant:EMBALAGEM":["value:papel"]}',
    }
    result = client.get(public, params=query)
    assert result.status_code == 200, result.text
    contents = result.json()
    assert [
        (product["name"], product["stock"]) for product in contents["products"]
    ] == [
        ("Caixa presenteável floral", 0.75),
    ]
    assert contents["products"][0]["facets"][field] == ["Papel"]
    assert contents["presentation"]["remembered_filter"] == field
    assert contents["presentation"]["retention_months"] == 3
    assert client.get(public, params={"q": "caixa presenteável"}).json()["products"]

    endpoint = "/api/v1/stores/a/catalog-configuration"
    override = {"rules": {"stock": {"minimum": 1}}, "version": 0}
    assert client.put(endpoint, json=override).status_code == 401
    assert (
        client.put(
            endpoint.replace("/a/", "/b/"), json=override, headers=HEAD
        ).status_code
        == 403
    )
    assert client.put(endpoint, json=override, headers=HEAD).json() == {"version": 1}
    assert client.put(endpoint, json=override, headers=HEAD).json() == {"version": 1}
    assert (
        client.put(endpoint, json={"rules": {}, "version": 0}, headers=HEAD).status_code
        == 409
    )
    assert client.get(public, params=query).json()["products"] == []
    assert (
        client.get(public, params=query).json()["presentation"]["remembered_filter"]
        == field
    )

    assert (
        client.put(endpoint, json={"rules": {}, "version": 1}, headers=HEAD).status_code
        == 200
    )
    assert client.get(public, params=query).json()["products"]
    assert (
        client.get("/api/v1/public/stores/b").json()["presentation"][
            "remembered_filter"
        ]
        is None
    )


def test_brand_identifier_does_not_enable_a_catalog_policy():
    payload = {"name": "Milon", "asset_prefix": "exemplo", "theme": {}, "version": 0}
    assert (
        client.put(
            "/api/v1/admin/storefront/brands/milon", json=payload, headers=HEAD
        ).status_code
        == 200
    )
    with Session.begin() as db:
        db.get(Store, "a").storefront_brand_id = "milon"
        db.add(
            Record(
                id="explicit-stock",
                tenant_id="a",
                store_id="a",
                kind="product",
                source_id="stock",
                data={"name": "Jeans", "stock": 0.5},
            )
        )
    contents = client.get("/api/v1/public/stores/a", params={"page": 1}).json()
    assert contents["presentation"]["remembered_filter"] is None
    assert [row["name"] for row in contents["products"]] == ["Jeans"]


def test_field_rules_normalize_multiple_catalog_columns_and_adopt_legacy_categories():
    brand = "/api/v1/admin/storefront/brands/exemplo"
    group = "classification:GRUPO"
    gender = "classification:GENERO"
    size = "variant:TAMANHO"
    payload = {
        "name": "Exemplo",
        "asset_prefix": "exemplo",
        "theme": {},
        "version": 0,
        "catalog_normalization": {
            "category_source": "GRUPO",
            "category_rules": [{"label": "Acessórios", "contains": ["ACESS"]}],
            "category_fallback": "Outros",
            "field_rules": {
                gender: {"format": "lowercase"},
                size: {
                    "rules": [{"equals": ["RN"], "label": "Recém-nascido"}],
                    "format": "age_in_months",
                },
            },
        },
    }
    response = client.put(brand, json=payload, headers=HEAD)
    assert response.status_code == 200, response.text
    with Session.begin() as db:
        db.get(Store, "a").storefront_brand_id = "exemplo"
        # An existing brand can still contain the legacy keys saved by older releases.
        db.get(StorefrontBrand, "exemplo").catalog_normalization = payload[
            "catalog_normalization"
        ]
        db.add_all(
            StorefrontCatalogField(tenant_id="a", store_id="a", key=key)
            for key in (group, gender, size)
        )
        for index, raw_size in enumerate(("RN", "03A06M", "12", "1M")):
            db.add(
                Record(
                    id=f"example-{index}",
                    tenant_id="a",
                    store_id="a",
                    source_id=f"example-{index}",
                    kind="product",
                    data={
                        "name": f"Produto {index}",
                        "stock": 1,
                        "category": "Original",
                        "classifications": [
                            {"scheme": "GRUPO", "name": "ACESS INFANTIL"},
                            {"scheme": "GENERO", "name": "FEMININO"},
                        ],
                        "variant_attributes": {"TAMANHO": raw_size},
                    },
                )
            )
    endpoint = "/api/v1/stores/a/storefront/presentation"
    groups = {
        size: [{"label": "Bebê", "values": ["Recém-nascido", "1 mês", "3 a 6 meses"]}]
    }
    presentation = {
        "secondary_filters": [group, "category", size, gender],
        "multi_select": [size],
        "filter_groups": groups,
    }
    assert client.put(endpoint, json=presentation, headers=HEAD).status_code == 200
    invalid = {
        **presentation,
        "filter_groups": {
            size: [
                *groups[size],
                {"label": "Outro", "values": ["1 mês"]},
            ]
        },
    }
    assert client.put(endpoint, json=invalid, headers=HEAD).status_code == 422
    assert (
        client.get(endpoint, headers=HEAD).json()["presentation"]["filter_groups"]
        == groups
    )

    result = client.get("/api/v1/public/stores/a?page=1").json()
    assert result["presentation"]["filter_groups"] == groups
    assert {product["facets"][size][0] for product in result["products"]} == {
        "Recém-nascido",
        "3 a 6 meses",
        "1 mês",
        "12",
    }
    for product in result["products"]:
        assert product["category"] == "Acessórios"
        assert product["facets"][group] == ["Acessórios"]
        assert product["facets"]["category"] == ["Acessórios"]
        assert product["facets"][gender] == ["feminino"]
    with Session() as db:
        assert (
            db.get(Record, "example-1").data["variant_attributes"][size.split(":")[1]]
            == "03A06M"
        )
