from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd
import yaml

from gamelog_guard.contracts import Contract
from gamelog_guard.models import CheckResult, Severity


def _sql_path(path: Path) -> str:
    return path.resolve().as_posix().replace("'", "''")


def _sql_list(values: list[str]) -> str:
    return ", ".join("'" + str(value).replace("'", "''") + "'" for value in values)


def _render_sql(
    sql: str,
    checks_config: dict[str, Any],
    contract: Contract,
) -> str:
    replacements = {
        "{{raw_events}}": _sql_path(Path(checks_config["raw_events"])),
        "{{hourly_metrics}}": _sql_path(Path(checks_config["hourly_metrics"])),
        "{{daily_metrics}}": _sql_path(Path(checks_config["daily_metrics"])),
        "{{recharge_orders}}": _sql_path(Path(checks_config["recharge_orders"])),
        "{{source_events}}": _sql_path(Path(checks_config["source_events"])),
        "{{allowed_event_types_sql}}": _sql_list(list(contract.event_types)),
        "{{allowed_servers_sql}}": _sql_list(contract.servers),
    }
    rendered = sql
    for token, value in replacements.items():
        rendered = rendered.replace(token, value)
    return rendered


def _records_from_frame(frame: pd.DataFrame) -> list[dict[str, Any]]:
    if frame.empty:
        return []
    normalized = frame.where(pd.notna(frame), None)
    records: list[dict[str, Any]] = []
    for row in normalized.to_dict(orient="records"):
        cleaned: dict[str, Any] = {}
        for key, value in row.items():
            if hasattr(value, "isoformat"):
                value = value.isoformat()
            elif hasattr(value, "item"):
                value = value.item()
            cleaned[key] = value
        records.append(cleaned)
    return records


def run_offline_checks(
    contract_path: Path,
    checks_path: Path,
    warehouse_dir: Path,
    source_events_path: Path,
) -> dict[str, Any]:
    contract = Contract.load(contract_path)
    with checks_path.open("r", encoding="utf-8") as handle:
        config = yaml.safe_load(handle) or {}
    if not isinstance(config, dict):
        raise ValueError(f"Offline check config must be a mapping: {checks_path}")

    paths = {
        "raw_events": warehouse_dir / "fact_game_events.parquet",
        "hourly_metrics": warehouse_dir / "hourly_metrics.parquet",
        "daily_metrics": warehouse_dir / "daily_metrics.parquet",
        "recharge_orders": warehouse_dir / "recharge_orders.parquet",
        "source_events": source_events_path,
    }
    missing = [name for name, path in paths.items() if not path.exists()]
    if missing:
        raise FileNotFoundError(f"Missing offline inputs: {', '.join(missing)}")

    results: list[CheckResult] = []
    connection = duckdb.connect()
    try:
        for item in config.get("checks", []):
            started = time.perf_counter()
            name = str(item["name"])
            severity = Severity(str(item.get("severity", "fatal")))
            dimension = str(item.get("dimension", "通用"))
            description = str(item.get("description", name))
            try:
                sql = _render_sql(str(item["sql"]), paths, contract)
                frame = connection.execute(sql).fetchdf()
                issues = _records_from_frame(frame)
                status = "pass" if not issues else severity.value
            except Exception as exc:  # SQL failures are fatal quality infrastructure findings.
                issues = [{"error": str(exc), "check": name}]
                status = "fatal"
                severity = Severity.FATAL
            results.append(
                CheckResult(
                    name=name,
                    severity=severity,
                    dimension=dimension,
                    description=description,
                    issues=issues,
                    status=status,
                    duration_ms=(time.perf_counter() - started) * 1000,
                )
            )
    finally:
        connection.close()

    fatal_checks = sum(1 for result in results if result.status == "fatal")
    warning_checks = sum(1 for result in results if result.status == "warning")
    issue_count = sum(result.issue_count for result in results)
    overall_status = "pass"
    if fatal_checks:
        overall_status = "fatal"
    elif warning_checks:
        overall_status = "warning"

    findings = []
    for result in results:
        if result.status == "pass":
            continue
        for issue in result.issues:
            findings.append(
                {
                    "code": result.name,
                    "severity": result.severity.value,
                    "dimension": result.dimension,
                    "message": result.description,
                    "details": issue,
                }
            )

    return {
        "stage": "offline_sql",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "status": overall_status,
        "gate_allowed": overall_status != "fatal",
        "summary": {
            "check_count": len(results),
            "passed_checks": sum(1 for result in results if result.status == "pass"),
            "fatal_checks": fatal_checks,
            "warning_checks": warning_checks,
            "issue_count": issue_count,
        },
        "inputs": {name: str(path) for name, path in paths.items()},
        "checks": [result.to_dict() for result in results],
        "findings": findings,
    }
