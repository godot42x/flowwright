# Flowwright

[English](README.md) | [中文](README.zh-CN.md)

Flowwright 是 E2E 运行器和静态校验器。Flow 是唯一的用例单位。Flow 是 JSON 或 YAML 文档，包含步骤和可选的 `run` 块。JSON 与 YAML 解码为同一种 Flow 文档。

Flowwright 核心不导入项目代码。项目能力由 Action 和 Provider 提供。Workspace 清单声明它们。快照（`actions.json`）向静态工具描述 Action。静态工具和 Console 只读取快照和 Workspace 元数据。Suite 负责测试计划、输入轴、生命周期、默认值、修饰块和报告。

当前版本：0.4.2，API 版本 6。
见[发布说明](docs/release-notes-0.4.2.md)和 [CHANGELOG.md](CHANGELOG.md)。

## 从这里开始

- Agent 指南：[AGENTS.md](AGENTS.md)。先读它。
- 任务配方：[docs/agent-quickstart.md](docs/agent-quickstart.md)。
- 详细规则和坑：[docs/invariants.md](docs/invariants.md)。
- 完整参考：[docs/reference](docs/reference/workspace.zh-CN.md)。

## 安装

Flowwright 需要 Python 3.12 或 3.13 和 PyYAML。Flowwright 是私有仓库。不要从 PyPI 安装同名的 `flowwright` 包。

克隆仓库后，安装当前检出：

```sh
python -m pip install .
```

安装 wheel 时，先构建，再安装生成的文件：

```sh
python -m pip wheel . --no-deps -w dist
python -m pip install dist/flowwright-*.whl
```

Node 和 npm 只用于构建。启动 Console 或运行 Console 测试前，先构建 React Console：

```sh
cd web && npm ci && npm run build
```

两个入口等价：

```sh
flowwright --help
python -m flowwright --help
```

## 快速开始

1. 创建模板适配器或 Workspace。

   ```sh
   flowwright adapter-template adapter --id my-adapter
   ```

   或编写 `flowwright.workspace.json`。Workspace 列出 `roots`、`providers`、`actions`、`suites` 和 `artifact_root`。

2. 在 `ActionRegistry` 中注册 Action。为每个 Action 设置 `args`、`result`、`effects`、`danger`、`providers` 和 `description`。然后写快照：

   ```sh
   flowwright snapshot --workspace flowwright.workspace.json --out actions.json
   ```

3. 编写 Flow 并校验：

   ```sh
   flowwright lint flows --workspace flowwright.workspace.json
   ```

4. 运行一个 Flow：

   ```sh
   flowwright run flows/smoke.flow.json --workspace flowwright.workspace.json \
     --artifacts artifacts
   ```

5. 运行带输入轴和报告的 Suite：

   ```sh
   flowwright suite suites/smoke.suite.json --workspace flowwright.workspace.json \
     --artifacts artifacts --report-dir artifacts/reports
   ```

6. 启动 Console：

   ```sh
   flowwright console --workspace flowwright.workspace.json --port 8765
   ```

## 退出码

| 退出码 | 含义 |
| --- | --- |
| `0` | 通过。没有发现项。 |
| `1` | 断言失败或 lint 发现项。 |
| `2` | 用法、配置、IO 或基础设施失败。 |

命令向 stdout 输出 JSON。报告写到指定的报告目录。

## 核心概念

| 概念 | 说明 |
| --- | --- |
| Flow | 一个用例单位。一个 `*.flow.json`、`*.flow.yaml` 或 `*.flow.yml` 文件，包含步骤和可选的 `run` 块。没有 `run` 的 Flow 可由 `call_flow` 复用。 |
| Workspace | `flowwright.workspace.json` 文档。它设置 Flow 根目录、Provider、Action 来源、Suite、产物根目录和策略。相对路径从 Workspace 文件所在目录解析。 |
| Action | 可调用的项目能力。它有 `args` schema、`result` schema、`effects` 值、`danger` 级别和 `description`。 |
| Provider | 项目适配器。它管理会话或长期资源。它声明能力和可选生命周期钩子。 |
| Snapshot（快照） | 提交到仓库的 `actions.json` 文件。用 `flowwright snapshot` 生成。不要手工编辑。 |
| Suite | `flowwright.suite/v1` 测试计划。它选择 Flow、展开输入轴，并负责默认值、变量、环境、setup、teardown 和修饰块。 |
| Evidence（证据） | 运行或 Suite 目录下的文件：`outcome.json`、`manifest.json`、`trace.jsonl`、截图、日志和 `contexts/<name>/` 目录。 |

## 命令索引

| 命令 | 用途 | 参考 |
| --- | --- | --- |
| `flowwright fmt` | 写入或检查 Flow 规范格式。 | [Workspace 与格式](docs/reference/workspace.zh-CN.md) |
| `flowwright lint` | 用 Workspace 快照执行 Flow 静态检查。加 `--staged` 在提交钩子中检查暂存 Flow 的描述。 | [Workspace 与格式](docs/reference/workspace.zh-CN.md) |
| `flowwright snapshot` | 生成或检查 Action 快照。 | [Workspace 与格式](docs/reference/workspace.zh-CN.md) |
| `flowwright catalog` | 输出 Workspace 清单。用 `--actions`、`--coverage`、`--localization`、`--check` 或 `--graph FLOW` 选择一种视图。 | [Workspace 与格式](docs/reference/workspace.zh-CN.md) |
| `flowwright run` | 运行一个 Flow 并写证据。 | [Flow 与运行时](docs/reference/flows-runtime.zh-CN.md) |
| `flowwright replay` | 不用原引擎重放录制。 | [Suite 与报告](docs/reference/suites-reports.zh-CN.md) |
| `flowwright suite` | 运行 Suite 计划、输入轴和报告。 | [Suite 与报告](docs/reference/suites-reports.zh-CN.md) |
| `flowwright report` | 渲染 JUnit、Markdown、HTML 或 CI 注解。 | [Suite 与报告](docs/reference/suites-reports.zh-CN.md) |
| `flowwright adapter-template` | 生成可运行的适配器模板。 | [API 与打包](docs/reference/api-packaging.zh-CN.md) |
| `flowwright otel-check` | 校验 OTLP/JSON trace 导出。 | [Suite 与报告](docs/reference/suites-reports.zh-CN.md) |
| `flowwright prune` | 删除 `artifact_root` 下的旧产物。 | [Workspace 与格式](docs/reference/workspace.zh-CN.md) |
| `flowwright console` | 提供 React Console 和 API。 | [Console](docs/reference/console.zh-CN.md) |

## 文档地图

| 主题 | 英文 | 中文 |
| --- | --- | --- |
| Workspace、策略、格式 | [workspace.md](docs/reference/workspace.md) | [workspace.zh-CN.md](docs/reference/workspace.zh-CN.md) |
| 内置 Action 和扩展 | [extensions.md](docs/reference/extensions.md) | [extensions.zh-CN.md](docs/reference/extensions.zh-CN.md) |
| Flow IR、运行时、表达式 | [flows-runtime.md](docs/reference/flows-runtime.md) | [flows-runtime.zh-CN.md](docs/reference/flows-runtime.zh-CN.md) |
| 托管实例和归属 | [hosting.md](docs/reference/hosting.md) | [hosting.zh-CN.md](docs/reference/hosting.zh-CN.md) |
| Suite、报告、重放、OTel | [suites-reports.md](docs/reference/suites-reports.md) | [suites-reports.zh-CN.md](docs/reference/suites-reports.zh-CN.md) |
| Console 和 API 端点 | [console.md](docs/reference/console.md) | [console.zh-CN.md](docs/reference/console.zh-CN.md) |
| 适配器 API、布局、打包 | [api-packaging.md](docs/reference/api-packaging.md) | [api-packaging.zh-CN.md](docs/reference/api-packaging.zh-CN.md) |
| 扩展包 | [extensions/README.md](extensions/README.md) | - |
| API 版本策略 | [docs/api-version-policy.md](docs/api-version-policy.md) | - |
| i18n 覆盖率 | [docs/i18n-coverage.md](docs/i18n-coverage.md) | - |
| GhostTown 交接 | [docs/ghosttown-handoff.md](docs/ghosttown-handoff.md) | - |
| 更新日志 | [CHANGELOG.md](CHANGELOG.md) | - |

## 开发门禁

在源码检出中启用本地钩子：

```sh
git config core.hooksPath .githooks
```

pre-commit 钩子拒绝超过 5,000 估算 token（字节数 ÷ 4，约 20 KB）的暂存文件。按功能拆分文件后再提交。lockfile、生成的快照、构建产物和二进制资源跳过检查。

pre-push 钩子运行与 GitHub Actions test 作业相同的检查：前端构建、边界/可移植性门禁、核心与扩展单元测试、wheel 构建及 wheel 检查。也可以直接运行完整检查：

```sh
python -m unittest discover -s tests -t .
PYTHONPATH=.:extensions python -m unittest discover -s extensions/tests -t . -q
python scripts/check_release.py
```

默认 Python 缺少 PyYAML 时，设置项目解释器：

```sh
git config flowwright.python path/to/python
```
