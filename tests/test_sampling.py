from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from gamelog_guard.sampling import publish_local, sample_local_queue
from gamelog_guard.storage import write_jsonl


@pytest.mark.realtime
def test_local_queue_samples_latest_and_snapshot_tracks_appends(tmp_path: Path) -> None:
    first_batch = [{"event_id": f"evt-{index}"} for index in range(3)]
    second_batch = [{"event_id": "evt-3"}, {"event_id": "evt-4"}]
    input_path = tmp_path / "batch.jsonl"
    queue_path = tmp_path / "queue.jsonl"
    snapshot_path = tmp_path / "snapshot.parquet"
    write_jsonl(input_path, first_batch)

    publish_local(input_path, queue_path, snapshot_path)
    write_jsonl(input_path, second_batch)
    publish_local(input_path, queue_path, snapshot_path, append=True)

    latest = sample_local_queue(queue_path, 2)
    snapshot = pd.read_parquet(snapshot_path)

    assert [item["event_id"] for item in latest] == ["evt-3", "evt-4"]
    assert len(snapshot) == 5
