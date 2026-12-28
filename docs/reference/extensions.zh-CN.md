# Extension 参考

[English](extensions.md) | [中文](extensions.zh-CN.md) · [中文 README](../../README.zh-CN.md)

本文件说明 contrib Provider、contrib Action 和外部 Extension 包。Workspace 文档和 Workspace 命令见 [workspace.zh-CN.md](workspace.zh-CN.md)。

## contrib Provider 和 Action

Flowwright core 只在 `flowwright.contrib` 下提供 stdlib 通用适配器。Core 提供本地 process Provider，以及 Flow 级的 file、process、http、time、log 和 image Action。第三方 driver bridge 位于独立的 `flowwright-extensions` 包。Core 不导入也不注册它们。

### Process Provider

Provider `process` 使用 module `flowwright.contrib.process_provider` 和 descriptor `flowwright/contrib/process.provider.json`。

Target 要求 `command`。`command` 是字符串或字符串列表。可选 target 字段是 `args`、`cwd`、`env` 和 `stop_grace_s`。

Provider 以 `stdin=DEVNULL` 启动一个进程。它把合并的 stdout 和 stderr 捕获到临时日志。它提供 wait、signal 和 log 辅助方法。它在 `close` 或 `abort` 时停止进程组。`capture_failure` 写入脱敏且截断的 `failure.log` 摘录。

### Action 注册表

Action 注册表 `flowwright.contrib.registry` 使用 factory `create_registry`，版本为 `flowwright-contrib-5`。它只注册以下通用 Action：

- `file.*`：`file.exists`（report）、`file.read_text`、`file.read_json`、`file.write_text`（guarded）、`file.glob` 和 `file.assert_contains`。相对路径从进程工作目录解析。`heatmap` 输出写到 artifacts 下。
- `process.*`：`process.exit_code`、`process.wait`（有界超时，支持 cancel/deadline）、`process.signal`、`process.log_text` 和 `process.log_contains`（字面量或 regex，可选 wait）。
- `http.*`：通过 `urllib` 实现 `http.request` 和 `http.assert_status`。它们返回状态、小写 header、文本 body 和解析后的 JSON。除非断言，4xx 和 5xx 响应作为结果返回。
- `time.*`：`time.sleep`（支持 cancel/deadline 的协作式等待）和 `time.now`。
- `log.*`：针对文本文件的 `log.count`、`log.tail` 和 `log.assert_contains`。
- `image.assert_baseline`：stdlib PNG 比较，支持 8-bit、非隔行 grayscale、RGB 或 RGBA PNG。它使用 `max_ratio` 和 `max_delta` 预算，默认精确匹配。它支持在 run artifacts 下输出可选 `heatmap`。

无需导入项目代码即可在 Workspace 中使用它们：

```json
{
  "actions": [{
    "manifest": "flowwright.actions.json",
    "module": "flowwright.contrib.registry",
    "factory": "create_registry"
  }],
  "providers": [{
    "id": "process",
    "descriptor": "path/to/process.provider.json",
    "module": "flowwright.contrib.process_provider",
    "factory": "create_provider"
  }]
}
```

生成 Action manifest：

```bash
flowwright snapshot --workspace path/to/flowwright.workspace.json \
  --source flowwright.contrib.registry --out flowwright.actions.json
```

把随包发布的 process descriptor 复制到 Workspace 旁边。也可以把 `descriptor` 指向包内文件。

## 外部 Extension 包

Driver 专属 bridge 属于 `extensions/` 中的可选 `flowwright-extensions` 包。它位于核心 `flowwright` wheel、默认 Action 注册表和核心依赖文档之外。Core 只定义 Provider/Action 契约和静态 Extension manifest。Workspace 选择要收集的 Extension。

源码 checkout 中的默认 Extension 目录是仓库 `extensions/` 目录。Workspace 也可以显式指定 Extension descriptor 收集规则和路径。

随包发布的内容：

- `flowwright_extensions.browser`：Playwright `browser` Provider 和 `browser.*` Action。依赖：可选 `playwright`。
- `flowwright_extensions.cua`：TryCua `cua-driver` `cua` Provider 和 `cua.*` Action。依赖：外部 CLI，无 Python 依赖。
- `browser.extension.json` 和 `cua.extension.json` manifest，Provider descriptor（`browser.provider.json` 和 `cua.provider.json`），以及生成的 Action snapshot（`browser.actions.json` 和 `cua.actions.json`）。
- `flowwright-extensions` distribution 及其 `playwright` extra 的 `pyproject.toml`，以及自带的测试和 wheel 检查。

### Workspace 中的 Extension 收集

要启用，向 `flowwright.workspace.json` 添加 `extensions` 块。省略该块时 Workspace 不变。

```json
"extensions": {
  "paths": ["extensions"],
  "include": ["**/*.extension.json"],
  "exclude": []
}
```

所有键都可选。

- `paths` 条目相对 Workspace 文件解析。也可以使用绝对路径。条目可以是目录或直接的 Extension manifest 文件。
- 省略 `paths` 时，收集使用默认的包邻接目录 `<flowwright-root>/extensions`。在源码 checkout 中，这是仓库 `extensions/` 目录。已安装 core 回退到已安装的 `flowwright_extensions` 包目录。
- 目录条目使用 `include` glob 模式。默认值：`["*.extension.json", "**/*.extension.json"]`。
- 文件相对目录的路径匹配 `exclude` 模式时，收集跳过该文件。
- `paths: []` 显式禁用 Extension 收集。
- 缺少路径是配置错误。
- 目录未匹配任何 Extension descriptor 是配置错误。

每个 Extension manifest 使用 `flowwright.extension/v1`。JSON Schema 位于 `schemas/extension.schema.json`。

| 字段 | 规则 |
| --- | --- |
| `id` | 在收集的 manifest 中唯一。 |
| `root` | 可选 import root，相对 manifest 目录。默认：`.`。 |
| `providers` | Workspace 形状的条目。`descriptor` 路径相对 manifest 目录解析。 |
| `actions` | Workspace 形状的条目。`manifest` 路径相对 manifest 目录解析。 |

Extension manifest 接受可选的 `api_version` 和 `min_api_version` 字段。省略字段仍兼容旧适配器。加载器用 `ConfigurationError` 拒绝不兼容声明。见 [API 版本策略](../api-version-policy.md)。

Extension 收集会校验 manifest。它把每个 `root` 加入 import path，并解析条目。它把 Provider、descriptor、Action manifest 和 Action 源合并到 Workspace。重复的 Provider id 和 Action 名会失败。收集会把 Extension Action 源纳入 `flowwright snapshot` 和 `load_action_sources`。Lint 只读取静态 manifest。Flowwright 只在运行或生成 Workspace snapshot 时导入 Provider 和 Action 代码。

Manifest 示例：

```json
{
  "schema": "flowwright.extension/v1",
  "id": "browser",
  "title": "Playwright browser bridge",
  "root": "../..",
  "providers": [{
    "id": "browser",
    "descriptor": "browser.provider.json",
    "module": "flowwright_extensions.browser.browser_provider",
    "factory": "create_provider"
  }],
  "actions": [{
    "manifest": "browser.actions.json",
    "module": "flowwright_extensions.browser.browser_actions",
    "factory": "create_registry"
  }]
}
```

Workspace 使用 Extension 包时，从 checkout 安装它：

```bash
python -m pip install "./extensions[playwright]"
python -m playwright install chromium
```

核心发行版不声明 Playwright extra。它的 wheel 不包含 browser 或 CUA descriptor，也不包含 Action manifest。

## Playwright browser Extension

Provider `flowwright_extensions.browser.browser_provider` 使用 descriptor `extensions/flowwright_extensions/browser/browser.provider.json`。它需要 Extension 包的 `playwright` extra。

Target 字段：

| 字段 | 规则 |
| --- | --- |
| `base_url` | `browser.goto` 的相对 URL base。 |
| `browser` | `chromium`、`firefox` 或 `webkit`。默认：`chromium`。 |
| `channel` | 可选浏览器 channel。 |
| `headless` | 默认：`true`。 |
| `executable_path` | 可选可执行文件路径。 |
| `args` | 可选启动参数。 |
| `viewport` | 可选 `width` 和 `height`。 |
| `timeout_s` | Action 等待超时。默认：30s。 |
| `startup_timeout_s` | 可选启动超时。 |
| `connect_over_cdp` | 连接到已有 Chromium 调试端点。示例：Tauri、Electron、WebView2 或 Chrome。 |
| `existing_page` | 默认：`true`。CDP 时连接到第一个已有 page。`false` 创建新 context 和 page。 |

启动新 browser，或设置 `connect_over_cdp`。启动时，Provider 拥有其 Playwright context。CDP attach 保持已连接 page 打开，只在 close 时断开。

所有 Playwright sync API 调用在一个 actor worker 线程上运行。并行 Flow branch 通过该线程串行化。Action deadline 和取消变成 Playwright timeout。Playwright wait timeout 抛出 `AssertionFailure`，按断言可重试。缺少 extra、缺少 browser 或 crash 是 `environment` 错误。

`abort` 关闭拥有的 browser 或 page。`capture_failure` 在 run artifacts 下写入 `failure.png` 和脱敏、有界的 `failure.json`。JSON 包含 URL 或 title、page 错误和 console tail。Action 只返回 JSON，绝不暴露 Playwright handle 对象。`replay` 提供录制答案，不启动 browser。

Action 使用 `browser.*` 前缀。每个 locator Action 只接受一种 target 类型：

- `selector`。
- `role`，可选 `name` 和 `exact`。
- `label`，可选 `exact`。
- `text`，可选 `exact`。
- `test_id`。

Action 列表：

- `browser.goto`（`url`，`wait_until`：`load`、`domcontentloaded`、`networkidle` 或 `commit`）和 `browser.page_info`。
- `browser.wait_for`（`state`：`attached`、`detached`、`visible` 或 `hidden`）、`browser.click`（`button`、`click_count`）、`browser.fill`、`browser.press`（page 或 target）、`browser.hover` 和 `browser.select_option`。
- `browser.text`（`trim`）、`browser.attribute`（`attribute`）和 `browser.count`。
- `browser.screenshot`（`path` 相对 artifacts，`full_page`）、`browser.console`（`level`、`limit`）和 `browser.assert_clean`（`max_console_errors`、`max_page_errors`；写入 `browser-console.log`）。

Extension manifest 注册 `browser` Provider 和 `browser.*` Action 源。默认 checkout 目录使用 `"extensions": {}`，也可以设置显式 `extensions.paths` 条目。把 Extension Action snapshot 提交为 `browser.actions.json`，并对注册表检查它。

模型驱动的 CUA 或 computer-use agent loop 不是 Provider 依赖。它们的非确定性决策不适合 gate。已提交 Flow 使用确定性的 `browser.*`、`cua.*` 或应用专属 white-box Action。`browser` 覆盖 web 和通过 CDP 暴露的 WebView 表面。它不替换应用专属 Provider。

## cua-driver desktop Extension

Provider `flowwright_extensions.cua.cua_provider` 使用 descriptor `extensions/flowwright_extensions/cua/cua.provider.json`。它通过外部 TryCua `cua-driver` CLI 及其 MCP JSON-RPC tool server 驱动桌面应用。它没有 Python 包依赖。

可执行文件解析顺序：

1. `run.target.command`，字符串或字符串列表。
2. `FLOWWRIGHT_CUA_COMMAND`。
3. `PATH` 上的 `cua-driver`。
4. `~/.local/bin/cua-driver`；Windows 上为 `cua-driver.exe`。

缺少可执行文件是 `environment` 错误。

Target 字段：

| 字段 | 规则 |
| --- | --- |
| `command` | 可选命令覆盖。字符串或字符串列表。 |
| `env` | daemon 和 MCP 进程的额外环境变量。 |
| `socket` | 显式 daemon socket 或 named-pipe endpoint。 |
| `start_daemon` | 默认：`true`。 |
| `permissions_gate` | 默认：`false`。 |
| `session` | 稳定的公共 session label。省略时 Flowwright 生成 `flowwright-...` id。 |
| `pid` | 默认进程。 |
| `window_id` | 默认窗口。 |
| `timeout_s` | 每个 Action 的预算。默认：30s。 |
| `startup_timeout_s` | daemon、MCP 初始化和 `start_session` 的默认超时为 15s。 |

默认情况下，session 拥有私有 daemon。daemon 使用 session 临时目录下的专用 socket 或 pipe。`cua-driver serve --socket ... --no-permissions-gate` 启动它。`cua-driver mcp --socket ...` 连接到它。`close` 结束 session、关闭 MCP 进程并停止拥有的 daemon。私有 endpoint 让 session 与用户 daemon 隔离。它也避开 cua-driver 的 permission gate UI。只有明确需要该 gate 时才设置 `permissions_gate: true`。

显式设置 `socket` 和 `start_daemon: false` 时，Provider 连接到正在运行的 daemon。省略 `socket` 时使用默认 cua-driver endpoint。没有 daemon 运行时，Provider 以 `environment` 错误失败。Provider 绝不停止外部 daemon。OS 权限仍遵循调用者的 macOS TCC 归属。只读检查使用 `cua.check_permissions` 和 `prompt: false`。

每个 Provider session 维护一个持久、串行化的 `cua-driver mcp` 子进程。子进程在 stdout 和 stdin 上使用换行分隔的 JSON-RPC：`initialize`、`notifications/initialized` 和 `tools/call`。stderr 捕获到 session 日志。并行 Flow Action 在一个 session lock 后排队。Flowwright 只向输入 schema 接受 `session` 的 tool 自动发送 session label。

Action deadline、取消和 Provider `abort` 终止 MCP 进程树。这包括进行中 tool 调用的子进程。下一个正常 Action 报告 session 不可用。`capture_failure` 和 `close` 可以启动新的 MCP 进程，以恢复 Evidence 并结束 daemon session。

每个 Action 的 `pid` 和 `window_id` 覆盖在同一个 Flow 内切换进程和窗口。更改 `pid` 但不指定 `window_id` 会丢弃默认窗口。桌面输入坐标 Action 接受 `scope: desktop`，不需要 `pid`、`window_id` 或 element targeting。这些 Action 是 `cua.click`、`cua.drag`、`cua.type_text`、`cua.press_key`、`cua.hotkey` 和 `cua.scroll`。

`cua.state` 调用 `get_window_state` 并返回结构化结果。结果包含 `snapshot_id`、`elements` 和 `tree_markdown`。它按 `(pid, window_id)` 缓存 `snapshot_id`。后续 `element_index` Action 自动注入它。显式 `snapshot_id` 和 `element_token` 仍可使用。失败的 state 调用会清除缓存的 snapshot。

Action 使用 `cua.*` 前缀。所有 Action 返回 cua-driver tool 的结构化 JSON 结果。

- 检查和 session tool：`cua.health_report`、`cua.check_permissions`、`cua.list_apps`、`cua.list_windows`、`cua.accessibility_tree`、`cua.screen_size`、`cua.desktop_state`（把 screenshot 写到 artifacts 下的 `path` 或 `cua-<step>.png`）、`cua.clipboard_read` 和 `cua.clipboard_write`（`text`、`image_path` 或 `file_path` 三选一）。
- 窗口和应用管理：`cua.launch_app`（`bundle_id` 或 `name`，可选 `urls`、`additional_arguments`、`creates_new_application_instance`、`webkit_inspector_port`）、`cua.kill_app`（danger `destructive`；Flow 需要 `--allow-danger`）、`cua.bring_to_front`、`cua.set_window_frame`、`cua.invoke_menu`（`path` 列表）和 `cua.move_cursor`。
- 状态和校验：`cua.state`（`query`、`max_elements`、`max_depth`，可选 `screenshot` 和 `path`）和 `cua.wait`（`verify_state` 带 1–8 个 `expect` 谓词，`timeout_ms` 0–10000，`stable_samples` 1–5，可选 `screenshot` 和 `path`；除 `satisfied` 外的任何状态都抛出 `AssertionFailure`）。
- 输入：`cua.click`（`element_index`、`element_token` 或 `snapshot_id`；或 `x` 和 `y`；另有 `button`、`count`、`modifier`、`action`、`delivery_mode`、`from_zoom`、`scope`）、`cua.double_click`、`cua.right_click`、`cua.drag`、`cua.type_text`、`cua.press_key`、`cua.hotkey`、`cua.set_value` 和 `cua.scroll`。

`get_window_state` 和 `get_desktop_state` 的 screenshot 使用 cua-driver 的 `screenshot_out_file`。对于 `verify_state`，driver 把 MCP image content block 提取到请求的 artifact 路径。两条路径都校验 PNG。它们附加 `screenshot` 对象，包含 path、dimensions、scale 和 MIME type。输入 Action 具有 `external` effect。运行时没有 model 或 agent loop。已提交 Flow 使用确定性的 `cua.*` Action。可以把它们记录、重放并收集为普通 Flowwright Evidence。

Tool 级 `isError` 结果保持 MCP 连接存活。它们映射到 Flowwright 类别：

| 条件 | 类别 |
| --- | --- |
| 错误码包含 `not_found`、`stale`、`mismatch` 或 `unsatisfied`。示例：`window_id_not_found`、`stale_snapshot`。 | `assertion` |
| `invalid_*`、`missing_field`、`unknown_field` 或 unknown-tool 错误。 | `infrastructure` |
| 嵌套拒绝，例如 `protected_resource_scope_invalid`，以及其他 tool 或权限失败。 | `environment` |
| JSON-RPC 错误或格式错误的 MCP 输出。 | `infrastructure` |
| 终止或崩溃的 MCP 进程，以及缺失或不可读的 screenshot。 | `environment` |

`capture_failure` 写入脱敏、有界的 `failure.json` 和 `failure.png`。它使用最后的 `pid` 和 `window_id` 状态，或回退到 `get_accessibility_tree`。即使 abort 触发新的 MCP 连接，它也写入 Evidence。

Extension manifest 注册 `cua` Provider 和 `cua.*` Action 源。使用 `"extensions": {}` 或显式 `extensions.paths` 条目。对注册表检查已提交的 `cua.actions.json` snapshot。模型或 agent loop 留在运行时之外。已提交 Flow 使用确定性的 `cua.*` Action。可以把它们记录、重放并收集为普通 Flowwright Evidence。
