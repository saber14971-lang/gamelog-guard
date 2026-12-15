from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd


def detect_anomalies(
    metrics_path: Path,
    metrics: list[str] | None = None,
    window: int = 7,
    sigma: float = 3.0,
    moving_average_ratio: float = 0.30,
) -> dict[str, Any]:
    if window < 3:
        raise ValueError("window must be at least 3")
    frame = pd.read_parquet(metrics_path)
    if frame.empty:
        return {
            "stage": "statistical_anomaly",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "status": "pass",
            "summary": {"metric_count": 0, "anomaly_count": 0},
            "anomalies": [],
        }

    date_column = "metric_date" if "metric_date" in frame.columns else frame.columns[0]
    frame = frame.sort_values(date_column).reset_index(drop=True)
    selected = metrics or ["login_count", "gacha_count"]
    anomalies: list[dict[str, Any]] = []

    for metric in selected:
        if metric not in frame.columns:
            continue
        values = pd.to_numeric(frame[metric], errors="coerce")
        prior_mean = values.shift(1).rolling(window=window, min_periods=window).mean()
        prior_std = values.shift(1).rolling(window=window, min_periods=window).std()
        safe_std = prior_std.where(prior_std > 0, 1.0)
        z_score = (values - prior_mean) / safe_std
        deviation_ratio = (values - prior_mean).abs() / prior_mean.abs().where(prior_mean != 0)

        for index, value in values.items():
            if pd.isna(value) or pd.isna(prior_mean.loc[index]):
                continue
            current_z = float(z_score.loc[index])
            current_ratio = float(deviation_ratio.loc[index]) if not pd.isna(
                deviation_ratio.loc[index]
            ) else 0.0
            if abs(current_z) < sigma and current_ratio < moving_average_ratio:
                continue
            anomalies.append(
                {
                    "metric": metric,
                    "metric_date": str(frame.loc[index, date_column]),
                    "actual": float(value),
                    "baseline": round(float(prior_mean.loc[index]), 4),
                    "z_score": round(current_z, 4),
                    "deviation_ratio": round(current_ratio, 4),
                    "severity": "warning",
                    "rule": "3-sigma" if abs(current_z) >= sigma else "moving-average",
                }
            )

    fatal_count = sum(1 for item in anomalies if item["severity"] == "fatal")
    warning_count = len(anomalies) - fatal_count
    status = "warning" if warning_count else "pass"
    return {
        "stage": "statistical_anomaly",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "status": status,
        "summary": {
            "metric_count": len([metric for metric in selected if metric in frame.columns]),
            "anomaly_count": len(anomalies),
            "fatal_count": fatal_count,
            "warning_count": warning_count,
            "window": window,
            "sigma": sigma,
            "moving_average_ratio": moving_average_ratio,
        },
        "anomalies": anomalies,
    }

