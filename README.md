# GameLog Guard 游戏行为日志数据质量平台

GameLog Guard 围绕登录、战斗结算、抽卡、充值四类游戏行为日志，模拟“客户端上报 -> Kafka -> 实时消费 -> 离线数仓 -> T+1 报表”的完整链路，并提供配置化契约校验、离线全量 SQL 校验、统一报告、统计异常检测和 CI 发布门禁。

项目默认使用本地 JSONL 队列和 Parquet 数仓，无 Kafka、Hive 或 Spark 环境也能完整运行；安装可选依赖并启动 Kafka 兼容服务后，可以直接切换到真实 Topic 消费。

![GameLog Guard 数据质量报告桌面端](docs/screenshots/quality_report_desktop.png)

## 核心能力

- 实时链路：读取最近 N 条消息，执行 YAML 契约参数化校验。
- 离线链路：落 Parquet 明细，使用 DuckDB SQL 校验唯一性、完整性、一致性、跨层参照和业务口径。
- 质量分层：所有问题按“致命 / 警告 / 通过”输出，并保留 event_id、字段、实际值和预期值。
- 发布门禁：实时致命失败率超过阈值或离线存在致命问题时，阻断自动发布标记。
- 统一报告：生成机器可读 JSON 和可直接打开的 HTML 报告。
- 轻量 AI 增强：从样本生成候选契约和人工审核 Prompt，候选规则不会自动进入门禁。
- 指标监控：对 login_count、gacha_count 等日指标执行 3σ 和移动平均偏差检测。
- 自动化：Pytest、JUnit XML、pytest-html 和 GitHub Actions 定时任务。

## 架构

```mermaid
flowchart LR
    A[模拟客户端日志生成器] --> B[Kafka / 本地队列]
    B --> C[QA Consumer 最近 N 条抽样]
    C --> D[YAML 契约校验]
    B --> E[Parquet 离线明细]
    E --> F[小时/日汇总]
    E --> G[充值订单对照]
    D --> H[实时 JSON]
    F --> I[DuckDB SQL 全量校验]
    G --> I
    I --> J[离线 JSON]
    H --> K[发布门禁]
    J --> K
    E --> L[统计异常检测]
    K --> M[统一 HTML 报告]
    L --> M
```

## 快速开始

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\gamelog-guard.exe demo --work-dir demo_run --count 500 --anomaly-rate 0.08
```

默认演示会注入约 8% 的异常数据，因此门禁通常会显示 `blocked`，这是预期结果。干净链路可以使用：

```powershell
.\.venv\Scripts\gamelog-guard.exe demo --work-dir demo_run_clean --count 500 --anomaly-rate 0
```

报告位置：

```text
demo_run/reports/quality_report.html
demo_run/reports/realtime.json
demo_run/reports/offline.json
demo_run/reports/anomaly.json
demo_run/reports/gate.json
```

运行全部测试：

```powershell
.\.venv\Scripts\python.exe -m pytest `
  --junitxml=reports/junit.xml `
  --html=reports/pytest.html `
  --self-contained-html
```

## 常用命令

| 命令 | 作用 |
| --- | --- |
| `gamelog-guard generate` | 生成正常和异常日志、订单及 30 天指标历史 |
| `gamelog-guard publish` | 写入 Kafka Topic 或本地模拟队列 |
| `gamelog-guard realtime` | 消费最近 N 条并执行实时契约校验 |
| `gamelog-guard materialize` | 生成明细表、小时表、日表和订单表 |
| `gamelog-guard offline` | 执行 DuckDB 全量 SQL 校验 |
| `gamelog-guard gate` | 合并实时和离线结果并判断发布门禁 |
| `gamelog-guard report` | 生成统一 HTML 报告 |
| `gamelog-guard anomaly` | 执行 3σ 与移动平均异常检测 |
| `gamelog-guard contract-prompt` | 生成候选契约和人工审核 Prompt |
| `gamelog-guard demo` | 一键运行端到端演示 |

查看完整参数：

```powershell
.\.venv\Scripts\gamelog-guard.exe --help
.\.venv\Scripts\gamelog-guard.exe realtime --help
```

## 契约配置

实时契约位于 `contracts/game_behavior_log.yaml`。新增埋点或字段时优先修改 YAML，而不是增加散落在代码中的断言。

```yaml
fields:
  server_ts:
    type: timestamp
    required: true
    max_future_seconds: 30
    max_past_hours: 24

  gacha_count:
    type: integer
    min: 1
    max: 100
```

实时校验覆盖：

- 核心字段完整性。
- `event_type`、`server_id`、平台、渠道等枚举有效性。
- 字段类型、正则、数值区间。
- 时间戳不能晚于当前时间 30 秒，不能早于当前时间 24 小时。
- 抽样窗口内 event_id 唯一。
- `player_id + server_ts + event_type` 业务键重复。
- 按事件类型校验抽卡次数、战斗时长和充值金额。

## 离线校验

离线检查位于 `contracts/offline_checks.yaml`，每条检查由名称、严重级别、质量维度、描述和 SQL 组成。执行后返回差异样例，而不是只给一个失败布尔值。

| 检查 | 维度 | 核心断言 |
| --- | --- | --- |
| `event_id_unique` | 唯一性 | event_id 在按天分区内不重复 |
| `business_key_unique` | 唯一性 | 玩家、时间、事件类型业务键不重复 |
| `required_fields_complete` | 完整性 | 核心字段不为空 |
| `timestamp_parseable` | 时间戳合理性 | 时间戳可形成合法日期分区 |
| `timestamp_reasonable` | 时间戳合理性 | 全量数据不存在明显未来或过期时间 |
| `event_specific_fields_complete` | 完整性 | 四类事件专属字段完整 |
| `realtime_events_persisted` | 完整性 | 实时 Topic 的 event_id 已进入离线表 |
| `hourly_login_consistency` | 一致性 | 小时登录数与 Kafka 源快照偏差小于 0.1% |
| `recharge_amount_consistency` | 准确性 | 充值事件汇总与订单表金额一致 |
| `event_type_enum` | 枚举有效性 | 事件类型属于契约定义 |
| `server_id_allowed` | 服务器合法性 | 服务器编号合法 |
| `business_range` | 业务口径 | 抽卡、战斗、充值区间符合业务规则 |

## 发布门禁

门禁规则：

```text
实时致命事件比例 = 存在致命问题的事件数 / 抽样事件数
实时警告事件比例 = 存在警告问题的事件数 / 抽样事件数

当实时致命比例 > 5%
或实时警告比例 > 20%
或离线检查存在致命问题
或实时抽样为空
时，auto_publish_allowed = false
```

统计异常检测属于补充告警，不直接阻断发布。阈值可写入契约，也可以在执行 `gate` 时通过 `--max-fatal-ratio` 临时覆盖。

## 使用真实 Kafka

安装 Kafka 客户端：

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[kafka]"
docker compose -f infra/docker-compose.yml up -d
```

发布和抽样：

```powershell
.\.venv\Scripts\gamelog-guard.exe publish `
  --input data/raw_events.jsonl `
  --kafka-bootstrap localhost:9092 `
  --topic game_behavior_log

.\.venv\Scripts\gamelog-guard.exe realtime `
  --kafka-bootstrap localhost:9092 `
  --topic game_behavior_log `
  --sample-size 200 `
  --output reports/realtime.json
```

本地模拟队列和 Kafka 使用同一条校验路径，切换数据源不会改变契约规则。

## CI 与自动化

- `.github/workflows/realtime-quality.yml`：每小时执行实时契约抽样，门禁失败时任务失败。
- `.github/workflows/offline-quality.yml`：每天 UTC 19:17，即北京时间 03:17，执行测试和离线全量质量门禁。
- 两个工作流都会上传 JSON、HTML、JUnit 和 pytest-html 报告。

## 项目结构

```text
src/gamelog_guard/          GameLog Guard 核心生成、校验、门禁和报告逻辑
contracts/            YAML 契约、离线 SQL 检查、Prompt 与人工审核表
tests/                实时、离线、门禁、异常检测和 Prompt 测试
.github/workflows/    定时质量门禁
infra/                Kafka 兼容服务配置
docs/                 架构说明与问题复盘
```

更多说明：

- [问题复盘](docs/problem_review.md)


## 设计取舍

- 本地优先：课堂演示和 CI 不依赖外部 Kafka、Hive、Spark。
- 配置优先：字段约束和离线 SQL 从 YAML 读取，测试代码只负责编排。
- 差异优先：异常不仅给出失败状态，也返回具体 event_id、字段和差异行。
- 门禁可解释：每个阻断原因都有明确阈值或离线检查依据。
- AI 有边界：候选契约必须经过人工审核，Prompt 不允许直接修改生产门禁。

