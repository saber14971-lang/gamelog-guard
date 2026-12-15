from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from gamelog_guard.anomaly import detect_anomalies
from gamelog_guard.contracts import Contract
from gamelog_guard.gate import evaluate_publication_gate
from gamelog_guard.generator import generate_dataset, generate_metric_history
from gamelog_guard.offline import run_offline_checks
from gamelog_guard.reporting import build_html_report
from gamelog_guard.sampling import publish_local, sample_local_queue
from gamelog_guard.storage import write_json, write_jsonl, write_parquet
from gamelog_guard.warehouse import materialize_warehouse


@dataclass(slots=True)
class PipelineArtifacts:
    root: Path
    events: Path
    orders: Path
    queue: Path
    snapshot: Path
    warehouse: Path
    realtime_report: Path
    offline_report: Path
    anomaly_report: Path
    gate_report: Path
    html_report: Path
    summary: Path

    def as_dict(self) -> dict[str, str]:
        return {
            "root": str(self.root),
            "events": str(self.events),
            "orders": str(self.orders),
            "queue": str(self.queue),
            "snapshot": str(self.snapshot),
            "warehouse": str(self.warehouse),
            "realtime_report": str(self.realtime_report),
            "offline_report": str(self.offline_report),
            "anomaly_report": str(self.anomaly_report),
            "gate_report": str(self.gate_report),
            "html_report": str(self.html_report),
            "summary": str(self.summary),
        }


def run_pipeline(
    *,
    root: Path,
    contract_path: Path,
    checks_path: Path,
    count: int = 500,
    anomaly_rate: float = 0.08,
    seed: int = 42,
    sample_size: int | None = None,
    max_fatal_ratio: float | None = None,
) -> PipelineArtifacts:
    root = root.resolve()
    data_dir = root / "data"
    report_dir = root / "reports"
    warehouse_dir = data_dir / "warehouse"
    data_dir.mkdir(parents=True, exist_ok=True)
    report_dir.mkdir(parents=True, exist_ok=True)

    events_path = data_dir / "raw_events.jsonl"
    orders_path = data_dir / "source_orders.jsonl"
    queue_path = data_dir / "queue" / "game_behavior_log.jsonl"
    snapshot_path = data_dir / "queue" / "source_events.parquet"
    metric_history_path = data_dir / "metric_history.parquet"
    realtime_report_path = report_dir / "realtime.json"
    offline_report_path = report_dir / "offline.json"
    anomaly_report_path = report_dir / "anomaly.json"
    gate_report_path = report_dir / "gate.json"
    html_report_path = report_dir / "quality_report.html"
    summary_path = report_dir / "run_summary.json"

    now = datetime.now(timezone.utc)
    dataset = generate_dataset(count=count, anomaly_rate=anomaly_rate, seed=seed, now=now)
    write_jsonl(events_path, dataset.events)
    write_jsonl(orders_path, dataset.orders)

    metric_history = generate_metric_history(days=30, seed=seed)
    write_parquet(metric_history_path, metric_history)

    publish_local(events_path, queue_path, snapshot_path, append=False)
    contract = Contract.load(contract_path)
    effective_sample_size = sample_size or contract.default_sample_size
    sampled_events = sample_local_queue(queue_path, effective_sample_size)
    realtime_report = contract.validate_events(sampled_events, now=datetime.now(timezone.utc))
    write_json(realtime_report_path, realtime_report)

    materialize_warehouse(queue_path, orders_path, warehouse_dir)
    offline_report = run_offline_checks(
        contract_path=contract_path,
        checks_path=checks_path,
        warehouse_dir=warehouse_dir,
        source_events_path=snapshot_path,
    )
    write_json(offline_report_path, offline_report)

    anomaly_report = detect_anomalies(metric_history_path)
    write_json(anomaly_report_path, anomaly_report)

    gate_report = evaluate_publication_gate(
        realtime_report,
        offline_report,
        max_fatal_ratio=max_fatal_ratio,
    )
    write_json(gate_report_path, gate_report)

    build_html_report(
        realtime_path=realtime_report_path,
        offline_path=offline_report_path,
        gate_path=gate_report_path,
        output_path=html_report_path,
        anomaly_path=anomaly_report_path,
    )

    artifacts = PipelineArtifacts(
        root=root,
        events=events_path,
        orders=orders_path,
        queue=queue_path,
        snapshot=snapshot_path,
        warehouse=warehouse_dir,
        realtime_report=realtime_report_path,
        offline_report=offline_report_path,
        anomaly_report=anomaly_report_path,
        gate_report=gate_report_path,
        html_report=html_report_path,
        summary=summary_path,
    )
    write_json(
        summary_path,
        {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "status": gate_report["status"],
            "artifacts": artifacts.as_dict(),
            "realtime": {
                "sample_size": realtime_report["sample_size"],
                "fatal_event_ratio": realtime_report["fatal_event_ratio"],
                "warning_event_ratio": realtime_report["warning_event_ratio"],
            },
            "offline": offline_report["summary"],
            "anomaly": anomaly_report["summary"],
            "gate_reasons": gate_report["reasons"],
        },
    )
    return artifacts

