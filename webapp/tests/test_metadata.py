from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from kafka.structs import TopicPartition

from app import create_app
from app.services import metadata_service as service


def answer(data):
    return MagicMock(json=MagicMock(return_value=data))


def test_elasticsearch():
    pages = {
        "_cluster/health": {
            "cluster_name": "docker-cluster", "status": "yellow", "number_of_nodes": 1,
            "active_shards": 3, "unassigned_shards": 1,
        },
        "": {"version": {"number": "8.19.26"}},
        "_cat/indices": [
            {"index": "logs-ecommerce", "docs.count": "40", "store.size": "900"},
            {"index": ".kibana", "docs.count": "5", "store.size": "100"},
        ],
    }
    with patch.object(service, "requests") as web:
        web.get.side_effect = lambda url, **_: answer(pages[url.removeprefix("http://es:9200/")])
        web.post.return_value = answer({"aggregations": {"per_day": {"buckets": []}}})
        result = service.get_elasticsearch_metadata("http://es:9200/")
    assert (result["total_indices"], result["total_documents"]) == (1, 40)
    assert [day["total"] for day in result["daily_documents"]] == [40] * 7


def test_mongodb():
    db = MagicMock()
    db.name = "logs_platform"
    db.list_collection_names.return_value = ["users"]
    db.command.side_effect = lambda name, *_: (
        {"collections": 1, "objects": 2} if name == "dbStats" else {"count": 2, "nindexes": 2}
    )
    result = service.get_mongodb_metadata(db)
    assert result["total_documents"] == 2
    assert result["collections"][0] == {
        "name": "users", "documents": 2, "storage_bytes": 0, "indexes": 2,
    }


def test_redis_hit_rate():
    client = MagicMock()
    client.info.return_value = {"keyspace_hits": 3, "keyspace_misses": 1}
    assert service.get_redis_metadata(client)["cache_hit_rate"] == 75
    client.info.return_value = {}
    assert service.get_redis_metadata(client)["cache_hit_rate"] is None


def test_logstash():
    data = {"version": "8.19.26", "pipelines": {
        "csv": {"events": {"in": 10, "out": 9}}, "json": {"events": {"in": 5, "out": 5}},
    }}
    with patch.object(service, "requests") as web:
        web.get.return_value = answer(data)
        result = service.get_logstash_metadata()
    assert (result["total_events_in"], result["total_events_out"]) == (15, 14)


def test_kafka_lag():
    partition = TopicPartition("ecommerce-logs", 0)
    with patch("kafka.KafkaConsumer") as reader, patch("kafka.admin.KafkaAdminClient") as admin:
        admin.return_value.describe_topics.return_value = [
            {"partitions": [{"partition": 0, "replicas": [1]}]}
        ]
        admin.return_value.list_consumer_group_offsets.return_value = {
            partition: SimpleNamespace(offset=90)
        }
        reader.return_value.end_offsets.return_value = {partition: 100}
        reader.return_value.beginning_offsets.return_value = {partition: 20}
        result = service.get_kafka_metadata()
    assert (result["total_messages"], result["consumer_lag"]) == (80, 10)


def test_one_component_down_gives_a_partial_result():
    names = ("elasticsearch", "mongodb", "redis", "logstash")
    with patch.multiple("app.routes.metadata", **{
        f"get_{name}_metadata": MagicMock(return_value={"technology": name}) for name in names
    }, get_kafka_metadata=MagicMock(side_effect=OSError)):
        response = create_app().test_client().get("/metadata")
    assert response.status_code == 200
    assert response.json["status"] == "partial"
    assert response.json["available_components"] == 4
    assert response.json["components"]["kafka"]["status"] == "unavailable"
