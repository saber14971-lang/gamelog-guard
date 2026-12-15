from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

from gamelog_guard.models import Finding, Severity


def _as_utc(value: Any) -> datetime | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    if not isinstance(value, str):
        return None
    normalized = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _is_integer(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


class Contract:
    def __init__(self, data: dict[str, Any], path: Path | None = None) -> None:
        self.data = data
        self.path = path
        self.fields: dict[str, dict[str, Any]] = data.get("fields", {})
        self.event_types: dict[str, dict[str, Any]] = data.get("event_types", {})
        self.servers: list[str] = data.get("servers", [])
        gate = data.get("quality_gate", {})
        self.max_fatal_event_ratio = float(gate.get("max_fatal_event_ratio", 0.05))
        self.max_warning_event_ratio = float(gate.get("max_warning_event_ratio", 0.20))
        self.default_sample_size = int(data.get("sample", {}).get("default_size", 200))

    @classmethod
    def load(cls, path: Path) -> "Contract":
        with path.open("r", encoding="utf-8") as handle:
            data = yaml.safe_load(handle) or {}
        if not isinstance(data, dict):
            raise ValueError(f"Contract must be a mapping: {path}")
        return cls(data, path)

    def validate_events(
        self,
        events: list[dict[str, Any]],
        now: datetime | None = None,
    ) -> dict[str, Any]:
        now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        findings: list[Finding] = []
        fatal_events: set[int] = set()
        warning_events: set[int] = set()
        seen_event_ids: set[str] = set()
        seen_business_keys: set[str] = set()

        global_required = [
            name for name, rules in self.fields.items() if rules.get("required", False)
        ]

        for index, event in enumerate(events):
            row_label = f"row-{index + 1}"
            if not isinstance(event, dict):
                self._add(
                    findings,
                    fatal_events,
                    warning_events,
                    index,
                    code="event_object",
                    severity=Severity.FATAL,
                    dimension="完整性",
                    message="消息体必须是 JSON 对象",
                    event_id=row_label,
                )
                continue

            event_id_value = event.get("event_id")
            event_id = str(event_id_value) if event_id_value else row_label
            event_type = event.get("event_type")
            type_rules = self.event_types.get(event_type, {}) if isinstance(event_type, str) else {}

            required_fields = list(dict.fromkeys(global_required + type_rules.get("required", [])))
            for field_name in required_fields:
                if field_name not in event or event[field_name] in (None, ""):
                    self._add(
                        findings,
                        fatal_events,
                        warning_events,
                        index,
                        code="required_field",
                        severity=Severity.FATAL,
                        dimension="完整性",
                        message=f"必填字段 {field_name} 缺失",
                        event_id=event_id,
                        field=field_name,
                        expected="non-empty value",
                    )

            if event_type not in (None, "") and event_type not in self.event_types:
                self._add(
                    findings,
                    fatal_events,
                    warning_events,
                    index,
                    code="event_type_enum",
                    severity=Severity.FATAL,
                    dimension="枚举有效性",
                    message="event_type 不在契约定义中",
                    event_id=event_id,
                    field="event_type",
                    actual=event_type,
                    expected=list(self.event_types),
                )

            for field_name, rules in self.fields.items():
                if field_name not in event or event[field_name] in (None, ""):
                    continue
                self._validate_field(
                    field_name=field_name,
                    value=event[field_name],
                    rules=rules,
                    now=now,
                    index=index,
                    event_id=event_id,
                    findings=findings,
                    fatal_events=fatal_events,
                    warning_events=warning_events,
                )

            for rule in type_rules.get("rules", []):
                field_name = rule.get("field")
                if not field_name or field_name not in event:
                    continue
                self._validate_field(
                    field_name=field_name,
                    value=event[field_name],
                    rules=rule,
                    now=now,
                    index=index,
                    event_id=event_id,
                    findings=findings,
                    fatal_events=fatal_events,
                    warning_events=warning_events,
                )

            if event_id_value not in (None, ""):
                normalized_id = str(event_id_value)
                if normalized_id in seen_event_ids:
                    self._add(
                        findings,
                        fatal_events,
                        warning_events,
                        index,
                        code="event_id_unique",
                        severity=Severity.FATAL,
                        dimension="唯一性",
                        message="抽样窗口内 event_id 重复",
                        event_id=event_id,
                        field="event_id",
                        actual=normalized_id,
                        expected="unique",
                    )
                seen_event_ids.add(normalized_id)

            business_parts = [
                event.get("player_id"),
                event.get("server_ts"),
                event.get("event_type"),
            ]
            if all(part not in (None, "") for part in business_parts):
                business_key = "|".join(str(part) for part in business_parts)
                if business_key in seen_business_keys:
                    self._add(
                        findings,
                        fatal_events,
                        warning_events,
                        index,
                        code="business_key_unique",
                        severity=Severity.WARNING,
                        dimension="唯一性",
                        message="player_id + server_ts + event_type 在抽样窗口内重复",
                        event_id=event_id,
                        expected="unique",
                    )
                seen_business_keys.add(business_key)

        total = len(events)
        fatal_ratio = len(fatal_events) / total if total else 0.0
        warning_ratio = len(warning_events) / total if total else 0.0
        gate_allowed = (
            bool(total)
            and fatal_ratio <= self.max_fatal_event_ratio
            and warning_ratio <= self.max_warning_event_ratio
        )

        fatal_count = sum(1 for item in findings if item.severity == Severity.FATAL)
        warning_count = len(findings) - fatal_count
        status = "pass"
        if fatal_count:
            status = "fatal"
        elif warning_count:
            status = "warning"

        return {
            "stage": "realtime_contract",
            "contract": str(self.path) if self.path else None,
            "topic": self.data.get("topic", "game_behavior_log"),
            "generated_at": now.isoformat(),
            "sample_size": total,
            "valid_events": total - len(fatal_events),
            "events_with_fatal": len(fatal_events),
            "events_with_warning": len(warning_events),
            "fatal_finding_count": fatal_count,
            "warning_finding_count": warning_count,
            "fatal_event_ratio": round(fatal_ratio, 6),
            "warning_event_ratio": round(warning_ratio, 6),
            "status": status,
            "gate_allowed": gate_allowed,
            "thresholds": {
                "max_fatal_event_ratio": self.max_fatal_event_ratio,
                "max_warning_event_ratio": self.max_warning_event_ratio,
            },
            "findings": [item.to_dict() for item in findings],
        }

    def _validate_field(
        self,
        *,
        field_name: str,
        value: Any,
        rules: dict[str, Any],
        now: datetime,
        index: int,
        event_id: str,
        findings: list[Finding],
        fatal_events: set[int],
        warning_events: set[int],
    ) -> None:
        severity = Severity(str(rules.get("severity", "fatal")))
        expected_type = rules.get("type")
        type_ok = True
        if expected_type == "string":
            type_ok = isinstance(value, str)
        elif expected_type == "integer":
            type_ok = _is_integer(value)
        elif expected_type == "number":
            type_ok = _is_number(value)
        elif expected_type == "boolean":
            type_ok = isinstance(value, bool)
        elif expected_type == "timestamp":
            type_ok = _as_utc(value) is not None

        if not type_ok:
            self._add(
                findings,
                fatal_events,
                warning_events,
                index,
                code="field_type",
                severity=severity,
                dimension="格式规范",
                message=f"字段 {field_name} 类型不符合契约",
                event_id=event_id,
                field=field_name,
                actual=type(value).__name__,
                expected=expected_type,
            )
            return

        if "allowed" in rules and value not in rules["allowed"]:
            self._add(
                findings,
                fatal_events,
                warning_events,
                index,
                code="allowed_values",
                severity=severity,
                dimension="枚举有效性",
                message=f"字段 {field_name} 的值不在允许范围内",
                event_id=event_id,
                field=field_name,
                actual=value,
                expected=rules["allowed"],
            )

        if "pattern" in rules and isinstance(value, str):
            if re.fullmatch(str(rules["pattern"]), value) is None:
                self._add(
                    findings,
                    fatal_events,
                    warning_events,
                    index,
                    code="field_pattern",
                    severity=severity,
                    dimension="格式规范",
                    message=f"字段 {field_name} 不匹配正则约束",
                    event_id=event_id,
                    field=field_name,
                    actual=value,
                    expected=rules["pattern"],
                )

        if _is_number(value):
            if "min" in rules and value < rules["min"]:
                self._add(
                    findings,
                    fatal_events,
                    warning_events,
                    index,
                    code="numeric_range",
                    severity=severity,
                    dimension="业务轻逻辑",
                    message=f"字段 {field_name} 小于最小值",
                    event_id=event_id,
                    field=field_name,
                    actual=value,
                    expected=f">= {rules['min']}",
                )
            if "max" in rules and value > rules["max"]:
                self._add(
                    findings,
                    fatal_events,
                    warning_events,
                    index,
                    code="numeric_range",
                    severity=severity,
                    dimension="业务轻逻辑",
                    message=f"字段 {field_name} 超过最大值",
                    event_id=event_id,
                    field=field_name,
                    actual=value,
                    expected=f"<= {rules['max']}",
                )

        if expected_type == "timestamp":
            timestamp = _as_utc(value)
            if timestamp is not None:
                max_future = int(rules.get("max_future_seconds", 30))
                max_past = float(rules.get("max_past_hours", 24))
                if timestamp > now + timedelta(seconds=max_future):
                    self._add(
                        findings,
                        fatal_events,
                        warning_events,
                        index,
                        code="timestamp_future",
                        severity=severity,
                        dimension="时间戳合理性",
                        message=f"字段 {field_name} 晚于当前时间",
                        event_id=event_id,
                        field=field_name,
                        actual=value,
                        expected=f"<= now + {max_future}s",
                    )
                if timestamp < now - timedelta(hours=max_past):
                    self._add(
                        findings,
                        fatal_events,
                        warning_events,
                        index,
                        code="timestamp_stale",
                        severity=severity,
                        dimension="时间戳合理性",
                        message=f"字段 {field_name} 早于允许回看窗口",
                        event_id=event_id,
                        field=field_name,
                        actual=value,
                        expected=f">= now - {max_past}h",
                    )

        if field_name == "server_id" and self.servers and value not in self.servers:
            self._add(
                findings,
                fatal_events,
                warning_events,
                index,
                code="server_allowed",
                severity=Severity.FATAL,
                dimension="服务器合法性",
                message="server_id 不在合法服务器列表",
                event_id=event_id,
                field=field_name,
                actual=value,
                expected=self.servers,
            )

    @staticmethod
    def _add(
        findings: list[Finding],
        fatal_events: set[int],
        warning_events: set[int],
        index: int,
        *,
        code: str,
        severity: Severity,
        dimension: str,
        message: str,
        event_id: str | None = None,
        field: str | None = None,
        actual: Any = None,
        expected: Any = None,
    ) -> None:
        findings.append(
            Finding(
                code=code,
                severity=severity,
                dimension=dimension,
                message=message,
                event_id=event_id,
                field=field,
                actual=actual,
                expected=expected,
            )
        )
        if severity == Severity.FATAL:
            fatal_events.add(index)
        else:
            warning_events.add(index)

