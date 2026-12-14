from unittest.mock import patch, MagicMock
from app import create_app


def setup_client():
    app = create_app()
    app.config["TESTING"] = True
    return app.test_client()


@patch("app.health.Elasticsearch")
def test_check_elasticsearch_up(mock_es):
    from app.health import check_elasticsearch

    mock_es.return_value.ping.return_value = True

    assert check_elasticsearch({"ES_URL": "http://test"}) is True


@patch("app.health.Elasticsearch")
def test_check_elasticsearch_down(mock_es):
    from app.health import check_elasticsearch

    mock_es.return_value.ping.return_value = False

    assert check_elasticsearch({"ES_URL": "http://test"}) is False


@patch("app.health.MongoClient")
def test_check_mongodb_up(mock_mongo):
    from app.health import check_mongodb

    assert check_mongodb({"MONGO_URI": "mongodb://test"}) is True
    mock_mongo.return_value.close.assert_called_once()


@patch("app.health.MongoClient")
def test_check_mongodb_down(mock_mongo):
    from app.health import check_mongodb

    mock_mongo.return_value.admin.command.side_effect = Exception("connection error")

    try:
        check_mongodb({"MONGO_URI": "mongodb://test"})
        assert False
    except Exception as exc:
        assert str(exc) == "connection error"

    mock_mongo.return_value.close.assert_called_once()


@patch("app.health.redis.Redis")
def test_check_redis_up(mock_redis):
    from app.health import check_redis

    mock_redis.return_value.ping.return_value = True

    assert check_redis({"REDIS_HOST": "redis", "REDIS_PORT": 6379}) is True


@patch("app.health.redis.Redis")
def test_check_redis_down(mock_redis):
    from app.health import check_redis

    mock_redis.return_value.ping.return_value = False

    assert check_redis({"REDIS_HOST": "redis", "REDIS_PORT": 6379}) is False


@patch("app.health.check_redis", return_value=True)
@patch("app.health.check_mongodb", return_value=True)
@patch("app.health.check_elasticsearch", return_value=True)
def test_check_all_healthy(mock_es, mock_mongo, mock_redis):
    from app.health import check_all

    result = check_all({})

    assert result == {
        "elasticsearch": "up",
        "mongodb": "up",
        "redis": "up",
    }


@patch("app.health.check_redis", side_effect=ConnectionError())
@patch("app.health.check_mongodb", return_value=True)
@patch("app.health.check_elasticsearch", return_value=True)
def test_check_all_redis_down(mock_es, mock_mongo, mock_redis):
    from app.health import check_all

    result = check_all({})

    assert result["redis"] == "down: ConnectionError"
    assert result["mongodb"] == "up"
    assert result["elasticsearch"] == "up"


@patch("app.routes.main.check_all")
def test_health_endpoint_healthy(mock_check):
    mock_check.return_value = {
        "elasticsearch": "up",
        "mongodb": "up",
        "redis": "up",
    }

    response = setup_client().get("/health")

    assert response.status_code == 200
    assert response.json["status"] == "ok"


@patch("app.routes.main.check_all")
def test_health_endpoint_degraded(mock_check):
    mock_check.return_value = {
        "elasticsearch": "up",
        "mongodb": "down",
        "redis": "up",
    }

    response = setup_client().get("/health")

    assert response.status_code == 503
    assert response.json["status"] == "degraded"

