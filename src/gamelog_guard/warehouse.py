from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

from gamelog_guard.storage import read_jsonl, write_parquet

EVENT_COLUMNS = [
    "event_id",
    "player_id",
    "event_type",
    "server_ts",
    "server_id",
    "client_version",
    "platform",
    "level",
]


def _prepare_events(records: list[dict[str, Any]]) -> pd.DataFrame:
    frame = pd.DataFrame(records)
    if frame.empty:
        frame = pd.DataFrame(columns=EVENT_COLUMNS)
    parsed = pd.to_datetime(frame.get("server_ts"), errors="coerce", utc=True)
    frame["server_ts"] = parsed
    frame["server_ts_parsed"] = parsed
    frame["event_date"] = parsed.dt.date
    frame["hour_bucket"] = parsed.dt.floor("h")
    return frame


def _prepare_orders(records: list[dict[str, Any]]) -> pd.DataFrame:
    frame = pd.DataFrame(records)
    if frame.empty:
        frame = pd.DataFrame(
            columns=["order_id", "player_id", "amount", "currency", "paid_at", "product_id"]
        )
    parsed = pd.to_datetime(frame.get("paid_at"), errors="coerce", utc=True)
    frame["paid_at_parsed"] = parsed
    frame["order_date"] = parsed.dt.date
    return frame


def materialize_warehouse(
    events_path: Path,
    orders_path: Path,
    warehouse_dir: Path,
) -> dict[str, Path]:
    warehouse_dir.mkdir(parents=True, exist_ok=True)
    events = _prepare_events(read_jsonl(events_path))
    orders = _prepare_orders(read_jsonl(orders_path))

    raw_events_path = warehouse_dir / "fact_game_events.parquet"
    hourly_metrics_path = warehouse_dir / "hourly_metrics.parquet"
    daily_metrics_path = warehouse_dir / "daily_metrics.parquet"
    recharge_orders_path = warehouse_dir / "recharge_orders.parquet"

    events.to_parquet(raw_events_path, index=False)

    metric_source = events[events["hour_bucket"].notna()].copy()
    metric_source["_login"] = (metric_source["event_type"] == "login").astype(int)
    metric_source["_battle"] = (metric_source["event_type"] == "battle").astype(int)
    metric_source["_gacha"] = (metric_source["event_type"] == "gacha").astype(int)
    metric_source["_recharge"] = (metric_source["event_type"] == "recharge").astype(int)
    numeric_pay_amount = pd.to_numeric(
        metric_source.get("pay_amount"), errors="coerce"
    ).fillna(0)
    metric_source["_pay_amount"] = numeric_pay_amount.where(
        metric_source["event_type"] == "recharge",
        0,
    )

    def aggregate(group_column: str) -> pd.DataFrame:
        if metric_source.empty:
            return pd.DataFrame(
                columns=[
                    group_column,
                    "login_count",
                    "battle_count",
                    "gacha_count",
                    "recharge_count",
                    "recharge_amount",
                ]
            )
        return (
            metric_source.groupby(group_column, dropna=False)
            .agg(
                login_count=("_login", "sum"),
                battle_count=("_battle", "sum"),
                gacha_count=("_gacha", "sum"),
                recharge_count=("_recharge", "sum"),
                recharge_amount=("_pay_amount", "sum"),
            )
            .reset_index()
        )

    hourly = aggregate("hour_bucket")
    hourly.to_parquet(hourly_metrics_path, index=False)

    daily = aggregate("event_date")
    daily.to_parquet(daily_metrics_path, index=False)
    orders.to_parquet(recharge_orders_path, index=False)

    return {
        "raw_events": raw_events_path,
        "hourly_metrics": hourly_metrics_path,
        "daily_metrics": daily_metrics_path,
        "recharge_orders": recharge_orders_path,
    }


def write_metric_history(path: Path, records: list[dict[str, Any]]) -> None:
    write_parquet(path, records)

