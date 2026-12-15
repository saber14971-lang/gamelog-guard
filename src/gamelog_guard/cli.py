from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import yaml

from gamelog_guard.anomaly import detect_anomalies
from gamelog_guard.contracts import Contract
from gamelog_guard.gate import evaluate_publication_gate
from gamelog_guard.generator import generate_dataset, generate_metric_history
from gamelog_guard.llm import build_contract_prompt, infer_candidate_contract
from gamelog_guard.offline import run_offline_checks
from gamelog_guard.pipeline import run_pipeline
from gamelog_guard.reporting import build_html_report
from gamelog_guard.sampling import (
    publish_kafka,
    publish_local,
    sample_kafka,
    sample_local_queue,
)
from gamelog_guard.storage import read_json, read_jsonl, write_json, write_jsonl, write_parquet
from gamelog_guard.warehouse import materialize_warehouse


def _project_path(relative: str) -> Path:
    override = os.environ.get("GAMELOG_GUARD_HOME")
    if override:
        return Path(override) / relative
    cwd_candidate = Path.cwd() / relative
    if cwd_candidate.exists():
        return cwd_candidate
    source_candidate = Path(__file__).resolve().parents[2] / relative
    return source_candidate if source_candidate.exists() else cwd_candidate


def _default_contract() -> Path:
    return _project_path("contracts/game_behavior_log.yaml")


def _default_checks() -> Path:
    return _project_path("contracts/offline_checks.yaml")


def _cmd_generate(args: argparse.Namespace) -> int:
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    dataset = generate_dataset(
        count=args.count,
        anomaly_rate=args.anomaly_rate,
        seed=args.seed,
    )
    write_jsonl(output_dir / "raw_events.jsonl", dataset.events)
    write_jsonl(output_dir / "source_orders.jsonl", dataset.orders)
    history = generate_metric_history(days=args.history_days, seed=args.seed)
    write_parquet(output_dir / "metric_history.parquet", history)
    print(f"已生成 {len(dataset.events)} 条日志、{len(dataset.orders)} 条订单")
    return 0


def _cmd_publish(args: argparse.Namespace) -> int:
    input_path = Path(args.input)
    if args.kafka_bootstrap:
        count = publish_kafka(input_path, args.kafka_bootstrap, args.topic)
        print(f"已向 Kafka Topic {args.topic} 写入 {count} 条消息")
        return 0
    count = publish_local(
        input_path,
        Path(args.queue),
        Path(args.snapshot),
        append=args.append,
    )
    print(f"已发布 {count} 条消息到本地队列与源快照")
    return 0


def _cmd_realtime(args: argparse.Namespace) -> int:
    contract = Contract.load(Path(args.contract))
    sample_size = args.sample_size or contract.default_sample_size
    if args.kafka_bootstrap:
        events = sample_kafka(
            bootstrap_servers=args.kafka_bootstrap,
            topic=args.topic,
            sample_size=sample_size,
            group_id=args.group_id,
        )
    else:
        events = sample_local_queue(Path(args.input), sample_size)
    report = contract.validate_events(events)
    output = Path(args.output)
    write_json(output, report)
    print(
        f"实时校验完成：样本 {report['sample_size']}，"
        f"致命率 {report['fatal_event_ratio']:.2%}，门禁 {'通过' if report['gate_allowed'] else '阻断'}"
    )
    return 0 if report["gate_allowed"] or not args.fail_on_gate else 2


def _cmd_materialize(args: argparse.Namespace) -> int:
    paths = materialize_warehouse(
        events_path=Path(args.events),
        orders_path=Path(args.orders),
        warehouse_dir=Path(args.warehouse),
    )
    print("离线表已生成：" + ", ".join(path.name for path in paths.values()))
    return 0


def _cmd_offline(args: argparse.Namespace) -> int:
    report = run_offline_checks(
        contract_path=Path(args.contract),
        checks_path=Path(args.checks),
        warehouse_dir=Path(args.warehouse),
        source_events_path=Path(args.source),
    )
    write_json(Path(args.output), report)
    print(
        f"离线校验完成：{report['summary']['passed_checks']}/{report['summary']['check_count']} 通过，"
        f"状态 {report['status']}"
    )
    return 0 if report["gate_allowed"] or not args.fail_on_gate else 2


def _cmd_gate(args: argparse.Namespace) -> int:
    report = evaluate_publication_gate(
        read_json(Path(args.realtime)),
        read_json(Path(args.offline)),
        max_fatal_ratio=args.max_fatal_ratio,
    )
    write_json(Path(args.output), report)
    print(f"发布门禁：{report['status']} ({report['release_tag']})")
    for reason in report["reasons"]:
        print(f"- {reason}")
    return 0 if report["auto_publish_allowed"] else 2


def _cmd_report(args: argparse.Namespace) -> int:
    anomaly = Path(args.anomaly) if args.anomaly else None
    output = build_html_report(
        realtime_path=Path(args.realtime),
        offline_path=Path(args.offline),
        gate_path=Path(args.gate),
        output_path=Path(args.output),
        anomaly_path=anomaly,
    )
    print(f"HTML 报告已生成：{output}")
    return 0


def _cmd_anomaly(args: argparse.Namespace) -> int:
    report = detect_anomalies(
        metrics_path=Path(args.metrics),
        metrics=args.metric or None,
        window=args.window,
        sigma=args.sigma,
        moving_average_ratio=args.moving_average_ratio,
    )
    write_json(Path(args.output), report)
    print(
        f"异常检测完成：{report['summary']['anomaly_count']} 个异常，"
        f"状态 {report['status']}"
    )
    return 0


def _cmd_contract_prompt(args: argparse.Namespace) -> int:
    samples = read_jsonl(Path(args.input))
    candidate = infer_candidate_contract(samples, event_name=args.event_name)
    prompt = build_contract_prompt(
        samples,
        candidate,
        event_name=args.event_name,
        sample_limit=args.sample_limit,
    )
    candidate_path = Path(args.candidate_output)
    prompt_path = Path(args.prompt_output)
    candidate_path.parent.mkdir(parents=True, exist_ok=True)
    prompt_path.parent.mkdir(parents=True, exist_ok=True)
    candidate_path.write_text(
        yaml.safe_dump(candidate, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    prompt_path.write_text(prompt, encoding="utf-8")
    print(f"候选契约已生成：{candidate_path}")
    print(f"待审核 Prompt 已生成：{prompt_path}")
    return 0


def _cmd_demo(args: argparse.Namespace) -> int:
    artifacts = run_pipeline(
        root=Path(args.work_dir),
        contract_path=Path(args.contract),
        checks_path=Path(args.checks),
        count=args.count,
        anomaly_rate=args.anomaly_rate,
        seed=args.seed,
        sample_size=args.sample_size,
        max_fatal_ratio=args.max_fatal_ratio,
    )
    summary = read_json(artifacts.summary)
    print(f"演示运行完成：{summary['status']}")
    print(f"实时致命率：{summary['realtime']['fatal_event_ratio']:.2%}")
    print(f"离线检查：{summary['offline']['passed_checks']}/{summary['offline']['check_count']} 通过")
    print(f"HTML 报告：{artifacts.html_report}")
    for reason in summary["gate_reasons"]:
        print(f"- {reason}")
    return 0 if summary["status"] == "pass" or not args.fail_on_gate else 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gamelog-guard",
        description="GameLog Guard 游戏行为日志数据质量平台",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="生成正常与异常日志样本")
    generate.add_argument("--count", type=int, default=500)
    generate.add_argument("--anomaly-rate", type=float, default=0.08)
    generate.add_argument("--seed", type=int, default=42)
    generate.add_argument("--history-days", type=int, default=30)
    generate.add_argument("--output-dir", default="data")
    generate.set_defaults(func=_cmd_generate)

    publish = subparsers.add_parser("publish", help="写 Kafka 或本地模拟队列")
    publish.add_argument("--input", default="data/raw_events.jsonl")
    publish.add_argument("--queue", default="data/queue/game_behavior_log.jsonl")
    publish.add_argument("--snapshot", default="data/queue/source_events.parquet")
    publish.add_argument("--append", action="store_true")
    publish.add_argument("--kafka-bootstrap")
    publish.add_argument("--topic", default="game_behavior_log")
    publish.set_defaults(func=_cmd_publish)

    realtime = subparsers.add_parser("realtime", help="消费最近 N 条并执行契约校验")
    realtime.add_argument("--input", default="data/queue/game_behavior_log.jsonl")
    realtime.add_argument("--contract", default=str(_default_contract()))
    realtime.add_argument("--sample-size", type=int)
    realtime.add_argument("--output", default="reports/realtime.json")
    realtime.add_argument("--kafka-bootstrap")
    realtime.add_argument("--topic", default="game_behavior_log")
    realtime.add_argument("--group-id", default="gamelog-guard-qa-sampler")
    realtime.add_argument("--fail-on-gate", action="store_true")
    realtime.set_defaults(func=_cmd_realtime)

    materialize = subparsers.add_parser("materialize", help="生成离线 Parquet 数仓表")
    materialize.add_argument("--events", default="data/queue/game_behavior_log.jsonl")
    materialize.add_argument("--orders", default="data/source_orders.jsonl")
    materialize.add_argument("--warehouse", default="data/warehouse")
    materialize.set_defaults(func=_cmd_materialize)

    offline = subparsers.add_parser("offline", help="执行离线全量 SQL 校验")
    offline.add_argument("--contract", default=str(_default_contract()))
    offline.add_argument("--checks", default=str(_default_checks()))
    offline.add_argument("--warehouse", default="data/warehouse")
    offline.add_argument("--source", default="data/queue/source_events.parquet")
    offline.add_argument("--output", default="reports/offline.json")
    offline.add_argument("--fail-on-gate", action="store_true")
    offline.set_defaults(func=_cmd_offline)

    gate = subparsers.add_parser("gate", help="合并实时与离线结果并判断发布门禁")
    gate.add_argument("--realtime", default="reports/realtime.json")
    gate.add_argument("--offline", default="reports/offline.json")
    gate.add_argument("--output", default="reports/gate.json")
    gate.add_argument("--max-fatal-ratio", type=float)
    gate.set_defaults(func=_cmd_gate)

    report = subparsers.add_parser("report", help="生成统一 HTML 报告")
    report.add_argument("--realtime", default="reports/realtime.json")
    report.add_argument("--offline", default="reports/offline.json")
    report.add_argument("--gate", default="reports/gate.json")
    report.add_argument("--anomaly", default="reports/anomaly.json")
    report.add_argument("--output", default="reports/quality_report.html")
    report.set_defaults(func=_cmd_report)

    anomaly = subparsers.add_parser("anomaly", help="执行 3σ 与移动平均异常检测")
    anomaly.add_argument("--metrics", default="data/metric_history.parquet")
    anomaly.add_argument("--metric", action="append")
    anomaly.add_argument("--window", type=int, default=7)
    anomaly.add_argument("--sigma", type=float, default=3.0)
    anomaly.add_argument("--moving-average-ratio", type=float, default=0.30)
    anomaly.add_argument("--output", default="reports/anomaly.json")
    anomaly.set_defaults(func=_cmd_anomaly)

    contract_prompt = subparsers.add_parser(
        "contract-prompt",
        help="从样本生成候选契约与人工审核 Prompt",
    )
    contract_prompt.add_argument("--input", default="data/raw_events.jsonl")
    contract_prompt.add_argument("--event-name", default="game_behavior_log")
    contract_prompt.add_argument("--sample-limit", type=int, default=8)
    contract_prompt.add_argument(
        "--candidate-output",
        default="reports/contract_candidate.yaml",
    )
    contract_prompt.add_argument(
        "--prompt-output",
        default="reports/contract_review_prompt.md",
    )
    contract_prompt.set_defaults(func=_cmd_contract_prompt)

    demo = subparsers.add_parser("demo", help="一键运行端到端演示")
    demo.add_argument("--work-dir", default="demo_run")
    demo.add_argument("--contract", default=str(_default_contract()))
    demo.add_argument("--checks", default=str(_default_checks()))
    demo.add_argument("--count", type=int, default=500)
    demo.add_argument("--anomaly-rate", type=float, default=0.08)
    demo.add_argument("--seed", type=int, default=42)
    demo.add_argument("--sample-size", type=int)
    demo.add_argument("--max-fatal-ratio", type=float)
    demo.add_argument("--fail-on-gate", action="store_true")
    demo.set_defaults(func=_cmd_demo)

    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
