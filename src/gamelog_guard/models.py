from __future__ import annotations

from dataclasses import dataclass, field as dataclass_field
from enum import Enum
from typing import Any


class Severity(str, Enum):
    FATAL = "fatal"
    WARNING = "warning"


@dataclass(slots=True)
class Finding:
    code: str
    severity: Severity
    dimension: str
    message: str
    event_id: str | None = None
    field: str | None = None
    actual: Any = None
    expected: Any = None
    context: dict[str, Any] = dataclass_field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity.value,
            "dimension": self.dimension,
            "message": self.message,
            "event_id": self.event_id,
            "field": self.field,
            "actual": self.actual,
            "expected": self.expected,
            "context": self.context,
        }


@dataclass(slots=True)
class CheckResult:
    name: str
    severity: Severity
    dimension: str
    description: str
    issues: list[dict[str, Any]]
    status: str
    duration_ms: float = 0.0

    @property
    def issue_count(self) -> int:
        return len(self.issues)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "severity": self.severity.value,
            "dimension": self.dimension,
            "description": self.description,
            "status": self.status,
            "issue_count": self.issue_count,
            "issues": self.issues,
            "duration_ms": round(self.duration_ms, 2),
        }

