[English](flows-runtime.md) | [中文](flows-runtime.zh-CN.md) · [中文 README](../../README.zh-CN.md)

# Flow 与 Runtime 参考

本页说明 Step IR、编排原语、描述、运行时、表达式、断言、重试、`wait`
和 schema 子集。HostManager 与托管实例见 [hosting.zh-CN.md](hosting.zh-CN.md)。约束规则见
[invariants.md](../invariants.md)。

## Step IR 与编排原语

step 是带标签的节点。`kind` 指定其 payload 键。可用类型为 `call`、`select`、`if`、
`foreach`、`parallel`、`call_flow`、`wait`、`let`、`expect` 和 `await`。可选 `id` 在
trace、失败上下文、证据和 graph 行中锚定该节点。

modifier（`assert`、`retry`、`timeout_s`、`continue_on_failure`、`finally`、`evidence`、
`screenshot`）是 runner 级语义。它们适用于任何 provider，不要求 provider 支持。不含
`kind` 的旧 step 仍可读取。`fmt` 写出规范形式，其中显式包含 `kind` 和 `id`。

### Step 节点

- `assert` 接受旧式单检查对象或 `checks: [...]`。每个检查可设置自己的
  `message`/`soft`。失败信息会指出失败的检查索引。
- `expect` 节点只运行断言检查，不调用 Action。
- `let` 节点绑定求值后的表达式或字面量：
  `{"kind": "let", "let": "x", "value": "${a + 1}"}`。
- `parallel` 分支可以是对象 `{"id", "steps", "outputs": [{"from", "to"}]}`。
  所有分支成功后，runner 将其 output 合并到父环境。列表分支仍然有效。
- `call_flow` 接受规范形式 `outputs: [{"from": "childOutput", "to": "parentVar"}]`
  以及旧式对象映射。可复用 Flow 可声明局部 `finally` 清理。它在返回或失败时运行。
  Lint 按声明的 output schema 检查成员访问（`FLOW-034`）。
- `wait` 轮询只读/幂等 Action。见 [wait](#wait)。
- `await` 等待 provider 事件：
  `{"kind": "await", "await": {"event", "filter", "timeout_s", "bind", "fallback"}}`。
  provider 通过 `supports_events = True` 和 `await_event(session, EventRequest)` 声明支持。
  无事件支持时，轮询 `fallback`（`call`、`args`、`until`、可选轮询/退避设置）复用
  `wait` 语义。若 event-only `await` 针对未声明 `events` 的 provider，Lint 报告
  `FLOW-043`。

### 节点级 modifier

- 节点级 `finally` 在节点及其重试之后运行，无论节点通过还是失败。
- `continue_on_failure: true` 记录一条 `continued_failures` 并继续。runner 永不因
  timeout 继续。最终 verdict 报告出现过的最高类别。
- `assert` 接受旧式单检查对象或 `checks: [...]`。

### 证据注解

`evidence` 注解作用于 step 或 Flow。字段为 `name`、`label`、`role`、`when`
（`success`/`failure`/`always`）、`state`、`capture`、`bind` 和 `provider`。

- runner 将 `<name>.flowwright-state.json` 文档写入 artifacts。
- runner 在 `artifact_index` 中将其注册为 `<name>.flowwright-state`，并带 step id。
- `capture` 可调用 Action。`bind` 将 capture 结果保存到 Flow 环境。未配置 capture 时，
  `bind` 保存状态文档。
- `provider: true` 使用可选的 `capture_evidence(session, EvidenceRequest)` 钩子
  （`supports_evidence = True`）。
- runner 级状态记录从不要求 provider 支持。

### 截图注解

`screenshot` 注解作用于任意 step。字段为 `name`、`label`、`role`、`when`
（`success`/`failure`/`always`，默认 `always`）和 `full_page`。

- runner 在 step 边界捕获 PNG。
- runner 在 manifest `artifact_index` 中注册它，带 `pointer`、`step_id`、`role` 和
  `label`。
- 可用时，trace 记录带尺寸的 `screenshot` 事件。
- `name` 默认取 step `id` 或由 pointer 派生的名称，例如 `steps-1`。列表追加 `-2`、
  `-3` 等。
- provider 通过 `supports_screenshots = True` 和
  `capture_screenshot(session, ScreenshotRequest)` 声明支持。将图像写入 `request.path`，
  或返回 bytes、路径或元数据映射。
- 失败捕获在 `failure` 证据之前运行，且永不掩盖原始错误。
- browser 和 cua 扩展实现该钩子。GhostTown 将其映射为实时 PIE 截图。
- Action 级截图（`browser.screenshot`、`cua.state`、`cua.wait`、`cua.desktop_state`、
  `ghosttown.pie.screenshot`）也调用 `ActionContext.record_artifact`。它们出现在同一索引中。

### Action 描述与元数据

`ActionSpec.description`（snapshot 的 `description`）记录每个 Action。接受字符串或
locale map，例如 `{"zh-CN": "读取数据", "en": "Read data"}`。若 Flow 引用的 Action
snapshot 在所有 locale 中都没有非空文本，`lint` 报告 `FLOW-046`。commit hook 也检查。
workspace `localization.required_locales` 要求每个列出的 locale（`FLOW-047`）；
`snapshot` 和 `catalog --localization --check` 执行该检查。console 的 Actions 视图按
UI 语言显示并搜索所有 locale。

本地化标题和描述：

- 字段：Flow `title`、Flow `description`、step/branch `description`、suite
  `title`/`description` 和 Action `description`。
- 每个字段接受普通字符串或语言标签到字符串的对象映射。例如
  `{"zh-CN": "...", "en": "..."}`。也接受 `default`。
- 解析顺序：当前语言、基础语言（`zh` 匹配 `zh-CN`，`en-US` 匹配 `en`）、`default`、
  第一个非空值。
- workspace `localization.required_locales` 要求其 locale 及 Flow/suite
  `title`/`description`（`FLOW-047`）；`catalog --localization --check` 审计 workspace。
- console 用 JavaScript 解析所选英文/中文的值。包括语言切换和 `?lang=zh|en` 深链参数。
- `fmt`、`catalog --graph`、`lint`（`FLOW-035`、`FLOW-046`、`FLOW-047`）和 `flow_hash`
  保留本地化 map 不变。

`ActionSpec.metadata`（snapshot 的 `metadata`）驱动通用 lint 规则：

| metadata 字段 | 规则 |
| --- | --- |
| `dynamic_args` | 必需的 `${...}` 表达式。 |
| `optional_dynamic_args` | 可选的 `${...}` 表达式。 |
| `paired_args` | 报告 `FLOW-044`。 |
| `forbidden`、`forbidden_arg_substrings` | 报告 `FLOW-045`。 |

### Suite 声明

suite 可声明显式 `cases`（`flow`、`id`、`variables`、`inputs`）。它也支持用于同步轴的
`axis_mode: "zip"`、用于确定性子集展开的 `sample: {"size", "seed"}`，以及 `groups`。
每个 group 包含 `flows` pattern、`setup`/`teardown`、`variables` 和 `environment`。

## Step 描述

每个 step 在 JSON 和 YAML 中都声明 `description` 字符串。用它说明 step 做什么、为何存在，
以及后续断言期望什么结果。`assert.message` 仍是精确的失败说明。`description` 属于 IR：

- `fmt` 在每个 step 中首先输出它。
- `catalog --graph` 在 step 节点上携带它。
- console 在 step 下渲染它。

`FLOW-035` 报告 `description` 缺失、非字符串或为空的每个 step。含嵌套的
`then`/`else`/`steps`/`parallel.branches`。直接 lint 用
`flowwright lint --require-step-descriptions` 启用该规则。`localization.required_locales`
增加 `FLOW-047`；`lint --staged` 也应用。

pre-commit 的 `flow-step-descriptions` 行对已暂存的新增或编辑 workspace root 下 Flow
运行 Flow lint。它从暂存 blob 运行 lint 并启用此规则。未改动的旧 Flow 不在该行 diff
范围内。该行不检查它们的描述，也不要求回填。纯重命名会跳过。编辑一个 Flow 会使其整个文件
受 `FLOW-035` 约束。请在同一改动中为其 step 补充描述。顶层 `finally` step 遵循同一描述
规则。

通用检查随核心 CLI 提供：`flowwright lint --staged`。它接受 `--workspace FILE`，
默认值为 git 顶层目录的 `flowwright.workspace.json`。它用 git 发现暂存 Flow blob，
并过滤到 workspace root。它运行同一 lint，包括 provider 能力与 descriptor target
元数据。它从不导入项目 Action 代码。

可在项目 commit hook 中安装：

```sh
# .githooks/pre-commit
flowwright lint --staged --workspace flowwright.workspace.json || exit 1
```

退出码 0 表示无相关暂存 Flow 或 lint 干净。退出码 1 报告诊断。退出码 2 报告 git、
workspace 或用法失败。

## 运行时生命周期

`FlowRunner` 拥有 provider 生命周期，并针对注入的 `ActionRegistry` 执行 Step AST。
Step 2 测试替身位于 `fake.py`：

```python
from flowwright.fake import FakeActionRegistry, FakeProvider
from flowwright.runner import FlowRunner

runner = FlowRunner(
    FakeActionRegistry(),
    {"fake": FakeProvider()},
    flows={"login": reusable_flow_document},
)
result = runner.run(flow_document)
assert result.passed, result.error
```

`result.trace` 是内存中的事件元组。`result.exit_code` 在通过时为 0，断言失败时为 1，
环境/基础设施错误时为 2。

`flowwright run` 使用 `run` 块指定的 provider 执行 Flow。它在 artifact root 下写入
`manifest.json`、`trace.jsonl` 和 `outcome.json`。manifest 携带 `flow_hash`（规范化
AST + 引用的 Flow + registry 版本）和 `registry_hash`。Action 证据（截图、census JSON、
图像摘要）落在同一 run 目录。因此一个 outcome 标明了判定所依据的全部内容。

失败的 run 还写入 `failure-bundle.json`（`flowwright.failure-bundle/v1`）。它包含
verdict、`failure_capture`、`soft_failures`、trace 截断元数据和 artifact 文件列表。

Action 用 `ActionContext.record_artifact(name, path, role=..., label=...)` 注册命名证据。
runner 验证文件留在 artifacts 目录内。它记录 size、SHA-256、`role`、`label`、`context`
和 `pointer`。收集的条目写入 `manifest.json` 的 `artifact_index`，并在
`failure-bundle.json` 中重复。`capture_failure` 可返回带相对路径的 `artifacts` 列表。
路径包含检查之后，runner 对这些文件计算哈希并合并到同一索引。

Redaction 和 retention 统一作用于证据、recording、OTel 文档、suite summary、
provider/action log 和 console 读取。结构化映射按敏感键 redact。字符串按文本 pattern
redact。console 在读取时重新 redact 文件。即使旧 run 在策略存在前写入文件，也如此。
artifact 策略位于 workspace 的 `redaction`/`evidence` 块。provider 失败捕获通过
`FailureContext` 接收活动 redactor 和 log 字节限制。

### 清理、失败捕获与生命周期钩子

可运行 Flow 可声明顶层 `finally` step。它们在主序列尝试之后运行，无论通过还是失败。
它们使用相同环境，并在 `provider.close` 之前运行。清理失败记录为
`cleanup_error`/`cleanup_category`。它不替换更早的失败。可复用 Flow 不能声明 `finally`
（`FLOW-036`）。

provider 可实现可选 `capture_failure(session, failure)` 钩子。失败时，runner 在 session
仍打开时调用它（在 `finally` 之前）。runner 记录 `provider.capture_failure` trace 事件。
它将返回的元数据映射作为 `failure_capture` 存入 outcome。钩子错误会被 trace，但不掩盖
Flow 错误。

provider 还可实现可选的 warm-session 生命周期钩子：

- `prepare(session, run)` 在 `open` 之后、第一个 Flow step 之前运行一次。它将接管的或
  warm 的 host 重置到已知起始状态。异常会在任何 step 执行前使 run 失败。
- `session_report(session)` 提供 provider 所有的元数据。例如复用还是启动、
  endpoint/pid、所有权和 keep-alive/idle 信息。runner 将其记录到 `provider.session`
  trace 事件和 context outcome。

未实现这些钩子的 provider 保持原有行为。项目 provider 为自身资源实现这些钩子。
`abort` 停止 owned 进程树或 session。`capture_failure` 将有限证据写入 run artifact
目录并返回元数据。`FailureContext` 携带最后到达的 `pointer`、`context`、`action`、
redacted/受限的 `args` 和 `last_result`。它还携带 error/category、artifact 目录、
redactor 和 log 限制。provider 可捕获实际失败时刻，而不是只捕获失败后状态。mock 或
自定义 provider 可独立实现任一钩子。

### 超时与取消

`run.timeout_s` 限制整个 run。step 的 `timeout_s` 限制该 step 的子树，包括其重试。
有效 deadline 是最早的活动预算。Action 接收：

- `ActionContext.deadline`：单调时间戳。
- `ActionContext.cancel`：`threading.Event`，也暴露为 `cancelled`。
- `remaining_s`。
- `check_active()`。

deadline 到期或 run 取消时，runner 设置 `cancel`。它调用 provider 可选
`abort(session, reason)` 钩子一次，并记录 `provider.abort` trace。它以 `ActionTimeout`
失败：status `error`、退出码 2、category `timeout`，外加一个 `timeout` trace 事件。
provider 的 `abort` 钩子应终止进程或 session。`abort` 抛出的错误会被 trace，但不掩盖
timeout。

活动 deadline 存在时，阻塞 Action 在 daemon worker 上以剩余预算运行。无法观察 `cancel`
或 `check_active()` 的 Action 因此不能拖住 run。超时或取消之后，`finally` 在新的
`cancel` 事件下运行。它有上限为 30 秒的 grace 预算，除非清理 step 声明更短的
`timeout_s`。

### 要求与危险 Action

Flow 可声明 `run.requirements`：小写能力 token 列表，匹配
`^[a-z0-9][a-z0-9._:-]*$`。在 `provider.build` 之前，runner 检查每个名称。它使用
provider 可选 `check_requirement(requirement, run)` 钩子或 provider 的 `capabilities`
集合。`BaseProvider` 满足 `capabilities` 中的名称，拒绝其他名称。每次检查发出
`requirement` trace 事件。未满足的要求在任何 provider 生命周期开始前成为 `environment`
错误（退出码 2）。若 workspace provider 条目声明 `capabilities`，lint 对集合外的要求
报告 `FLOW-037`。

除非 run 传入 `--allow-danger <name>`，否则拒绝 `danger: destructive` Action。
provider 特定的 target、locking 和控制通道规则属于 adapter。

### 多上下文 Flow

Flow 可声明 `run.contexts`：命名上下文的有序映射，例如 `ue`、`web` 或 `files`。
每个上下文携带自己的 `provider`、可选 `target` 和可选 `requirements`。
`run.default_context` 选择默认上下文；否则第一个声明的上下文为默认。`call` step 用
`context` 选择上下文，并回退到默认上下文。旧式 `run.provider`/`run.target` 仍有效，
作为名为 `default` 的隐式上下文。

所有上下文在任何生命周期开始前解析 provider 和 requirements。它们按声明顺序打开，
按相反顺序关闭。多个上下文复用同一 provider 时，每个上下文获得独立 session。同一
provider `run` 块对命名上下文也接收 `context`。

失败时，`capture_failure` 在 `finally` 之前为每个已打开上下文运行。命名证据位于
`artifacts/contexts/<name>/` 下。超时和取消会 abort 每个已打开上下文。对命名上下文，
runner 按 Action 声明的 `providers` 检查 `call` Action。Lint 拒绝未知上下文引用、
无效 target 和 provider 不兼容的 Action（`FLOW-039`）。

## 表达式

`${...}` 插值使用刻意做小的类 CEL 子集。它从不使用 `eval`。它支持：

- `null`、布尔值、数字和字符串。
- 变量、成员访问和索引访问。
- 一元 `not`、`!` 和 `-`。
- 算术 `+ - * / %`。
- 比较 `== != < <= > >= in`。
- 布尔 `&& || and or`。
- 函数 `size`、`contains`、`startsWith`、`endsWith`、`lower`、`upper` 和 `matches`。

整串 `${...}` 保留其值类型。混合字符串把插值片段渲染为文本。未知变量、缺失字段、
类型无效运算符和除零是求值错误。没有三元运算、lambda、自定义函数、方法定义或任意外部
调用面。

Lint 从 Flow `inputs`/`outputs` 和 Action result schema 推断表达式类型。已知类型与期望
位置冲突时，它报告 `FLOW-034`：

| 位置 | 期望类型 |
| --- | --- |
| `if`、`select.where`、`retry.when` | 布尔 |
| `select.from`、`foreach` | 数组 |
| Action 参数 | Action schema 类型 |
| Flow/`call_flow` inputs/outputs | 声明的 schema |
| 断言谓词 `regex` | 字符串 |
| 断言谓词 `in_range` | 数字 |
| 断言顺序比较 | 数字或字符串 |
| 断言 `contains` | 字符串、数组或 map |

未知 schema 和无类型值保持宽松，不做猜测。

## 断言

断言接受 `"soft": true`。失败的 soft 断言记录失败的 `assert` trace 事件，将包含它的
step 标记为失败，并继续执行。runner 将它们收集到 `RunResult.soft_failures`（也在
`outcome.json`/recording 中）。

若无 hard 失败，run 以断言失败结束，并合并所有 soft 消息。后续 hard、cleanup 或 close
失败优先。soft 失败仍保持记录。

## 重试

`retry` 接受：

- `attempts`
- `timeout_s`
- `backoff_ms`
- 可选 `on`：`assertion`/`environment`/`infrastructure` 的非空子集。
- 可选 `when`：`${...}` 布尔表达式，可访问 `error.category`、`error.message`、`attempt`、
  当前 Flow 环境和失败 attempt 的绑定。

`on` 或 `when` 之外的失败立即原样重新抛出。匹配的失败重试，直到 attempts 或 timeout
耗尽。`ActionTimeout` 永不重试，并取消 run。step `timeout_s` 限制整个重试子树，并限制
退避等待。未重试的失败发出 `retry.stop` trace 事件，带原因（`category`、`predicate` 或
`timeout`）。

## Wait

`wait` step 轮询只读/幂等 Action，直到表达式变为 true：

```json
{
  "wait": {
    "call": "app.job_state",
    "args": {"id": "${job}"},
    "bind": "state",
    "until": "${state.done == true}",
    "timeout_s": 30,
    "poll_ms": 250,
    "max_backoff_ms": 2000,
    "jitter": 0.2,
    "clock": "provider",
    "message": "job finishes"
  }
}
```

`wait` 支持固定或指数退避轮询，并带确定性 jitter。它使用 wall-clock 时间或
`provider.clock(session)` 时间。超时是断言失败。`wait` 保留最后一次成功样本绑定，用于
诊断和 `finally`。它记录 `wait.start`、`wait.success` 和 `wait.timeout` trace 事件。

Action 在 `ActionSpec` 和 snapshot 中声明 `idempotent`。当 `retry` 或 `wait` 重复
非幂等 `mutate`/`destructive` Action 时，lint 报告 `FLOW-040`。允许轮询只读外部
Action。可变 Action 必须显式声明幂等。

## Schema 子集

内联 Action args/result、Flow inputs/outputs 和 provider descriptor target/options
schema 由 `schema.py` 中的严格 draft 2020-12 子集验证。该子集接受：

- 元数据：`$schema`、`$id`、`title`、`description`。
- 本地 `$ref`/`$defs`（仅当前文档 JSON Pointer；sibling keyword 仍与 `$ref` 并行生效）。
- `type`、`const`、`enum`、`required`、`properties`、`additionalProperties`。
- `items`（单一 schema，不支持 tuple 数组）、`minItems`/`maxItems`、`uniqueItems`。
- `minLength`/`maxLength`、`pattern`。
- `minimum`/`maximum` 及 exclusive 变体。
- `allOf`/`anyOf`/`oneOf`/`not`，以及 `if`/`then`/`else`。

关键字值形状会被检查：`type` 条目、唯一 `required`、非负边界，以及通过 Python `re`
编译的 `pattern`。JSON Schema `format` 仅作注解，此处不支持。

其他每个关键字会被 `validate_subschema` 拒绝，而不是静默忽略。例如 `format`、
`patternProperties`、`prefixItems`、`contains`、`minProperties`/`maxProperties`、
`dependentRequired`、`unevaluated*` 和远程 ref。格式错误的关键字值也会被拒绝。

Action 作者会尽早遇到此边界。调用 `validate_subschema` 的位置：

- `ActionRegistry.register`
- manifest 加载和 `flowwright snapshot`
- Provider descriptor
- Flow lint

runner 在 provider 生命周期前和 `call_flow` 前重复 Flow input/output 检查。运行时验证
从不猜测不支持的关键字。已发布 schema 仍是标准 JSON Schema 文档，可由完整外部验证器
验证。Flowwright 本身只实现此子集。
