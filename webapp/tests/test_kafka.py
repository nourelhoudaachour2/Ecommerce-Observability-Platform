from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.services.kafka import consumer, producer


@pytest.fixture
def kafka(monkeypatch):
    fake = MagicMock()
    monkeypatch.setattr(producer, "_producer", None)
    monkeypatch.setattr(producer, "KafkaProducer", MagicMock(return_value=fake))
    return fake


def test_logs_are_published_with_one_producer(kafka):
    assert producer.publish_logs([{"level": "INFO"}, {"level": "ERROR"}]) == 2
    assert producer.publish_log({"level": "WARN"}) is True
    assert producer.KafkaProducer.call_count == 1
    assert kafka.send.call_count == 3
    assert kafka.send.call_args.args == ("ecommerce-logs",)


def test_kafka_down_is_reported(kafka):
    kafka.send.side_effect = RuntimeError("down")
    assert producer.publish_log({"level": "INFO"}) is False
    assert producer.publish_logs([{"level": "INFO"}]) == 0


def test_a_log_must_be_an_object(kafka):
    with pytest.raises(ValueError):
        producer.publish_log("text")


def test_close_producer(kafka):
    producer.get_producer()
    producer.close_producer()
    kafka.close.assert_called_once()
    assert producer._producer is None


def test_batch_is_committed_only_when_indexed():
    reader, messages = MagicMock(), [SimpleNamespace(value={"level": "INFO"})]
    with patch.object(consumer.helpers, "bulk", return_value=(1, [])) as bulk:
        consumer.process_batch(reader, None, messages)
    assert bulk.call_args.args[1] == [{"_index": "logs-ecommerce", "_source": {"level": "INFO"}}]
    reader.commit.assert_called_once()

    reader.reset_mock()
    with patch.object(consumer.helpers, "bulk", return_value=(0, [{"error": "mapping"}])):
        with pytest.raises(RuntimeError):
            consumer.process_batch(reader, None, messages)
    reader.commit.assert_not_called()


def test_consumer_reads_then_closes():
    reader = MagicMock()
    reader.poll.side_effect = [{"partition": ["log"]}, KeyboardInterrupt]
    with patch.object(consumer, "KafkaConsumer", return_value=reader), \
            patch.object(consumer, "Elasticsearch") as es, \
            patch.object(consumer, "process_batch") as process:
        consumer.main()
    process.assert_called_once_with(reader, es.return_value, ["log"])
    reader.close.assert_called_once()
