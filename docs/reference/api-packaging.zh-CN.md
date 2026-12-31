[English](api-packaging.md) | [中文](api-packaging.zh-CN.md) · [中文 README](../../README.zh-CN.md)

# 适配器 API 与打包参考

本文涵盖适配器 API 契约、仓库布局、跨平台规则、打包、安装和验证门禁。

## 适配器 API 契约

`flowwright.API_VERSION`（`flowwright.api.API_VERSION`）当前为 `"6"`。它为项目适配器、外部扩展包和嵌入式项目运行器定义稳定的 Python API 版本。`flowwright.PUBLIC_MODULES` 和 `flowwright.PUBLIC_SYMBOLS` 是机器可读契约。`tests/test_public_api.py` 冻结这些定义，并验证每个声明符号均可导入。修改此 API 时同步更新 API 版本和契约测试。列表之外的模块属于实现细节。

参见 [API 版本与配置面策略](../api-version-policy.md)。增量公开变更保持 `flowwright.API_VERSION`。破坏性变更提升该版本号。

适配器在 provider descriptor 和 extension manifest 中声明兼容性。两个字段均可选，值为点分整数：

- `api_version`：目标 API 版本上限。
- `min_api_version`：支持的最旧 API 版本。

| 声明 | 接受的 API 版本 |
|---|---|
| 两者均省略 | 旧适配器可在任意 API 构建上继续工作 |
| 仅 `api_version` | 精确匹配 `api_version` |
| 仅 `min_api_version` | `min_api_version` 及所有更新版本 |
| 两者均声明 | 闭区间 `[min_api_version, api_version]` |

工作区加载遇到不兼容的 descriptor 或 extension 时抛出 `ConfigurationError`。错误信息包含文件、适配器 id 以及 required/current 版本。`flowwright.api.check_api_compatibility(api_version, min_api_version)` 为适配器测试提供同一检查。Flowwright API 版本提升必须伴随公开模块或符号变更。内置 browser/CUA 扩展 manifest 声明当前 API。

依赖已变更公开 API 时，更新适配器声明。不要绕过兼容性或配置错误。缺少 `run.provider` 时，除非 suite `defaults.provider` 提供，否则报错。未知 context、provider 不兼容的 Action、无效 target 和必需 capability 不匹配都是 lint/运行时错误。修复工作区、Flow 或适配器 descriptor。

静态工具（`lint`、`catalog`、`coverage`、`graph`、console）从不导入项目代码。它们只读取 `actions.json` 快照和工作区元数据。用 `snapshot` 重新生成快照；不要手工编辑 `actions.json`。Action 的 `args`/`result` schema 必须与运行时行为一致。

| 分组 | 公开模块与关键符号 |
|---|---|
| API 兼容性 | `flowwright.api.check_api_compatibility`, `flowwright.API_VERSION` |
| 执行入口 | `flowwright.cli.main`, `flowwright.cli.execute_suite`, `flowwright.suite.Suite`, `SuiteCase`, `load_suite`, `resolve_suite`, `expand`, `effective_flow`, `merge_inputs`, `modifier_for`, `suite_environment` |
| Action/provider 编写 | `flowwright.actions`（`ActionContext`, `ActionRegistry`, `ActionSpec`）, `flowwright.provider`（`Provider`, `BaseProvider`, `CloseOutcome`, `FailureContext`）, `flowwright.errors`, `flowwright.sdk`（`ProviderConformanceMixin`, `check_provider_contract`）, `flowwright.trace` |
| 工作区与静态工具 | `flowwright.workspace`（`Workspace`, `ActionCatalog`, `load_workspace`, `load_localization_policy`, `load_provider`, `load_action_registry`, `load_action_sources`, `DEFAULT_EXTENSION_ROOT`）, `flowwright.source`, `flowwright.fmt`, `flowwright.lint`, `flowwright.localization`（`LocalizationPolicy`, `localization_report`, `flow_localization_findings`）, `flowwright.hooks`, `flowwright.schema`, `flowwright.coverage` |
| 托管实例 | `flowwright.hosting`（`HostManager`, `HostLease`, `HostDriver`, `HostRecord`, `HostEndpoint`, `HostDiscovery`, `HostError`, `HostBusyError`, `HostConflictError`, `host_registry_directory`, `format_lease_owner`, `parse_lease_owner`, 所有权/范围常量, `HOSTS_SCHEMA`） |
| 运行时与证据辅助 | `flowwright.runner.FlowRunner`, `flowwright.fake`, `flowwright.artifacts`, `flowwright.redaction`, `flowwright.process_control`（`terminate_process_id`, 进程组辅助函数）, `flowwright.image`, `flowwright.web_driver` |

## 布局

```text
AGENTS.md         简明 agent 不变量、命令与陷阱
docs/             agent-quickstart.md 任务配方与设置指南
flowwright/
  cli.py          fmt / lint / snapshot / catalog / run / replay / suite / report /
                  adapter-template / otel-check / prune / console
  console/        HTTP 路由、工作区/历史查询、托管执行与实例 worker、registry/instance 服务
                  （provider hook 留在工作区 provider 中，console 进程从不导入）
  console_assets/ editor.html, editor.js, editor.css（仅原型编辑器；无外部资源）
  recording.py    Action 流录制器、无引擎回放器、结果检查
  faults.py       确定性的逐 Action 故障注册表
  suite.py        suite/test-plan 加载器、axes、选择/过滤、defaults/env、修饰符
  otel.py         OTLP/JSON 导出器与结构验证器
  source.py       Flow 源发现与严格 JSON/YAML 解码
  fmt.py          与 lint 格式检查共享的规范 JSON/YAML 序列化器
  lint.py         schema、步骤结构、绑定、Action 引用、调用图
  localization.py workspace 必需 locale 策略和本地化报告
  hooks.py        基于 git index 的通用暂存 Flow 描述提交钩子
  expr.py         ${...} 提取与 CEL 子集根标识符
  eval.py         CEL 子集求值与插值
  schema.py       schema 加载器与严格 draft 2020-12 子集验证器
  workspace.py    工作区 + Action manifest 快照
  actions.py      Action 注册表、context 与运行时 args/result 检查
  process_control.py  跨平台进程组、信号与进程树终止
  provider.py     provider 生命周期协议与 CloseOutcome
  hosting.py      跨进程 host 注册表、指纹、租约与空闲清理
  runner.py       FlowRunner：Step AST、assert、retry、parallel、call_flow
  trace.py        内存 trace 事件
  fake.py         FakeProvider 与 FakeActionRegistry 测试替身
  catalog.py      清单、覆盖率、可达性、danger 闭包、静态图
  evidence.py     规范 flow/registry 哈希与 manifest/trace/outcome 写入器
  redaction.py    所有产物使用的结构化/文本凭证脱敏策略
  artifacts.py    证据保留/截断策略与 UTF-8 文本截断
  history.py      产物结果扫描与安全的 run/suite 清理
  reports.py      JUnit XML、Markdown、HTML 与 GitHub annotation 渲染器
  descriptor.py   provider descriptor 加载器与 target/options schema 验证
  sdk.py          适配器契约检查、一致性 mixin 与模板脚手架
  ir.py           规范 Step IR：节点类型、稳定 id 与输出映射
  image.py        stdlib PNG 读取器、亮度统计与截图差异
  web_driver.py   stdlib Chrome DevTools 驱动、profile、指标与清理
  contrib/        进程 provider + file/process/http/time/log/image 通用 Action
  schemas/        flow、actions、workspace、provider、extension、recording 与 suite schema
web/              React + TypeScript + Vite Console 源码（构建输出 web/dist，运行时不需 Node）
tests/            unittest 套件与 fixture
scripts/          check_boundary.py、check_portability.py、check_wheel.py、check_release.py 门禁
.github/          CI 工作流（Ubuntu/Windows/macOS，Python 3.12/3.13，可选 Playwright 任务）
extensions/       独立的 flowwright-extensions 包（Playwright browser + cua-driver 桥接）
  flowwright_extensions/  browser/、cua/、manifest 与 Action 快照 JSON 文件
  tests/          扩展工作区收集、browser 与 cua 测试
  scripts/        扩展 wheel 检查
```

核心包只有一个必需的第三方依赖：PyYAML。PyYAML 用于解码 YAML Flow 源。Playwright 是独立 `flowwright-extensions` 包的可选 extra。Flowwright 核心不需要 Playwright。`schema.py` 只实现内置 schema 使用的 draft 2020-12 关键字。schema 本身仍是标准 JSON Schema。有完整实现时可用它验证。

## 跨平台与稳定性

核心代码在测试中使用 `pathlib` 和 `sys.executable`。它不使用 POSIX shell。

`flowwright/process_control.py` 负责子进程组和进程树终止。POSIX 启动新 session。它向进程组发送 SIGTERM，再发送 SIGKILL。Windows 使用 `CREATE_NEW_PROCESS_GROUP` 和 `taskkill /PID ... /T`。需要时发送 `/F`。它提供 `terminate()` 回退。`web_driver`、contrib process provider、外部 CUA extension 和下游 GUI/Web provider 共用这些辅助函数。

`scripts/check_portability.py` 拒绝 `process_control.py` 之外的原始 `start_new_session`、`creationflags`、`os.killpg`、`CREATE_NEW_PROCESS_GROUP` 和 `taskkill`。检查覆盖核心与 extensions 包。`scripts/check_boundary.py` 将核心导入限制为标准库、PyYAML 和 `flowwright`。两个门禁都自带 mutation `--self-test`。

`scripts/check_portability.py` 还检查 `tests/` 是否写入逃逸临时/artifacts 目录的路径。例如 root-absolute 或 parent-traversed 路径。负向逃逸测试必须返回外部路径且不写入该路径。否则测试依赖 OS 写权限，只在 POSIX CI 失败。

已在 darwin/arm64 验证：371 个核心测试和 57 个扩展测试分别运行约 11 秒和 5 秒。无 Playwright 或 `cua-driver` 时跳过两个可选 live 测试。只读 live smoke（check-permissions/list-apps/list-windows/screen-size）针对本地 cua-driver 0.21.0 运行。它使用私有 daemon socket，结束时未留下 daemon。非 live 套件在连续运行中保持可重复。打包后的 CI 工作流在托管 runner 上覆盖 Linux、Windows 和 macOS 分支。

`tests/test_stability.py` 守护重复运行 trace 确定性、400 步 Flow 规模运行和并行 session 清理。真实应用稳定性仍依赖 `flowwright suite --repeat`、replay 和 smoke Flow 条目。

## 打包与安装

本仓库包含独立的 `flowwright` 核心包和 `extensions/` 下的独立 `flowwright-extensions` 包。`pyproject.toml` 静态声明核心版本。打包测试对照 `flowwright/__init__.py` 检查该版本。wheel 以 package data 包含 schema、editor prototype 资源和 contrib process descriptor。`flowwright` console script 分派到 `flowwright.cli:main`。`python -m flowwright` 等价。支持的 Python 版本为 3.12–3.13。唯一运行时依赖是 PyYAML。发布历史见 [CHANGELOG.md](../../CHANGELOG.md) 和 [0.4.2 发布说明](../release-notes-0.4.2.md)。

React Console 前端是 `web/` 下的源码树构建。`npm ci && npm run build` 生成 `web/dist/`。Node/npm 仅用于该构建和开发。`npm run dev` 将 `/api` 代理到 `FLOWWRIGHT_CONSOLE_URL`（默认 `http://127.0.0.1:25331`）。启动 console 或运行 Console 测试前，先构建 `web/dist/`。

```bash
uv build --wheel --out-dir dist
uv build --wheel --out-dir dist extensions
flowwright --version
python scripts/check_wheel.py dist
python extensions/scripts/check_wheel.py dist
```

`scripts/check_wheel.py` 检查 wheel 内容和入口点。它将 wheel 安装到临时虚拟环境。它运行 console script 和模块入口点。它从安装副本加载每个 schema 和打包资源。`python -m unittest discover -s tests -t .` 在设置 `PYTHONPATH=.` 或从包根目录调用时运行相同测试。

`scripts/check_external_project.py dist` 是仅 wheel 的集成门禁。它将两个构建好的 wheel 安装到干净临时 venv，不使用源码树导入。它从 `adapter-template` 创建全新的外部项目。它运行 lint → snapshot check → run → suite → report。`scripts/check_release.py --dist dist` 运行两个 wheel 检查加上该门禁。CI 在构建 wheel 后调用它。

项目专属适配器和 Flow 位于本包之外。每个项目在工作区和 Flow 定义旁维护自己的适配器指南。

## 验证与发布门禁

从仓库根目录（或已安装 wheel）运行：

```bash
cd web && npm ci && npm run build && cd ..
python scripts/check_release.py
# build both wheels into dist/, then include install checks:
python scripts/check_release.py --dist dist
```

`scripts/check_release.py` 先构建 React Console 前端。`web/node_modules` 缺失时，它运行 `npm ci`，然后运行 `npm run build`。它运行 boundary/portability 门禁及其 mutation self-test、核心和扩展单元测试，把两个 wheel 构建到临时目录，再运行两个 wheel 检查和外部项目门禁。当 `--dist DIR` 指定已有两个 wheel 的目录时，它直接检查这些 wheel。

有 npm 时，真实浏览器 smoke 测试在 `ConsoleBrowserSmokeTests.setUpClass` 中也运行 `npm run build`。核心测试包含 `tests/test_console_browser.py` 中的真实无头浏览器 console smoke 测试。它们覆盖 Explore/History/Actions/Cleanup 深链。它们从本地或通过 `FLOWWRIGHT_BROWSER` 发现 Chrome/Chromium/Edge。无浏览器安装时跳过。

仍可单独运行以下命令：

```bash
cd web && npm ci && npm run build && cd ..
python scripts/check_boundary.py --self-test
python scripts/check_boundary.py
python scripts/check_portability.py --self-test
python scripts/check_portability.py
python -m unittest discover -s tests -t .
python -m flowwright --version
python scripts/check_wheel.py dist
```

`.github/workflows/ci.yml` 设置 Node 22。它在 `web/` 运行 `npm ci && npm run build`。它运行 boundary 和 portability 门禁及其 self-test。它在 Ubuntu、Windows 和 macOS 上针对 Python 3.12 和 3.13 运行核心与扩展单元测试以及两个 wheel 安装检查。它还运行可选 Playwright 任务。它将核心和扩展 wheel 构建到同一个 `dist` 目录。随后扩展 wheel 检查使用真实安装的核心 wheel 和默认扩展发现。

项目专属验证属于该项目仓库中项目适配器的 adapter README。

本地 pre-push hook：每个 clone 用 `git config core.hooksPath .githooks` 启用一次 `.githooks/pre-push`。可选地，用 `git config flowwright.python <python>` 指定支持 PyYAML 的解释器。该 hook 运行 `scripts/check_release.py`，覆盖 GitHub Actions test 作业：前端构建、静态门禁、核心和扩展测试、wheel 构建与 wheel 检查。pre-commit hook 拒绝超过 5,000 估计 token（bytes / 4，约 20 KB）的暂存文件。按功能拆分文件后重新提交。HEAD 中已超限的文件、锁文件、生成快照、构建产物和二进制资源会被跳过。

## 相关文档

- [不变量与陷阱](../invariants.md)
- [API 版本与配置面策略](../api-version-policy.md)
- [Agent 指南](../../AGENTS.md)
- [扩展包](../../extensions/README.md)
- [变更日志](../../CHANGELOG.md)
- [0.4.1 发布说明](../release-notes-0.4.1.md)
