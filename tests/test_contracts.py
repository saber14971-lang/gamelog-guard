from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from gamelog_guard.contracts import Contract
from gamelog_guard.gate import evaluate_publication_gate
from gamelog_guard.generator import generate_dataset

PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.realtime
def test_normal_dataset_passes_contract() -> None:
    now = datetime.now(timezone.utc)
    dataset = generate_dataset(count=120, anomaly_rate=0, seed=11, now=now)
    contract = Contract.load(PROJECT_ROOT / "contracts/game_behavior_log.yaml")

    report = contract.validate_events(dataset.events, now=now)

    assert report["sample_size"] == 120
    assert report["fatal_finding_count"] == 0
    assert report["warning_finding_count"] == 0
    assert report["status"] == "pass"
    assert report["gate_allowed"] is True


@pytest.mark.realtime
def test_missing_required_field_is_fatal() -> None:
    now = datetime.now(timezone.utc)
    dataset = generate_dataset(count=20, anomaly_rate=0, seed=19, now=now)
    dataset.events[3].pop("event_id")
    contract = Contract.load(PROJECT_ROOT / "contracts/game_behavior_log.yaml")

    report = contract.validate_events(dataset.events, now=now)

    assert report["status"] == "fatal"
    assert any(
        finding["code"] == "required_field" and finding["field"] == "event_id"
        for finding in report["findings"]
    )


@pytest.mark.gate
def test_realtime_failure_ratio_blocks_publication() -> None:
    realtime = {
        "sample_size": 100,
        "status": "fatal",
        "fatal_event_ratio": 0.12,
        "warning_event_ratio": 0.02,
        "thresholds": {
            "max_fatal_event_ratio": 0.05,
            "max_warning_event_ratio": 0.20,
        },
    }
    offline = {"status": "pass", "summary": {"issue_count": 0}}

    gate = evaluate_publication_gate(realtime, offline)

    assert gate["status"] == "blocked"
    assert gate["auto_publish_allowed"] is False
    assert gate["release_tag"] == "blocked"

