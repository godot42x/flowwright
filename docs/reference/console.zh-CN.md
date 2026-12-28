[English](console.md) | [中文](console.zh-CN.md) · [中文 README](../../README.zh-CN.md)

# Console

本参考说明 `flowwright console` 服务器、API 端点、React 前端、原型编辑器、
Instances 视图和深链接。权威规则见 [invariants.md](../invariants.md)。

## 服务器与前端

`flowwright console` 提供本地单页工作台。它显示 Flow 及静态图、Action 快照、
`artifact_root` 下每次证据运行，以及人工触发的执行视图。运行包含
manifest/outcome、trace 事件、截图和其他文件。

浏览器 UI 是 `web/` 中的 React + TypeScript + Vite 应用。构建输出为
`web/dist/`，Python 服务器在 `/` 和 `/assets/*` 提供它。启动 console 前先构建：

```sh
cd web && npm ci && npm run build
```

Node/npm 只是构建期工具。运行中的 console 既不需要 Node 也不需要 CDN。服务器
只使用标准库；Flow YAML 解码使用 PyYAML。服务器默认绑定 loopback。它拒绝运行
目录外的路径。

Console 进程从不导入项目 provider 模块。它始终是 queue、job、progress 和
cancellation 状态的长期权威。

所有 console JSON 和 text/JSON/JSONL 文件读取都经过工作区 redactor。Console 在
读取时重新脱敏文件，即使旧运行在策略存在之前写入了这些文件。

旧的单文件 `console_assets/app.js` 前端和临时 `/next` 预览路径已移除。`/` 只
提供 React 构建。`/editor` 路由提供独立的原型 `console_assets/editor.*`。

## 工作台模式

工作台有四个顶层模式。Explore 预览 Flow、分组和图。Run 选择和监控批次。
History 显示运行和测试计划结果。Actions 显示 Action registry 快照。

### Explore

Explore 显示 Flow、测试计划、tag 和运行总数。它在选中 Flow 的预览旁显示可过滤
的 TreeView。

测试计划来自工作区声明的 suite，以及工作区根目录和路径下的 `suites/` 目录。
Console 通过 `/api/collections` 发现文件。tag、集合成员、仅可运行、仅选中和文本
过滤器可组合使用。

合集使用紧凑 select，而不是换行的 chip 行。空 tag 组被省略。树行是密集的
单行条目，带小缩进。

分组支持点分隔的 Flow id 命名空间、tag 和合集。含子项或直接 Flow 的组都可折叠。
复选框是三态的。选择父项会选择所有可选后代；祖先显示不确定状态。工具栏操作
可选择显示项、反转显示项或清空。

可复用 Flow 显示在单独的 `Reusable flows (not directly runnable)` 区块。它们
没有运行复选框。它们显示调用者（`Called by: ...`），并且仍可预览。

预览显示 Flow 的自顶向下图、步骤、详情、原始文档、快速批次选择和单 Flow 运行
按钮。图布局使用顺序的 `next`、`branch`、`finally` 和 `call_flow` 边，而不是
根扇出。

每个图节点显示：

- 可读标题：step 描述、断言消息回退或 action。
- 实际调用签名和参数摘要：`action(key=value, ...)`。
- 它的 pointer/bind。预览在 tooltip 中显示全文，并在步骤列表中重复。

命名 context 的 Flow 在预览 badge 和详情中显示 context。图和步骤行标注每个
step 的 context。

### Run

Run 模式有显式选择、实时和完成阶段。人员在同一个过滤树中选择可运行 Flow。人员
检查串行队列，在需要时批准 destructive Action，然后启动一个批次。

运行时，实时视图显示：

- 当前 Flow 及其通过复用 Flow 的调用路径。
- 阶段条，包含 Flow 总耗时、当前阶段耗时和距上次 trace 事件的时间。8 秒没有新
  事件时显示停滞警告。
- 当前 step 的本地化描述、pointer/context/action 和耗时。
- 步骤时间线、每个 Flow 的进度摘要和最近 trace 事件。
- 并行活动 step 和每个 Flow 的批次状态。
- 取消批次的 Stop 控件。

每个 Flow 在服务器托管的 worker 子进程（`python -m flowwright.console.worker`）
中运行。Worker 用 Flowwright runtime 库加载工作区。它通过 stdout JSONL 流式
发送脱敏 trace 事件，并在 `artifact_root` 下写入正常证据。

服务器消费这些消息来构建每个条目的进度快照。Pointer 根据工作区 Flow 元数据
解析。这包括 `call_flow` 发出的 `/flows/<id>/steps/...` pointer。快照通过
`GET /api/executions` 和 `GET /api/executions/<id>` 提供。取消会终止 worker
进程树。

`POST /api/executions` 接收含 `flows` 和可选 `approvals` 的 JSON body。它根据
工作区 inventory 校验，并且只允许一个活动批次。
`POST /api/executions/<id>/cancel` 停止运行中的子进程并取消待处理条目。

### Instances

Instances 视图（`?view=instances`）显示各工作区 provider 的已注册和已发现主机。
`GET /api/instances` 合并 HostManager 文件 registry 和 provider 快照。Registry
包含陈旧记录和 owner 元数据，但从不包含 lease token。

Provider 快照来自加载工作区 provider 的子进程
（`python -m flowwright.console.instance_worker`）。Console 进程本身从不导入项目代码。

工作区 provider 可实现可选钩子：

- `instances_snapshot()`
- `instances_start(*, key=None, spec=None)`
- `instances_stop(key, *, force=False)`
- `instances_sweep()`

视图通过 `POST /api/instances/start`、`POST /api/instances/stop` 和
`POST /api/instances/sweep` 暴露启动/预热、接管已发现外部实例、停止/分离和清扫
空闲控件。请求使用 JSON body，并且仅限 loopback。`HostBusyError` 和
`HostConflictError` 返回 409。

外部实例只分离。Owned 停止经过 `HostDriver.pre_stop`。Console provider 操作
必须保留这些所有权规则。`GET/POST /api/instances*` 是唯一的实例 API；
`/api/hosts` 已移除。捆绑的 Unreal adapter 为 UE Editor 主机实现这些钩子。
浏览器/打包游戏 provider 可用相同契约和 `HostDriver` 自愿接入。

Lease owner 标签包含来源、PID 和 Flow 身份。例如：
`console:pid=4321:job=<job_id>:flow=2/5:<flow_id>`。Lease 按 Flow 划分。UI 显示
当前 worker PID、批次 job id、队列位置和 Flow id。标签构造和解析使用
`format_lease_owner` 和 `parse_lease_owner`；绝不暴露 lease token。

### History

History 在独立 tab 中呈现 Runs、Test plan results 和 Cleanup。它有详情页和
比较页。

Cleanup 调用 `GET /api/history` 和 `POST /api/history/prune`。Prune JSON body
包含 `older_than_days`、`keep`、可选 `kinds` 和 `dry_run`。Cleanup 预览
`artifact_root` 下匹配的 run 和 suite 结果目录。它只在确认后删除它们。
`flowwright prune` 用 `--older-than-days`、`--keep`、`--kind` 和 `--dry-run`
暴露相同逻辑。

### Actions

Actions 按 Action 命名空间把 registry 分为可折叠组。组默认折叠。搜索覆盖名称、
描述、参数、effects 和 providers。视图有全部展开/折叠控件。紧凑卡片显示每个
Action 的描述。多家族命名空间（例如 `rpg`）也提供可折叠子组。

顶栏 Edit 链接打开独立的 `/editor` 原型。主 console 没有嵌入式内联 Flow 编辑。

## 运行详情

运行详情显示 Screenshots 面板。面板从 manifest 截图/图像 artifact 分组，每项
包含 pointer、step id、context 和 label。面板回退到未索引的图像文件。

命名 context 时，详情显示每个 context 的结果行。行包含 provider、close、
failure capture 和证据路径。Trace 事件表有 context 列。

当录制存于运行目录中，或由 manifest 指向工作区内部时，详情提供该录制。详情
提供来自 OTel JSON artifact 或从 trace 派生的 OTel span。
`/api/runs/<name>/otel` 返回完整文档和结构校验问题。

Suite 结果目录（`/api/test-plans`、`/api/test-plans/<name>`）有自己的表格。
嵌套的 suite cell 运行可按目录名打开。

两个运行可通过 `/api/runs/compare?left=NAME&right=NAME` 或运行页的比较控件比较。
比较显示结果、flow/registry hash、trace 类型事件计数、首个规范化事件差异
（忽略时间戳）以及 artifact 文件集/大小变化。

## 深链接与设置

深链接直接打开指定视图：

- `?flow=ID`
- `?run=NAME`
- `?view=actions`
- `?view=instances`
- `?view=history&tab=cleanup`
- `?plan=ID`
- `?view=compare&left=NAME&right=NAME`

顶栏有主题按钮和语言按钮。主题按钮循环 System → Light → Dark。设置持久化在
`flowwright.console.theme`；System 跟随操作系统配色。语言按钮切换 English/中文。
设置持久化在 `flowwright.console.lang`，默认使用浏览器语言。

主题颜色是 `:root`/`:root[data-theme="light"]` 上的 CSS 变量。React 组件通过
`web/src/i18n/zh.ts` 中的共享 `ZH` 字典翻译。切换语言会重新渲染当前视图和历史
详情。

## 变更端点的安全要求

变更端点要求：

- Loopback 客户端。
- `Content-Type: application/json`。
- 有界 JSON body。
- 显式 destructive 批准。

没有 `artifact_root` 时无法执行。

## 静态工具

`flowwright catalog` 从相同工作区根目录派生覆盖率、可达性和 danger 闭包。
`flowwright catalog --graph FLOW` 发出顺序执行边（`next`、`branch`、`finally`、`call_flow`）
和与 runner trace 匹配的 step pointer（`/steps/0`、`/steps/3/then/0`、
`/steps/4/parallel/branches/0/0`）。静态工具从不导入项目代码。
