from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def evaluate_publication_gate(
    realtime: dict[str, Any],
    offline: dict[str, Any],
    max_fatal_ratio: float | None = None,
) -> dict[str, Any]:
    thresholds = realtime.get("thresholds", {})
    fatal_limit = (
        float(max_fatal_ratio)
        if max_fatal_ratio is not None
        else float(thresholds.get("max_fatal_event_ratio", 0.05))
    )
    warning_limit = float(thresholds.get("max_warning_event_ratio", 0.20))
    fatal_ratio = float(realtime.get("fatal_event_ratio", 0.0))
    warning_ratio = float(realtime.get("warning_event_ratio", 0.0))

    reasons: list[str] = []
    if fatal_ratio > fatal_limit:
        reasons.append(
            f"实时契约致命失败率 {fatal_ratio:.2%} 超过阈值 {fatal_limit:.2%}"
        )
    if warning_ratio > warning_limit:
        reasons.append(
            f"实时契约警告率 {warning_ratio:.2%} 超过阈值 {warning_limit:.2%}"
        )
    if offline.get("status") == "fatal":
        reasons.append("离线全量校验存在致命问题")
    if not realtime.get("sample_size", 0):
        reasons.append("实时抽样窗口为空")

    allowed = not reasons
    return {
        "stage": "publication_gate",
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "status": "pass" if allowed else "blocked",
        "auto_publish_allowed": allowed,
        "release_tag": "candidate" if allowed else "blocked",
        "realtime": {
            "fatal_event_ratio": fatal_ratio,
            "warning_event_ratio": warning_ratio,
            "max_fatal_event_ratio": fatal_limit,
            "max_warning_event_ratio": warning_limit,
            "status": realtime.get("status", "unknown"),
        },
        "offline": {
            "status": offline.get("status", "unknown"),
            "issue_count": offline.get("summary", {}).get("issue_count", 0),
        },
        "reasons": reasons,
    }

