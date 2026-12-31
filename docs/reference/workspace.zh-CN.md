# Workspace 参考

[English](workspace.md) | [中文](workspace.zh-CN.md) · [中文 README](../../README.zh-CN.md)

本文件说明 Workspace 文档、Workspace 命令、Evidence 策略、覆盖率策略、本地化策略和 Flow 源格式。contrib Provider、contrib Action 和外部 Extension 包见 [extensions.zh-CN.md](extensions.zh-CN.md)。

## 命令

命令把 JSON 或请求的报告写到 stdout。退出码：

- `0`：通过。
- `1`：断言失败或发现问题。
- `2`：用法、配置、IO 或基础设施失败。

```bash
flowwright fmt --check path/to/flow.flow.json
flowwright fmt path/to/flow.flow.yaml
flowwright lint path/to/flow.flow.json --workspace path/to/flowwright.workspace.json
flowwright lint path/to/flows --workspace path/to/flowwright.workspace.json --json
flowwright lint --staged --workspace path/to/flowwright.workspace.json
flowwright catalog --workspace path/to/flowwright.workspace.json --actions
flowwright snapshot --workspace path/to/flowwright.workspace.json --out path/to/actions.json
flowwright snapshot --workspace path/to/flowwright.workspace.json --out path/to/actions.json --check
flowwright catalog --workspace path/to/flowwright.workspace.json
flowwright catalog --workspace path/to/flowwright.workspace.json --coverage
flowwright catalog --workspace path/to/flowwright.workspace.json --coverage --check
flowwright catalog --workspace path/to/flowwright.workspace.json --localization
flowwright catalog --workspace path/to/flowwright.workspace.json --localization --check
flowwright catalog --graph example.flow --workspace path/to/flowwright.workspace.json
flowwright run example.flow --workspace path/to/flowwright.workspace.json --artifacts artifacts/flowwright
flowwright run example.flow --workspace path/to/flowwright.workspace.json \
  --record artifacts/flowwright/example.recording.json --otel artifacts/flowwright/example.otel.json
flowwright replay artifacts/flowwright/example.recording.json \
  --workspace path/to/flowwright.workspace.json --artifacts artifacts/flowwright-replay
flowwright suite path/to/suite.json --workspace path/to/flowwright.workspace.json \
  --artifacts artifacts/flowwright-suite --report-dir artifacts/flowwright-reports
flowwright report artifacts/flowwright/<run-dir> --report-dir artifacts/flowwright-reports
flowwright report artifacts/flowwright/<run-dir> --annotations github
flowwright adapter-template path/to/new-adapter --id my-adapter
flowwright otel-check artifacts/flowwright/example.otel.json
flowwright prune --workspace path/to/flowwright.workspace.json --older-than-days 14 --keep 5 --dry-run
flowwright prune --workspace path/to/flowwright.workspace.json --keep 10
flowwright console --workspace path/to/flowwright.workspace.json --port 8765 --open
```

### 命令作用与参数

| 命令 | 作用 | 参数与规则 |
| --- | --- | --- |
| `fmt` | 按源格式规范化 JSON 或 YAML Flow 源。 | `PATH...`、`--check`、`--stdout`。`--check` 不写入文件；需要修改时退出 1。YAML 格式化会重写文档，不保留注释。 |
| `lint` | 用静态数据校验 Flow 源、绑定和引用。 | `PATH...`、`--workspace`、`--actions`（可重复）、`--root`（可重复）、`--no-format`、`--require-step-descriptions`、`--json`。`--staged` 用 `--workspace` 对已暂存的新建或修改 Workspace Flow 执行提交钩子检查，并报告 `FLOW-035`、`FLOW-046` 和 `FLOW-047`。lint 应用 workspace 的 `localization.required_locales` 并报告 `FLOW-047`。lint 不导入项目代码。 |
| `snapshot` | 从代码注册表生成或检查 Action snapshot。 | `--workspace`、`--out`、`--source MODULE`、`--check`。文件过期时 `--check` 退出 1。Action 描述缺少 workspace `localization.required_locales` 时，生成和 `--check` 也退出 1。 |
| `catalog` | 打印只读 Flow 和 Action 清单。 | `--workspace`。`--actions`（可配套可重复的 `--manifest`）打印合并后的 Action manifest snapshot。`--coverage` 打印覆盖率；加 `--check` 在覆盖率有问题时退出 1。`--localization` 打印 Flow、suite 和 Action 的本地化策略报告；加 `--check` 在本地化有问题时退出 1。`--graph FLOW` 把一个 Flow 的静态图打印为 JSON。 |
| `run` | 用 Provider 运行 Flow 并写入 Evidence。 | `FLOW`、`--workspace`、`--artifacts`、`--record FILE`、`--otel FILE`、`--allow-danger ACTION`。 |
| `replay` | 不启动原引擎，重放 Action 流。 | `RECORDING`、`--workspace`、`--artifacts`、`--otel FILE`。 |
| `suite` | 运行 Suite 测试计划选择的 Flow。 | `suite`、`--workspace`、`--artifacts`、`--report-dir`。 |
| `report` | 从 Evidence 或摘要生成报告或 CI 注解。 | `PATH`、`--report-dir`、`--annotations github`。 |
| `adapter-template` | 写入可运行的适配器 starter。 | `DIR`、`--id ID`。 |
| `otel-check` | 校验 OTLP/JSON trace 文档。 | `FILE`。 |
| `prune` | 删除已识别的 run 和 Suite 结果目录。 | `--workspace`、`--artifacts`、`--older-than-days DAYS`、`--keep N`、`--kind KIND`（可重复）、`--dry-run`。只删除解析后 `artifact_root` 直接子级中的已识别目录。 |
| `console` | 启动本地 Workspace Console 和执行队列。 | `--workspace`、`--host`、`--port`、`--open`。 |

## Workspace 文档

Workspace 是 JSON 文档。它列出 Flow 根目录、Provider、Action 源、Suite 源和 artifact 根目录。

```json
{
  "schema": "flowwright.workspace/v1",
  "roots": ["flows"],
  "actions": [
    {
      "manifest": "flowwright.actions.json",
      "module": "flowwright.contrib.registry",
      "factory": "create_registry"
    }
  ],
  "providers": [
    {
      "id": "process",
      "module": "flowwright.contrib.process_provider",
      "factory": "create_provider",
      "descriptor": "providers/process.provider.json"
    }
  ],
  "suites": ["suites/*.suite.json"],
  "artifact_root": "artifacts/flowwright",
  "redaction": {
    "keys": ["password", "token"],
    "patterns": ["(?i)Bearer\\s+(?P<secret>[A-Za-z0-9._~+/=-]+)"],
    "replacement": "[REDACTED]"
  },
  "evidence": {
    "keep_runs": 20,
    "max_trace_events": 5000,
    "max_log_bytes": 262144,
    "max_value_bytes": 16384
  },
  "coverage": {
    "required": ["file.*", "http.*"],
    "waivers": [
      {
        "action": "http.assert_status",
        "reason": "covered by the project API suite",
        "owner": "qa",
        "expires": "2027-03-31"
      }
    ]
  },
  "localization": {
    "required_locales": ["zh-CN", "en"]
  }
}
```

| 字段 | 配置位置 | 作用 |
| --- | --- | --- |
| `schema` | `flowwright.workspace.json` | Workspace schema：`flowwright.workspace/v1`。 |
| `roots` | `flowwright.workspace.json` | Flow 根目录。 |
| `actions` | `flowwright.workspace.json` | Action 源条目，包含 `manifest`、`module` 和 `factory`。 |
| `providers` | `flowwright.workspace.json` | Provider 条目，包含 `id`、`module`、`factory`、可选 `descriptor` 和可选 `capabilities`。 |
| `providers[].capabilities` | `flowwright.workspace.json` | 可选的能力需求词表。Provider 用它声明需求能力。 |
| `suites` | `flowwright.workspace.json` | 可选的 Suite 路径或 glob，用于 catalog 和 Console 的 Suite 视图。 |
| `artifact_root` | `flowwright.workspace.json` | 默认 Evidence 根目录。 |
| `redaction` | `flowwright.workspace.json` | 可选的 Evidence 脱敏策略。 |
| `evidence` | `flowwright.workspace.json` | 可选的 Evidence 保留和截断策略。 |
| `coverage` | `flowwright.workspace.json` | 项目自有的覆盖率策略。 |
| `localization` | `flowwright.workspace.json` | 可选的本地化标题、step/branch 描述和 Action 描述的必需 locale 策略。 |
| `extensions` | `flowwright.workspace.json` | 可选的 Extension 收集配置块。见 [extensions.zh-CN.md](extensions.zh-CN.md)。 |

Action manifest 是 snapshot，不是第二套注册机制。lint 读取 snapshot，不导入项目代码。这样静态工具和执行器对每个 Action 的判断保持一致。所有静态工具（`lint`、`catalog` 和 Console）只读取 `actions.json` snapshot 和 Workspace 元数据。`flowwright snapshot` 从 Workspace 指定的代码注册表生成 snapshot。提交 snapshot，并用漂移检查保持同步。不要手动修改 `actions.json`。如果 Flow 未通过 lint 或 snapshot `--check`，就从注册表重新生成 snapshot。Action 的 `args` 和 `result` schema 必须与运行时行为一致。

`providers[].descriptor` 是可选项。它引用 `flowwright.provider/v1` 文档。JSON Schema 位于 `schemas/provider.schema.json`。Descriptor 是静态 JSON 文档，包含：

- `id`。
- `capabilities`。
- 用于 `run.target` 的 JSON Schema。
- 用于工厂 `options` 的可选 JSON Schema。
- 可选的 `api_version` 和 `min_api_version` 兼容声明。

Workspace 加载时校验 Descriptor。它检查 Descriptor 的 `id` 是否匹配 Provider 条目的 `id`。它还检查条目 options 是否符合 schema，并检查 API 声明是否接受当前构建。Descriptor 的 capabilities 与条目 capabilities 合并。Flow 的 `run.target` 违反声明的 Provider target schema 时，lint 报告 `FLOW-038`。运行时校验同一 target；失败会在 Provider 生命周期前产生 `environment` 错误。

contrib process Descriptor 随包发布在 `flowwright/contrib/process.provider.json`。把 `descriptor` 指向副本或已安装路径。

Provider Descriptor 和 Extension manifest 接受可选的 `api_version` 和 `min_api_version` 字段。省略字段仍兼容旧适配器。加载器用 `ConfigurationError` 拒绝不兼容声明。依赖变更的公共 API 时，更新声明。不要绕过检查。见 [API 版本策略](../api-version-policy.md)。兼容的公共新增保持 `flowwright.API_VERSION`。破坏性变更提升它。

## 适配器 SDK 辅助项

`flowwright.sdk` 提供这些适配器辅助项：

- `check_provider_contract` 按 Descriptor 检查 Provider。它检查必需的生命周期方法、capabilities 和示例 target。
- `ProviderConformanceMixin` 为适配器测试套件提供可复用的 unittest 用例。
- `flowwright adapter-template DIR --id ID` 写入可运行的 starter。Starter 包含 Descriptor、Provider、Action 注册表、已提交的 `actions.json`、独立的 `workspace.json`、`workspace.fragment.json`、最小 Flow、带输入轴的 smoke Suite、一致性测试和 README。
- Starter README 说明 install → lint → snapshot → run → Suite → report 路径。它也说明 host 所有权、外部 attach 和单实例冲突约定。它不包含引擎专属或调试器专属用例。

在项目适配器测试中运行一致性 mixin。

## Evidence 策略

`redaction` 和 `evidence` 是可选的 Workspace Evidence 策略。

省略 `redaction` 时，Flowwright 保留内置凭据脱敏。默认规则覆盖常见键名、`Bearer` 和 `Basic` 模式、`password=...` 和 URL userinfo 模式。自定义 `keys` 和 `patterns` 替换默认值。Pattern 可以命名 `secret` 组，只替换该片段。`redaction.replacement` 设置替换文本，例如 `[REDACTED]`。`redaction.enabled: false` 关闭脱敏。

省略 `evidence` 时，Flowwright 不设置保留或截断限制。策略字段：

- `evidence.keep_runs` 保留最新的 N 个匹配 run 目录。
- `evidence.max_trace_events` 限制写入的 trace，并添加 `trace.truncated` 标记。
- `evidence.max_log_bytes` 限制 Provider 和 Action 日志摘录。
- `evidence.max_value_bytes` 把过大的脱敏 trace 明细值转存到 `trace-values/<sha256>.json`。

对于转存值，trace 保留 `{"$artifact", "size", "sha256"}` 引用。转存不改变绑定或 Action 行为。`manifest.json` 和 `failure-bundle.json` 在 `trace_values` 下列出 spill 文件及引用计数。为带大状态 snapshot 的实时运行配置 `evidence.max_value_bytes`。这样 trace 行保持有界，spill 文件也有索引。

## 覆盖率策略

`coverage` 是项目自有的覆盖率策略。Action manifest 不携带 waiver。Action manifest 可以把 Action 标记为 `required: true`。

`coverage.required` 用 `fnmatchcase` 添加 Action 名称或 glob 模式。这些模式叠加在 manifest 的 `required` Action 上。`coverage.waivers` 保存带期限的条目：

| 字段 | 含义 |
| --- | --- |
| `action` | Action 名称或 glob。 |
| `reason` | Waiver 原因。 |
| `owner` | Waiver 负责人。 |
| `expires` | `YYYY-MM-DD` 格式的到期日期。 |

匹配的 waiver 在 `expires` 日期过去前，让所需 Action 不进入 `required_uncovered`。

Coverage 输出包含 `required`、`required_uncovered`、`waived`、`expired_waivers` 和 `unmatched_required`。`unmatched_required` 包含未匹配任何已知 Action 的 required 模式。

`required_uncovered`、`expired_waivers` 或 `unmatched_required` 非空时，`catalog --coverage --check` 退出 1。否则退出 0。不带 `--check` 时，`catalog --coverage` 只报告清单。Console 概览和 gaps 视图显示 waived、expired-waiver 和 unmatched-pattern 计数。

## 本地化策略

`localization` 是可选的、项目自有的必需 locale 契约。`localization.required_locales` 是非空的 locale 标签列表，例如 `["zh-CN", "en"]`。标签大小写不敏感，`_` 和 `-` 等价。加载 workspace 时拒绝规范化后重复的标签。没有 `localization` 时，纯字符串描述和任意非空 locale 仍然有效。

设置 `localization.required_locales` 后，每个本地化字段都必须为每个必需 locale 提供非空条目：

- 每个 Flow 声明 `title` 和 `description` locale map。
- 每个 Flow step 描述声明 locale map，包括嵌套的 `then`/`else`/`steps`/`finally` 和并行分支 step。并行分支对象的 `description` 存在时也会检查。
- 每个 Workspace suite 声明 `title` 和 `description` locale map。
- 每个 Action snapshot 的 `description` 是 locale map。

执行入口：

- 带 `--workspace` 的 `lint` 和 `lint --staged` 在缺少必需 locale 或缺少必需本地化字段时报告 `FLOW-047`。`FLOW-035` 仍报告其他缺失的 step 描述；`FLOW-046` 报告没有描述的 Action。
- `flowwright catalog --workspace FILE --localization --check` 扫描整个 workspace 的 Flow、suite 和 Action snapshot 描述，有问题时退出 1。不带 `--check` 时打印报告（`schema: flowwright.localization/v1`）并退出 0。
- `snapshot` 生成和 `--check` 在注册表 Action 描述缺少必需 locale 时退出 1。
- Console 编辑器保存会应用 workspace 策略并拒绝不符合要求的 Flow 文档。

## Lint 错误码

| 错误码 | 规则 |
| --- | --- |
| `FLOW-001` | Flow 源语法错误。诊断包含行和列。 |
| `FLOW-002` | Flow 源不是规范形式。 |
| `FLOW-035` | Step 或 branch 缺少描述，或描述为空。 |
| `FLOW-038` | `run.target` 违反声明的 Provider target schema。 |
| `FLOW-040` | `mutate` 或 `destructive` Action 位于 `retry` 或 `wait` 下，且没有真正幂等性。 |
| `FLOW-044` | 禁止的 Action 或参数匹配 `ActionSpec.metadata`。 |
| `FLOW-045` | 运行时派生参数或配对参数违反 `ActionSpec.metadata`。 |
| `FLOW-046` | 被引用的 Action 没有描述。 |
| `FLOW-047` | 本地化字段缺少 workspace `localization.required_locales` 要求的 locale，或缺少必需的本地化字段。 |

描述接受字符串或 locale map，例如 `{"zh-CN": "...", "en": "..."}`。`FLOW-035` 和 `FLOW-046` 要求至少一个非空 locale。设置 workspace `localization.required_locales` 后，每个必需 locale 都必须存在，且 Flow/suite 的 title 和 description 必须存在（`FLOW-047`）。`fmt`、graph、`flow_hash` 和 lint 保留该 map。每个已注册 Action 都设置 `ActionSpec.description`。Snapshot 把它保存为 `description`。Console 的 Actions 视图显示并搜索描述。

## Flow 源格式

Flow 文件接受 JSON 和 YAML：

- `*.flow.json`
- `*.flow.yaml`
- `*.flow.yml`

两种格式解码为相同的 JSON 兼容文档。Schema 校验、lint、catalog、runner、Evidence 和 `flow_hash` 共用一套逻辑。现有 JSON Flow 不需要迁移。

YAML 使用严格的 YAML 1.2 core-style 标量子集：

- 只有 `true` 和 `false` 是布尔值。`yes`、`no`、`on` 和 `off` 保持字符串。
- 日期保持字符串。
- 键必须是字符串。
- 拒绝重复键。
- 拒绝非 JSON 值和非 JSON tag。示例：`.inf`、`.nan`、`!!timestamp`、`!!binary`。

源语法错误以 `FLOW-001` 报告行和列。可运行示例是 `tests/fixtures/run/fake.flow.yaml`。

`flowwright fmt` 按源格式规范化每个源，键顺序一致。格式化 YAML 会重写文档，不保留注释。`FLOW-002` 检查两种格式的规范形式。Workspace、Action manifest snapshot、录制和 Evidence 仍使用 JSON。
