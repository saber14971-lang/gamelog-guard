from __future__ import annotations

import json
from pathlib import Path

import pytest

from gamelog_guard.pipeline import run_pipeline

PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.offline
@pytest.mark.gate
def test_end_to_end_clean_pipeline(tmp_path: Path) -> None:
    artifacts = run_pipeline(
        root=tmp_path,
        contract_path=PROJECT_ROOT / "contracts/game_behavior_log.yaml",
        checks_path=PROJECT_ROOT / "contracts/offline_checks.yaml",
        count=160,
        anomaly_rate=0,
        seed=5,
        sample_size=160,
    )

    realtime = json.loads(artifacts.realtime_report.read_text(encoding="utf-8"))
    offline = json.loads(artifacts.offline_report.read_text(encoding="utf-8"))
    gate = json.loads(artifacts.gate_report.read_text(encoding="utf-8"))

    assert realtime["fatal_event_ratio"] == 0
    assert offline["summary"]["passed_checks"] == offline["summary"]["check_count"]
    assert offline["gate_allowed"] is True
    assert gate["auto_publish_allowed"] is True
    assert artifacts.html_report.exists()
    assert "GameLog Guard 数据质量报告" in artifacts.html_report.read_text(
        encoding="utf-8"
    )


@pytest.mark.offline
def test_injected_anomalies_are_visible_offline(tmp_path: Path) -> None:
    artifacts = run_pipeline(
        root=tmp_path,
        contract_path=PROJECT_ROOT / "contracts/game_behavior_log.yaml",
        checks_path=PROJECT_ROOT / "contracts/offline_checks.yaml",
        count=180,
        anomaly_rate=0.20,
        seed=13,
        sample_size=180,
    )

    offline = json.loads(artifacts.offline_report.read_text(encoding="utf-8"))
    failed_names = {
        check["name"] for check in offline["checks"] if check["status"] == "fatal"
    }

    assert "event_id_unique" in failed_names
    assert "event_type_enum" in failed_names
    assert "server_id_allowed" in failed_names
    assert "business_range" in failed_names

