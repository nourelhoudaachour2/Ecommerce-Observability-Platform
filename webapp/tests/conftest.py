import fakeredis
import mongomock
import pytest

from app import create_app

# mongomock ne connait pas encore l'option "sort" ajoutee par les versions recentes de pymongo
_add_update = mongomock.collection.BulkOperationBuilder.add_update


def _add_update_without_sort(self, *args, sort=None, **kwargs):
    return _add_update(self, *args, **kwargs)


mongomock.collection.BulkOperationBuilder.add_update = _add_update_without_sort


@pytest.fixture(autouse=True)
def database_in_memory(monkeypatch):
    """Aucun test unitaire ne touche la vraie base MongoDB."""
    monkeypatch.setattr("app.MongoClient", mongomock.MongoClient)


@pytest.fixture(autouse=True)
def open_access(request, monkeypatch):
    """Les tests des autres modules ne passent pas par le login (voir test_auth.py)."""
    if request.module.__name__.split(".")[-1] not in ("test_auth",):
        monkeypatch.setattr("app.services.auth.access_error", lambda: None)


@pytest.fixture
def auth_app(monkeypatch):
    """Application avec le vrai controle d'acces, MongoDB et Redis en memoire."""
    monkeypatch.setenv("ADMIN_EMAIL", "Admin@Example.com")
    monkeypatch.setenv("ADMIN_PASSWORD", "FirstPass1")
    store = fakeredis.FakeRedis()
    monkeypatch.setattr("app.services.auth.redis_client", lambda: store)
    monkeypatch.setattr("app.MongoClient", mongomock.MongoClient)
    app = create_app()
    app.config["TESTING"] = True
    app.session_interface.client = store
    return app
