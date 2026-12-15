from __future__ import annotations

import html
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from gamelog_guard.storage import read_json


def _status_label(value: str) -> tuple[str, str]:
    normalized = (value or "unknown").lower()
    if normalized in {"pass", "allowed", "ok"}:
        return "通过", "pass"
    if normalized in {"warning", "warn"}:
        return "警告", "warning"
    if normalized in {"fatal", "blocked", "fail", "failed"}:
        return "致命", "fatal"
    return normalized.upper(), "unknown"


def _pct(value: Any) -> str:
    try:
        return f"{float(value):.2%}"
    except (TypeError, ValueError):
        return "-"


def _e(value: Any) -> str:
    return html.escape(str(value if value is not None else "-"))


def _render_summary_card(label: str, value: Any, note: str = "") -> str:
    return (
        '<article class="metric">'
        f'<span class="metric-label">{_e(label)}</span>'
        f'<strong class="metric-value">{_e(value)}</strong>'
        f'<span class="metric-note">{_e(note)}</span>'
        "</article>"
    )


def _render_badge(status: str) -> str:
    label, css_class = _status_label(status)
    return f'<span class="badge {css_class}">{_e(label)}</span>'


def render_html_report(
    realtime: dict[str, Any],
    offline: dict[str, Any],
    gate: dict[str, Any],
    anomaly: dict[str, Any] | None = None,
) -> str:
    generated_at = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
    realtime_status = realtime.get("status", "unknown")
    offline_status = offline.get("status", "unknown")
    gate_status = gate.get("status", "unknown")
    offline_summary = offline.get("summary", {})
    anomaly_summary = (anomaly or {}).get("summary", {})

    metric_cards = "".join(
        [
            _render_summary_card("门禁结果", _status_label(gate_status)[0], gate.get("release_tag", "")),
            _render_summary_card(
                "实时抽样",
                realtime.get("sample_size", 0),
                f"致命率 {_pct(realtime.get('fatal_event_ratio'))}",
            ),
            _render_summary_card(
                "离线检查",
                f"{offline_summary.get('passed_checks', 0)}/{offline_summary.get('check_count', 0)}",
                f"{offline_summary.get('issue_count', 0)} 条差异",
            ),
            _render_summary_card(
                "统计异常",
                anomaly_summary.get("anomaly_count", 0) if anomaly else "-",
                "3σ 与移动平均",
            ),
        ]
    )

    realtime_findings = realtime.get("findings", [])[:34]
    realtime_rows = "".join(
        "<tr>"
        f"<td>{_render_badge(item.get('severity', 'warning'))}</td>"
        f"<td>{_e(item.get('dimension'))}</td>"
        f"<td>{_e(item.get('code'))}</td>"
        f"<td>{_e(item.get('event_id'))}</td>"
        f"<td>{_e(item.get('field'))}</td>"
        f"<td>{_e(item.get('message'))}</td>"
        f"<td>{_e(item.get('actual'))}</td>"
        f"<td>{_e(item.get('expected'))}</td>"
        "</tr>"
        for item in realtime_findings
    ) or '<tr><td colspan="8" class="empty">没有实时契约差异</td></tr>'

    offline_rows = ""
    for check in offline.get("checks", []):
        sample_issue = check.get("issues", [{}])[0] if check.get("issues") else {}
        offline_rows += (
            "<tr>"
            f"<td>{_render_badge(check.get('status', 'pass'))}</td>"
            f"<td>{_e(check.get('name'))}</td>"
            f"<td>{_e(check.get('dimension'))}</td>"
            f"<td>{_e(check.get('description'))}</td>"
            f"<td class=\"number\">{_e(check.get('issue_count', 0))}</td>"
            f"<td><code>{_e(json.dumps(sample_issue, ensure_ascii=False)[:260])}</code></td>"
            f"<td class=\"number\">{_e(check.get('duration_ms', 0))} ms</td>"
            "</tr>"
        )
    if not offline_rows:
        offline_rows = '<tr><td colspan="7" class="empty">没有离线校验结果</td></tr>'

    anomaly_rows = "".join(
        "<tr>"
        f"<td>{_render_badge(item.get('severity', 'warning'))}</td>"
        f"<td>{_e(item.get('metric'))}</td>"
        f"<td>{_e(item.get('metric_date'))}</td>"
        f"<td class=\"number\">{_e(item.get('actual'))}</td>"
        f"<td class=\"number\">{_e(item.get('baseline'))}</td>"
        f"<td class=\"number\">{_e(item.get('z_score'))}</td>"
        f"<td>{_e(item.get('rule'))}</td>"
        "</tr>"
        for item in (anomaly or {}).get("anomalies", [])
    )
    anomaly_section = ""
    if anomaly is not None:
        anomaly_section = f"""
        <section>
          <div class="section-heading">
            <div>
              <p class="eyebrow">Statistical monitoring</p>
              <h2>核心指标异常</h2>
            </div>
            {_render_badge(anomaly.get("status", "pass"))}
          </div>
          <div class="table-wrap">
            <table>
              <thead><tr><th>等级</th><th>指标</th><th>日期</th><th>实际值</th><th>基线</th><th>Z 分数</th><th>规则</th></tr></thead>
              <tbody>{anomaly_rows or '<tr><td colspan="7" class="empty">没有指标异常</td></tr>'}</tbody>
            </table>
          </div>
        </section>
        """

    reasons = "".join(f"<li>{_e(reason)}</li>" for reason in gate.get("reasons", []))
    gate_reason_block = (
        f'<ul class="reason-list">{reasons}</ul>'
        if reasons
        else '<p class="success-copy">实时与离线校验均满足发布门禁条件。</p>'
    )

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>GameLog Guard 数据质量报告</title>
  <style>
    :root {{
      --ink: #152033;
      --muted: #657186;
      --line: #d9e0e8;
      --surface: #ffffff;
      --canvas: #f4f6f8;
      --navy: #16324f;
      --blue: #1769aa;
      --green: #217a55;
      --amber: #9a6700;
      --red: #b42318;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      color: var(--ink);
      background: var(--canvas);
      font-family: "Segoe UI", "Microsoft YaHei", "PingFang SC", sans-serif;
      font-size: 14px;
      line-height: 1.55;
    }}
    header {{
      color: white;
      background: var(--navy);
      padding: 30px 0 28px;
    }}
    .shell {{ width: min(1240px, calc(100% - 40px)); margin: 0 auto; }}
    .header-row {{ display: flex; gap: 24px; align-items: flex-end; justify-content: space-between; }}
    .eyebrow {{ margin: 0 0 5px; color: inherit; opacity: .64; font-size: 11px; letter-spacing: .08em; text-transform: uppercase; }}
    h1 {{ margin: 0; font-size: 27px; line-height: 1.2; letter-spacing: 0; }}
    .subtitle {{ margin: 8px 0 0; color: #d9e7f2; }}
    .meta {{ color: #d9e7f2; text-align: right; font-size: 13px; }}
    main {{ padding: 24px 0 48px; }}
    .metrics {{
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 12px;
      margin-top: -44px;
      margin-bottom: 24px;
    }}
    .metric {{
      min-height: 118px;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      padding: 17px 18px;
      border: 1px solid var(--line);
      border-radius: 8px;
      background: var(--surface);
      box-shadow: 0 8px 20px rgba(22, 50, 79, .06);
    }}
    .metric-label {{ color: var(--muted); font-size: 12px; }}
    .metric-value {{ font-size: 28px; line-height: 1.1; letter-spacing: 0; }}
    .metric-note {{ color: var(--muted); font-size: 12px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
    section {{
      margin: 18px 0;
      padding: 22px;
      border: 1px solid var(--line);
      border-radius: 8px;
      background: var(--surface);
    }}
    .section-heading {{ display: flex; justify-content: space-between; gap: 20px; align-items: flex-start; margin-bottom: 16px; }}
    .section-heading .eyebrow {{ color: var(--muted); }}
    h2 {{ margin: 0; font-size: 18px; letter-spacing: 0; }}
    .gate-grid {{ display: grid; grid-template-columns: 1.2fr 1fr; gap: 28px; }}
    .facts {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px 20px; margin: 0; }}
    .facts div {{ border-top: 1px solid var(--line); padding-top: 9px; }}
    .facts dt {{ color: var(--muted); font-size: 12px; }}
    .facts dd {{ margin: 2px 0 0; font-weight: 650; }}
    .reason-list {{ margin: 0; padding-left: 20px; color: var(--red); }}
    .success-copy {{ margin: 0; color: var(--green); font-weight: 650; }}
    .table-wrap {{ width: 100%; overflow-x: auto; border: 1px solid var(--line); border-radius: 7px; }}
    table {{ width: 100%; border-collapse: collapse; min-width: 820px; }}
    th, td {{ padding: 10px 11px; border-bottom: 1px solid var(--line); text-align: left; vertical-align: top; }}
    th {{ color: #344054; background: #eef3f7; font-size: 12px; font-weight: 700; white-space: nowrap; }}
    tr:last-child td {{ border-bottom: 0; }}
    tbody tr:nth-child(even) {{ background: #fafbfc; }}
    .number {{ text-align: right; font-variant-numeric: tabular-nums; }}
    .empty {{ color: var(--muted); text-align: center; padding: 22px; }}
    code {{ font-family: "Cascadia Code", Consolas, monospace; font-size: 11px; color: #344054; overflow-wrap: anywhere; }}
    .badge {{
      display: inline-block;
      min-width: 48px;
      padding: 2px 8px;
      border-radius: 999px;
      text-align: center;
      font-size: 11px;
      font-weight: 700;
      white-space: nowrap;
    }}
    .badge.pass {{ color: #176b4b; background: #e7f6ef; }}
    .badge.warning {{ color: #7a5200; background: #fff4d6; }}
    .badge.fatal {{ color: #a1281f; background: #fee8e7; }}
    .badge.unknown {{ color: #475467; background: #eef1f4; }}
    .footer {{ margin-top: 24px; color: var(--muted); font-size: 12px; }}
    @media (max-width: 900px) {{
      .metrics {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
      .gate-grid {{ grid-template-columns: 1fr; }}
      .header-row {{ align-items: flex-start; flex-direction: column; }}
      .meta {{ text-align: left; }}
    }}
    @media (max-width: 540px) {{
      .shell {{ width: min(100% - 24px, 1240px); }}
      .metrics {{ grid-template-columns: 1fr; margin-top: -34px; }}
      section {{ padding: 16px; }}
      h1 {{ font-size: 23px; }}
    }}
  </style>
</head>
<body>
  <header>
    <div class="shell header-row">
      <div>
        <p class="eyebrow">GameLog Guard data quality platform</p>
        <h1>GameLog Guard 数据质量报告</h1>
        <p class="subtitle">实时契约抽样、离线全量校验与发布门禁</p>
      </div>
      <div class="meta">
        <div>生成时间：{_e(generated_at)}</div>
        <div>Topic: {_e(realtime.get("topic", "game_behavior_log"))}</div>
      </div>
    </div>
  </header>
  <main class="shell">
    <div class="metrics">{metric_cards}</div>

    <section>
      <div class="section-heading">
        <div>
          <p class="eyebrow">Release decision</p>
          <h2>发布门禁</h2>
        </div>
        {_render_badge(gate_status)}
      </div>
      <div class="gate-grid">
        <dl class="facts">
          <div><dt>自动发布标记</dt><dd>{_e('允许' if gate.get('auto_publish_allowed') else '阻断')}</dd></div>
          <div><dt>发布标签</dt><dd>{_e(gate.get('release_tag'))}</dd></div>
          <div><dt>实时状态</dt><dd>{_render_badge(realtime_status)}</dd></div>
          <div><dt>离线状态</dt><dd>{_render_badge(offline_status)}</dd></div>
          <div><dt>实时致命率</dt><dd>{_pct(realtime.get('fatal_event_ratio'))}</dd></div>
          <div><dt>实时警告率</dt><dd>{_pct(realtime.get('warning_event_ratio'))}</dd></div>
        </dl>
        <div>{gate_reason_block}</div>
      </div>
    </section>

    <section>
      <div class="section-heading">
        <div>
          <p class="eyebrow">Realtime contract</p>
          <h2>实时抽样契约校验</h2>
        </div>
        {_render_badge(realtime_status)}
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>等级</th><th>质量维度</th><th>规则</th><th>event_id</th><th>字段</th><th>说明</th><th>实际值</th><th>预期</th></tr></thead>
          <tbody>{realtime_rows}</tbody>
        </table>
      </div>
    </section>

    <section>
      <div class="section-heading">
        <div>
          <p class="eyebrow">Offline warehouse</p>
          <h2>离线全量 SQL 校验</h2>
        </div>
        {_render_badge(offline_status)}
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>状态</th><th>检查项</th><th>质量维度</th><th>断言</th><th>差异数</th><th>差异样例</th><th>耗时</th></tr></thead>
          <tbody>{offline_rows}</tbody>
        </table>
      </div>
    </section>

    {anomaly_section}

    <p class="footer">本报告由 gamelog-guard 自动生成。JSON 结果可继续接入 Allure、JUnit、制品库或告警系统。</p>
  </main>
</body>
</html>
"""


def build_html_report(
    realtime_path: Path,
    offline_path: Path,
    gate_path: Path,
    output_path: Path,
    anomaly_path: Path | None = None,
) -> Path:
    realtime = read_json(realtime_path)
    offline = read_json(offline_path)
    gate = read_json(gate_path)
    anomaly = read_json(anomaly_path) if anomaly_path and anomaly_path.exists() else None
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        render_html_report(realtime, offline, gate, anomaly),
        encoding="utf-8",
    )
    return output_path
