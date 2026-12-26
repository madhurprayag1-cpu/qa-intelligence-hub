"""The first catalog reads on an empty product table all answer 200.

The first read stores the built-in catalog. Two first reads at the same time
both find the table empty and both try to store it; the unique key lets one of
them win. The other one must read the stored rows instead of failing.

The test uses its own SQLite file, so the shared test catalog is not touched,
and lets the second writer commit at the exact moment between the check and the
write, so the race happens on every run.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.core.errors import register_error_handlers
from app.db.database import get_db
from app.models.ecommerce import EcomProductModel
from app.routers import ecommerce


@pytest.fixture
def sessions(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'catalog.db'}", connect_args={"check_same_thread": False})
    EcomProductModel.__table__.create(engine)
    yield sessionmaker(bind=engine, autoflush=False)
    engine.dispose()


@pytest.fixture
def shop(sessions):
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(ecommerce.router)

    def own_db():
        with sessions() as db:
            yield db

    app.dependency_overrides[get_db] = own_db
    return TestClient(app, raise_server_exceptions=False)


def _another_request_writes_first(monkeypatch, sessions, change=lambda row: None) -> None:
    """Commits the catalog in a second session when the request builds its first row."""
    build_row = ecommerce._product_row
    done = []

    def build_row_late(product):
        if not done:
            done.append(True)
            with sessions() as other:
                rows = [build_row(p) for p in ecommerce._PRODUCT_STORE.values()]
                for row in rows:
                    change(row)
                other.add_all(rows)
                other.commit()
        return build_row(product)

    monkeypatch.setattr(ecommerce, "_product_row", build_row_late)


def test_a_first_read_that_loses_the_race_lists_the_stored_catalog(shop, sessions, monkeypatch):
    def rename(row):
        row.name = f"stored {row.sku}"

    _another_request_writes_first(monkeypatch, sessions, rename)
    response = shop.get("/ecommerce/products")

    assert response.status_code == 200, response.text
    products = response.json()
    assert len(products) == len(ecommerce._PRODUCT_STORE) > 0
    assert all(p["name"] == f"stored {p['sku']}" for p in products), "the answer must come from the stored rows"
    with sessions() as db:
        assert db.query(EcomProductModel).count() == len(products)


def test_a_database_that_refuses_the_rows_for_another_reason_is_still_503(shop, sessions):
    with sessions() as db:
        db.execute(
            text(
                "CREATE TRIGGER refuse BEFORE INSERT ON ecommerce_products "
                "BEGIN SELECT RAISE(ABORT, 'CHECK constraint failed: test'); END"
            )
        )
        db.commit()
    assert shop.get("/ecommerce/products").status_code == 503
