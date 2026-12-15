from __future__ import annotations

import copy
import random
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

EVENT_TYPES = ("login", "battle", "gacha", "recharge")
SERVERS = ("cn-east-1", "cn-east-2", "cn-south-1", "ap-southeast-1")
PLATFORMS = ("ios", "android", "pc")
CHANNELS = ("apple", "google", "guest", "steam")
POOLS = ("standard", "limited-01", "weapon-01")
PRODUCTS = ("crystal-60", "crystal-300", "monthly-card")


@dataclass(slots=True)
class GeneratedDataset:
    events: list[dict[str, Any]]
    orders: list[dict[str, Any]]


def _iso_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _event_id(moment: datetime, index: int, rng: random.Random) -> str:
    suffix = rng.getrandbits(32)
    return f"evt-{moment:%Y%m%d}-{index:07d}-{suffix:08x}"


def _base_event(
    event_type: str,
    index: int,
    now: datetime,
    rng: random.Random,
) -> dict[str, Any]:
    occurred_at = now - timedelta(seconds=rng.randint(10, 6 * 3600))
    player_number = rng.randint(1, 2400)
    event: dict[str, Any] = {
        "event_id": _event_id(occurred_at, index, rng),
        "player_id": f"P{player_number:08d}",
        "event_type": event_type,
        "server_ts": _iso_utc(occurred_at),
        "server_id": rng.choice(SERVERS),
        "client_version": "2.4.1",
        "platform": rng.choice(PLATFORMS),
        "level": rng.randint(8, 90),
    }

    if event_type == "login":
        event.update(
            {
                "session_id": f"session-{occurred_at:%Y%m%d%H}-{index:06d}",
                "login_channel": rng.choice(CHANNELS),
                "is_new_user": rng.random() < 0.08,
            }
        )
    elif event_type == "battle":
        event.update(
            {
                "battle_id": f"battle-{index:08d}",
                "battle_duration_sec": rng.randint(35, 1800),
                "battle_result": rng.choices(("win", "lose", "abandon"), (0.72, 0.25, 0.03))[0],
                "dungeon_id": f"domain-{rng.randint(1, 24):02d}",
            }
        )
    elif event_type == "gacha":
        event.update(
            {
                "gacha_pool_id": rng.choice(POOLS),
                "gacha_count": rng.choice((1, 1, 1, 10)),
                "gacha_cost": rng.choice((160, 1600)),
                "item_rarity": rng.choices(("R", "SR", "SSR", "UR"), (0.62, 0.28, 0.09, 0.01))[0],
            }
        )
    elif event_type == "recharge":
        amount = rng.choice((6.0, 18.0, 30.0, 68.0, 128.0))
        occurred_at = occurred_at.replace(microsecond=0)
        event.update(
            {
                "order_id": f"order-{occurred_at:%Y%m%d%H%M%S}-{index:06d}",
                "pay_amount": amount,
                "currency": "CNY",
                "product_id": rng.choice(PRODUCTS),
            }
        )
    return event


def _force_event_type(event: dict[str, Any], event_type: str, rng: random.Random) -> None:
    event["event_type"] = event_type
    if event_type == "login":
        event["session_id"] = f"session-anomaly-{rng.getrandbits(32):08x}"
        event["login_channel"] = rng.choice(CHANNELS)
        event["is_new_user"] = False
    elif event_type == "battle":
        event["battle_id"] = f"battle-anomaly-{rng.getrandbits(32):08x}"
        event["battle_duration_sec"] = 300
        event["battle_result"] = "win"
        event["dungeon_id"] = "domain-01"
    elif event_type == "gacha":
        event["gacha_pool_id"] = "standard"
        event["gacha_count"] = 1
        event["gacha_cost"] = 160
        event["item_rarity"] = "R"
    elif event_type == "recharge":
        event["order_id"] = f"order-anomaly-{rng.getrandbits(32):08x}"
        event["pay_amount"] = 6.0
        event["currency"] = "CNY"
        event["product_id"] = "crystal-60"


def _inject_anomaly(
    event: dict[str, Any],
    category: str,
    now: datetime,
    rng: random.Random,
) -> dict[str, Any]:
    mutated = copy.deepcopy(event)
    if category == "missing_required":
        mutated.pop("event_id", None)
    elif category == "invalid_event_type":
        mutated["event_type"] = "pay"
    elif category == "invalid_server":
        mutated["server_id"] = "moon-server-01"
    elif category == "stale_timestamp":
        mutated["server_ts"] = _iso_utc(now - timedelta(days=3))
    elif category == "future_timestamp":
        mutated["server_ts"] = _iso_utc(now + timedelta(minutes=15))
    elif category == "duplicate_event_id":
        mutated["event_id"] = event.get("event_id", "duplicate-event")
    elif category == "bad_numeric_range":
        _force_event_type(mutated, "gacha" if rng.random() < 0.5 else "battle", rng)
        if mutated["event_type"] == "gacha":
            mutated["gacha_count"] = 0
        else:
            mutated["battle_duration_sec"] = 9999
    elif category == "bad_amount":
        _force_event_type(mutated, "recharge", rng)
        mutated["pay_amount"] = -1
    elif category == "warning_channel":
        _force_event_type(mutated, "login", rng)
        mutated["login_channel"] = "unknown-store"
    return mutated


def generate_dataset(
    count: int = 500,
    anomaly_rate: float = 0.08,
    seed: int = 42,
    now: datetime | None = None,
) -> GeneratedDataset:
    if count <= 0:
        raise ValueError("count must be positive")
    if not 0 <= anomaly_rate <= 1:
        raise ValueError("anomaly_rate must be between 0 and 1")

    rng = random.Random(seed)
    base_now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    events: list[dict[str, Any]] = []
    orders: list[dict[str, Any]] = []

    for index in range(count):
        event_type = EVENT_TYPES[index % len(EVENT_TYPES)]
        event = _base_event(event_type, index, base_now, rng)
        events.append(event)
        if event_type == "recharge":
            orders.append(
                {
                    "order_id": event["order_id"],
                    "player_id": event["player_id"],
                    "amount": event["pay_amount"],
                    "currency": event["currency"],
                    "paid_at": event["server_ts"],
                    "product_id": event["product_id"],
                }
            )

    anomaly_count = round(count * anomaly_rate)
    if anomaly_rate > 0 and anomaly_count == 0:
        anomaly_count = 1
    categories = (
        "missing_required",
        "invalid_event_type",
        "invalid_server",
        "stale_timestamp",
        "future_timestamp",
        "duplicate_event_id",
        "bad_numeric_range",
        "bad_amount",
        "warning_channel",
    )
    anomaly_indices = sorted(rng.sample(range(count), k=min(anomaly_count, count)))
    for offset, index in enumerate(anomaly_indices):
        category = categories[offset % len(categories)]
        if category == "duplicate_event_id":
            source_index = index - 1 if index > 0 else min(1, count - 1)
            source_event = events[source_index]
            events[index] = copy.deepcopy(source_event)
        else:
            events[index] = _inject_anomaly(events[index], category, base_now, rng)

    return GeneratedDataset(events=events, orders=orders)


def generate_metric_history(
    days: int = 30,
    seed: int = 42,
    end_date: date | None = None,
) -> list[dict[str, Any]]:
    if days < 8:
        raise ValueError("At least 8 days are required for anomaly detection")
    rng = random.Random(seed)
    final_date = end_date or datetime.now(timezone.utc).date()
    records: list[dict[str, Any]] = []
    for offset in range(days - 1, -1, -1):
        current = final_date - timedelta(days=offset)
        weekday_factor = 1.18 if current.weekday() >= 5 else 1.0
        login_count = int(4200 * weekday_factor + rng.randint(-220, 220))
        gacha_count = int(760 * weekday_factor + rng.randint(-60, 60))
        recharge_amount = round(9600 * weekday_factor + rng.uniform(-400, 400), 2)
        records.append(
            {
                "metric_date": current.isoformat(),
                "login_count": login_count,
                "gacha_count": gacha_count,
                "recharge_amount": recharge_amount,
            }
        )
    spike_index = days - 3
    records[spike_index]["login_count"] = int(records[spike_index]["login_count"] * 1.65)
    records[spike_index]["gacha_count"] = int(records[spike_index]["gacha_count"] * 1.8)
    return records

