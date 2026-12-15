from __future__ import annotations

import json
from collections import Counter
from typing import Any

import yaml

TYPE_MAP = {
    bool: "boolean",
    int: "integer",
    float: "number",
    str: "string",
}


def infer_candidate_contract(
    samples: list[dict[str, Any]],
    event_name: str = "game_behavior_log",
) -> dict[str, Any]:
    if not samples:
        raise ValueError("At least one sample is required")
    key_counts: Counter[str] = Counter()
    value_sets: dict[str, set[Any]] = {}
    types: dict[str, set[str]] = {}
    for sample in samples:
        key_counts.update(sample.keys())
        for key, value in sample.items():
            types.setdefault(key, set()).add(TYPE_MAP.get(type(value), "string"))
            if isinstance(value, (str, int, float, bool)) and len(
                value_sets.setdefault(key, set())
            ) < 20:
                value_sets[key].add(value)

    total = len(samples)
    fields: dict[str, Any] = {}
    for key, count in sorted(key_counts.items()):
        candidates = types.get(key, {"string"})
        field_type = next(iter(candidates)) if len(candidates) == 1 else "string"
        rule: dict[str, Any] = {
            "type": field_type,
            "required": count == total,
        }
        values = value_sets.get(key, set())
        if field_type == "string" and 1 < len(values) <= 8:
            rule["allowed_candidates"] = sorted(str(value) for value in values)
        fields[key] = rule

    return {
        "version": 1,
        "event_name": event_name,
        "review_required": True,
        "samples_analyzed": total,
        "fields": fields,
    }


def build_contract_prompt(
    samples: list[dict[str, Any]],
    candidate: dict[str, Any],
    event_name: str = "game_behavior_log",
    sample_limit: int = 8,
) -> str:
    sample_lines = "\n".join(
        json.dumps(sample, ensure_ascii=False, indent=2) for sample in samples[:sample_limit]
    )
    candidate_yaml = yaml.safe_dump(candidate, allow_unicode=True, sort_keys=False)
    return f"""# 游戏行为日志契约生成任务

你是大数据测试工程师。请根据埋点说明和脱敏样本日志，生成可人工审核的 YAML 数据质量契约。

## 目标事件

`{event_name}`

## 任务约束

1. 只输出 YAML，不要输出解释。
2. 保留 `version`、`event_name`、`review_required: true`。
3. 为每个字段给出 `type`、`required`，并在证据充分时给出 `allowed`、`min`、`max`、`pattern`。
4. 不要根据少量样本臆造服务器或枚举全集。
5. 对不确定规则添加 `review_note`，交给人工确认。
6. 优先覆盖完整性、枚举有效性、时间戳合理性、业务轻逻辑四类规则。

## 样本日志

```json
{sample_lines}
```

## 规则推断候选

以下内容是规则推断脚本给出的候选，只能作为参考，不能直接视为正确：

```yaml
{candidate_yaml}```

## 人工审核重点

- 必填字段是否与服务端日志协议一致。
- 枚举值是否来自正式埋点文档，而不是样本偶然值。
- 时间窗口、单次抽卡上限、战斗时长上限是否有业务依据。
- 是否遗漏跨字段约束或事件专属字段。
"""

