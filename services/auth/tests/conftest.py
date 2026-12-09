import pytest
from fastapi.testclient import TestClient

from auth_service.config import Settings
from auth_service.main import create_app

SECRET = "test-secret-test-secret-test-secret-123"


@pytest.fixture
def settings():
    return Settings(database_url="sqlite://", jwt_secret=SECRET, password_iterations=1000,
                    admin_email="Admin@Shop.test", admin_password="admin-pass-123", token_ttl_seconds=600)


@pytest.fixture
def client(settings):
    return TestClient(create_app(settings))


def register(client, email="alice@example.com", password="s3cretpass"):
    return client.post("/register", json={"email": email, "password": password})


def login(client, email="alice@example.com", password="s3cretpass"):
    return client.post("/login", json={"email": email, "password": password})
