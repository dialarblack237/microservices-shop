import pytest
from fastapi.testclient import TestClient

from catalog_service.config import Settings
from catalog_service.main import create_app
from common.security import create_token

SECRET = "test-secret-test-secret-test-secret-123"


def auth(role="user", sub="1"):
    return {"Authorization": "Bearer " + create_token(SECRET, sub, f"{role}@example.com", role)}


@pytest.fixture
def client():
    app = create_app(Settings(database_url="sqlite://", jwt_secret=SECRET, seed_demo_data=True))
    return TestClient(app)


@pytest.fixture
def admin():
    return auth("admin")


@pytest.fixture
def svc():
    return auth("service", "orders-service")


def product_payload(**over):
    data = {"sku": "NEW-1", "name": "Widget", "description": "d", "price_cents": 999, "stock": 5}
    data.update(over)
    return data
