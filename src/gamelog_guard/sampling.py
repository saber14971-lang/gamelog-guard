from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from gamelog_guard.storage import (
    append_jsonl,
    read_jsonl,
    read_latest_jsonl,
    write_jsonl,
    write_parquet,
)


def sample_local_queue(path: Path, sample_size: int) -> list[dict[str, Any]]:
    if not path.exists():
        raise FileNotFoundError(f"Queue file does not exist: {path}")
    return read_latest_jsonl(path, sample_size)


def publish_local(
    input_path: Path,
    queue_path: Path,
    snapshot_path: Path,
    append: bool = False,
) -> int:
    records = read_jsonl(input_path)
    if append:
        count = append_jsonl(queue_path, records)
        snapshot_records = read_jsonl(queue_path)
    else:
        count = write_jsonl(queue_path, records)
        snapshot_records = records
    write_parquet(snapshot_path, snapshot_records)
    return count


def publish_kafka(
    input_path: Path,
    bootstrap_servers: str,
    topic: str,
) -> int:
    try:
        from kafka import KafkaProducer
    except ImportError as exc:
        raise RuntimeError(
            "Kafka support is not installed. Run: pip install -e '.[kafka]'"
        ) from exc

    records = read_jsonl(input_path)
    producer = KafkaProducer(
        bootstrap_servers=bootstrap_servers,
        value_serializer=lambda value: json.dumps(value, ensure_ascii=False).encode("utf-8"),
        acks="all",
    )
    try:
        for record in records:
            producer.send(topic, record)
        producer.flush()
    finally:
        producer.close()
    return len(records)


def sample_kafka(
    bootstrap_servers: str,
    topic: str,
    sample_size: int,
    group_id: str = "gamelog-guard-qa-sampler",
    timeout_seconds: float = 8.0,
) -> list[dict[str, Any]]:
    try:
        from kafka import KafkaConsumer, TopicPartition
    except ImportError as exc:
        raise RuntimeError(
            "Kafka support is not installed. Run: pip install -e '.[kafka]'"
        ) from exc

    consumer = KafkaConsumer(
        bootstrap_servers=bootstrap_servers,
        group_id=group_id,
        enable_auto_commit=False,
        auto_offset_reset="latest",
        value_deserializer=lambda value: json.loads(value.decode("utf-8")),
        consumer_timeout_ms=int(timeout_seconds * 1000),
    )
    try:
        partitions = [
            TopicPartition(topic, partition)
            for partition in (consumer.partitions_for_topic(topic) or set())
        ]
        if not partitions:
            return []
        consumer.assign(partitions)
        end_offsets = consumer.end_offsets(partitions)
        remaining = sample_size
        for index, partition in enumerate(partitions):
            partitions_left = len(partitions) - index
            take = max(1, remaining // partitions_left)
            start_offset = max(0, end_offsets[partition] - take)
            consumer.seek(partition, start_offset)
            remaining = max(0, remaining - take)

        records: list[dict[str, Any]] = []
        deadline = time.monotonic() + timeout_seconds
        while len(records) < sample_size and time.monotonic() < deadline:
            batches = consumer.poll(timeout_ms=500)
            if not batches:
                continue
            for messages in batches.values():
                for message in messages:
                    if isinstance(message.value, dict):
                        records.append(message.value)
                    if len(records) >= sample_size:
                        break
                if len(records) >= sample_size:
                    break
        return records[:sample_size]
    finally:
        consumer.close()
