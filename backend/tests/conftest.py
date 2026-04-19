import pytest
from fastapi.testclient import TestClient
from httpx import AsyncClient, ASGITransport

from app.main import app
from app.core.config import get_settings


@pytest.fixture(scope="session")
def settings():
    return get_settings()


@pytest.fixture
def client():
    """Sync test client for simple endpoint tests."""
    with TestClient(app) as c:
        yield c


@pytest.fixture
async def async_client():
    """Async test client for testing async endpoints."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac
