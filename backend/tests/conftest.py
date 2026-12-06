"""Shared setup for integration suites that recreate the PostgreSQL schema."""

import pytest
from sqlalchemy import text


@pytest.fixture
def recreated_schema():
    from app.db import Base, engine
    from app.integrations.datasets import DATASET_VIEWS

    assert engine.url.database.endswith("_test"), (
        "Tests require an isolated *_test database"
    )
    with engine.begin() as db:
        db.execute(text("""
            DROP VIEW IF EXISTS erp_reporting_sales, erp_reporting_receipts,
                erp_visible_parties, crm_visible_customers, erp_party_sources, erp_visible_streams,
                erp_shared_stream_checkpoints, erp_visible_products, erp_product_sources, erp_dataset_routes
        """))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with engine.begin() as db:
        for statement in DATASET_VIEWS:
            db.execute(text(statement))
