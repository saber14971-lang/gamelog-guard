from __future__ import annotations

from pathlib import Path

from gamelog_guard.anomaly import detect_anomalies
from gamelog_guard.generator import generate_metric_history
from gamelog_guard.storage import write_parquet


def test_three_sigma_detects_injected_spike(tmp_path: Path) -> None:
    metrics_path = tmp_path / "metrics.parquet"
    write_parquet(metrics_path, generate_metric_history(days=30, seed=31))

    report = detect_anomalies(metrics_path, metrics=["login_count", "gacha_count"])

    assert report["status"] == "warning"
    assert report["summary"]["anomaly_count"] >= 1
    assert any(
        item["metric"] == "login_count" and item["rule"] == "3-sigma"
        for item in report["anomalies"]
    )

