[English](suites-reports.md) | [中文](suites-reports.zh-CN.md) · [中文 README](../../README.zh-CN.md)

# Suite、报告与验证

本参考说明验证入口、录制/回放/OTel、suite 计划和报告。
权威规则见 [invariants.md](../invariants.md)。

## 验证入口

Flowwright 有四个验证层级。选择能覆盖改动能的最便宜层级。仅当行为位于
fake executor 或 contrib provider 之外时，才需要真实应用验证。

| 改动内容 | 入口 | 证据 |
| --- | --- | --- |
| Flow JSON/YAML、绑定、Action manifest | `flowwright lint`、`flowwright snapshot --check` | 诊断和快照漂移 |
| 框架代码（runner、表达式、证据） | 单元测试和 `scripts/check_wheel.py` | unittest 输出和 wheel 安装检查 |
| Provider 或 Action 行为 | provider 驱动的 Flow（`flowwright run`） | 证据 manifest、trace、outcome、captures |
| 无原始进程复现失败 | `flowwright replay` | 相同的录制结果 |
| 多组输入 | 带 `axes` 的 `flowwright suite` | 含 `axis_values` 的 suite 摘要 |
| 外部工具中的 trace | `--otel FILE`、`flowwright otel-check FILE` | OTLP/JSON |
| 报告/CI 注解 | `--report-dir DIR`、`flowwright report PATH` | JUnit/Markdown/HTML/annotations |
| 提交时 step 描述 | `flowwright lint --staged` | FLOW-035/FLOW-047 诊断 |
| 本地化契约 | `flowwright catalog --localization --check`、`flowwright snapshot --check` | 本地化报告和快照漂移 |
| 合并前 | 包 unittest 套件加项目门禁 | 统一门禁结果 |

项目专用 adapter 会增加自己的验证入口。行为级证明必须走用户路径，不得只用
测试专用 setter。证明必须捕获 action、结果状态和副作用。

## 录制、回放、故障注入与 OTel

`run --record FILE` 写出 `flowwright.recording/v1` 文档。它记录每次 Action
调用的求值参数，以及结果或失败类别。它包含 `timeout` 失败和 cleanup step。

`replay` 用 no-op provider 把这些答案回送给同一个 Flow。它不需要引擎、构建或
adapter 模块。Flow hash 和 registry hash 必须匹配。Flow 改变、Action 流分叉或
结果不同都属于基础设施错误，不是通过。

回放重建录制的 close 结果和 `failure_capture`。回放把录制的 timeout 重新抛出
为 `ActionTimeout`。回放把 `cleanup_error`/`cleanup_category` 纳入结果比较。

多 context 录制会在每个 Action 行加 `context`，并加一个 `contexts` 列表，
其中包含每个 context 的 close 和 failure capture。回放按 session 恢复各
context 的 close/capture。Action 的 context 或 context 结果与录制不一致时，
回放显式失败。

`run --fault ACTION=CATEGORY[@N]` 在一个 Action 出现处注入确定性失败。用它演练
retry 和退出分类。

`run --otel FILE` 把 trace 写为 OTLP/JSON。`otel-check FILE` 无需 collector
即可校验 id、parent 链接、时间戳、状态和属性。`timeout`、`provider.abort` 和
`provider.capture_failure` 作为 span 事件出现在当前 step 或 flow span 上。这些
事件携带 `flow.reason` 和 `flow.failure_capture` 属性。span 状态为 `error`。

## Suite

Suite（`flowwright.suite/v1`）是独立 JSON 文档。它选择可运行 Flow，并声明
suite 级配置和生命周期。

### Suite 文档字段

```json
{
  "schema": "flowwright.suite/v1",
  "id": "sample.headless",
  "title": "Sample headless suite",
  "tags": ["smoke"],
  "flows": ["sample.ui.*"],
  "exclude": ["sample.ui.windowed"],
  "flow_suite": "sample/control",
  "flow_tags": ["smoke"],
  "defaults": {
    "provider": "sample",
    "target": {"project": "SampleApp"},
    "timeout_s": 120
  },
  "variables": {"marker": "shared"},
  "environment": {"FLOWWRIGHT_MODE": "headless"},
  "axes": [{"name": "lang", "values": ["py", "cpp"]}],
  "setup": ["suite.boot"],
  "teardown": ["suite.shutdown"],
  "skip": ["sample.ui.slow"],
  "xfail": ["sample.ui.known"],
  "quarantine": ["sample.ui.flaky"]
}
```

Flow 文档可带 `suite` 和 `tags` 元数据供选择使用。

- `flows` 是 Flow id glob 模式列表。
- `exclude` 移除匹配项。
- `flow_suite` 匹配 Flow 的 `suite` 字段。
- `flow_tags` 要求列出所有 tag。
- 每个选中 Flow 以及每个 setup/teardown 匹配都必须可运行。
- 匹配不到任何项的 include 模式是错误。

### Axes 与 case 展开

可选 `axes` 列表的条目形式为 `{"name": ..., "values": [...]}`。它按稳定的
笛卡尔积展开每个选中 Flow。case 使用标识 `flow_id#index`。

Axis 值合并进 Flow `inputs`，顺序如下。Suite `variables` 最低，axis 值其次，
CLI inputs 最高。

`variables` 是基础 Flow inputs。Axis 值或 CLI inputs 覆盖它们。`environment`
在 suite 运行期间作用于 runner 进程和继承的子进程。运行后恢复。

`--flow`/`--tag`/`--flow-suite` 过滤器在展开前作用于选中 Flow。测试计划运行
将过滤器作用于选中的计划 Flow。过滤器在 axes 展开前生效。过滤后的 suite 仍
运行 setup 和 teardown。

`defaults` 填充缺失的 `run.provider`/`run.timeout_s` 并合并 `target`。Flow
的 target 键优先。设置了 `defaults.provider` 时，suite 可以直接选择没有 `run`
块的可复用 Flow。没有该回退时，suite 在执行前拒绝它。

### 生命周期与 modifier

Setup Flow 按顺序在选中 Flow 前运行一次。Teardown Flow 之后运行一次，即使
setup 或选中 Flow 失败。每个执行的 Flow（含 setup 和 teardown）都有自己的
provider session 和 artifact 目录。

如果 setup Flow 未通过，剩余 setup Flow 停止。选中 Flow 记为 skipped，原因为
`setup failed`。Teardown 仍运行。Setup 和 teardown 围绕所有展开 case 只运行一次。

`skip`/`xfail`/`quarantine` 模式匹配 Flow id 或展开 cell id。Modifier 优先级为
skip、xfail、quarantine。

- Skipped Flow 不运行。
- Xfail 失败变为 `xfailed`（退出码 0）。
- Xpass 变为 `xpassed`（退出码 1）。
- Quarantined 失败变为 `quarantined`（退出码 0）。
- Quarantined 失败保留原始 flow 结果。

`flowwright suite --repeat N` 最多重试失败 case N 次。只在后续尝试通过的 case
标为 `flaky`。`--flake-budget RATIO` 在 flake 率超过预算时返回退出码 1。它记录
`repeat`、`flake_budget`、`flake_rate`、每个条目的 `attempts` 和总计。

### 摘要

Suite 摘要记录顶层 `axes`。每个 axis 条目携带 `id`/`index`/`axis_values`。
报告渲染相同的 cell id 和 `inputs`/axis 值。

`flowwright suite` 写出带条目行的 `summary.json`。条目行包含角色、有效状态/退出
码、原始 flow 状态、tags、cleanup/failure 字段和 artifacts。命令返回条目有效
退出码的最大值。

### 元数据过滤与 API 兼容

`suite` 和 `catalog` 接受 flow 元数据过滤器：

- `--flow GLOB` 匹配 Flow id。
- `--tag TAG` 可重复；所有列出的 tag 都必须满足。
- `--flow-suite GLOB` 匹配 Flow 的 `suite` 字段。`--suite GLOB` 是
  `catalog` 上的别名。

`catalog` 从过滤后的 Flow 派生 flow 行和覆盖率。显示的行和覆盖率一致。它列出
工作区 suite 及其选中 Flow、生命周期 Flow 和 modifier。

测试计划集合与结果使用 `/api/collections`、`/api/test-plans` 和
`/api/test-plans/<run>`。Console 暴露 `/api/suites`。它在 flow 详情中显示
suite/tag/requirement pill 和元数据，并在 flow 搜索中按其过滤。它也在总览中
汇总声明的 suite。见 [console.zh-CN.md](console.zh-CN.md)。

## 报告与 CI 注解

`run`、`replay` 和 `suite` 接受 `--report-dir DIR`。命令结束后，
它写出 `junit.xml`、`summary.md`、`summary.html` 和 `annotations.txt`。stdout
保留正常 JSON 载荷。

`flowwright report PATH` 之后渲染相同输出。`PATH` 可以是运行证据目录、测试计划
摘要 JSON 或其目录。

- `--junit FILE`、`--markdown FILE`、`--html FILE` 和 `--report-dir DIR` 写出
  文件。
- `--annotations github` 把 GitHub Actions workflow 命令打印到 stdout。
- 没有输出选项时，命令打印 Markdown 摘要。
- `--workspace FILE` 选择自定义脱敏策略。
- 报告命令的退出码与输入结果一致。

JUnit 按 provider 或 suite 角色分组 case。`failed`/`xpassed` 变为 `<failure>`。
`error` 变为 `<error>`。`skipped`/`xfailed`/`quarantined` 变为 `<skipped>`。
时长来自 trace 时间戳或记录的 row 时间。

Markdown 和 HTML 包含总计、inputs、错误类别/消息、cleanup 和 soft failures、
failure capture、各 context 的 close/capture/artifact 路径以及 artifact 路径。
HTML 是自包含的转义页面。

GitHub 注解对 failures/errors 输出 `::error`，对 flaky pass 输出 `::warning`。
它们转义 `%`、换行、`:` 和 `,`。所有报告输出都经过工作区 redactor。
