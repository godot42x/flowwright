[English](hosting.md) | [中文](hosting.zh-CN.md) · [中文 README](../../README.zh-CN.md)

# 托管实例参考

本页说明 `flowwright.hosting`、host 所有权、发现、租约、scope 和 console 集成。运行时
生命周期钩子（`prepare`/`session_report`）见 [flows-runtime.zh-CN.md](flows-runtime.zh-CN.md)。
约束规则见 [invariants.md](../invariants.md)。

## 概览

启动慢 host 的 provider 可跨 Flow、跨 CLI 进程保留 host。例如编辑器、游戏客户端和浏览器。
它们使用 `flowwright.hosting` 实现。

- provider 实现 `HostDriver`（`start`、`probe`、`stop`、`attach`，以及可选
  `discover`/`detach`）。Flow 请求时由 provider 选择启用。
- `HostManager` 在一个目录中保存 JSON registry 和跨进程文件锁。
- registry 记录保存 key、spec fingerprint、pid、driver data、ownership（`owned` 或
  `external`）、时间戳、idle 生命周期和当前 lease。

## 所有权规则

由 `HostManager` `owned` 的 provider 由它启动和停止。当 `discover` 返回
`HostDiscovery(adoptable=True)` 时，可接管发现的 `external` host。永不杀死外部实例。

冲突的不可接管实例在 `start` 之前抛出 `HostConflictError`。应报告冲突，而不是终止占用者。

## 获取、发现与替换

`acquire(key, spec=..., fingerprint=...)` 预留空闲或过期记录。它在锁外探测匹配的
ready host。它复用该 host 或启动替换。fingerprint 不匹配或探测失败会替换记录。

启动新 host 之前，`HostManager` 调用 `driver.discover(key, spec)`：

- `HostDiscovery(pid, data, adoptable=True)` 作为 external 记录接管。
- `lease.external`/`lease.owned` 暴露所有权。
- `adoptable=False` 抛出 `HostConflictError`，带 `key`/`pid`/`reason`。管理器永不启动
  重复进程。

external 记录只在 `release(keep_alive=False)`、`stop`、idle/过期 `sweep` 和替换时调用
`driver.detach(record)`。只有 owned host 通过 `driver.stop` 终止。

## 租约

`HostLease` 在 Flow 运行期间续租。`HostManager` 也在 `driver.start` 阻塞期间续租
`starting` 预留。因此慢 host 在 `HostLease` 存在之前不会丢失租约。

`release(keep_alive=...)` 要么让 host 空闲，要么处置它。后续操作会 sweep 空闲或过期租约。
`HostManager.stop(key)` 处置一个 host。它会拒绝活动租约，除非 `force=True`。

租约按 Flow 计。串行批次中的每一项分别获取和释放自己的租约。项与项之间，host 保持空闲，
没有活动租约。

业务重置和页面导航仍是 Flow 的职责。registry 只防止并发客户端，并在 Flow 之间保持 host
存活。

## 停止守卫：`pre_stop`

停止 owned host 之前，`HostManager` 查询可选 `HostDriver.pre_stop(record)` 守卫。该守卫
适用于显式 stop、`keep_alive=False` 的 release、idle/过期 sweep 和替换。

- 非空 reason 保留记录，并设置 `keep_reason`。
- 返回 `(reason, True)` 还设置 `keep_permanent`。自动 sweep 停止重试。
- `HostLease.last_release_reason` 暴露 stop-on-release 保留 host 的原因。
- 外部 host 只 detach，永不查询该守卫。

## 租约 owner 标签

`format_lease_owner(...)` 和 `parse_lease_owner(...)` 是公开函数。它们构造并解析存储在
registry `lease_owner` 中的租约 owner 标签。永不暴露 lease token。

| 来源 | 格式 |
| --- | --- |
| CLI run | `cli:pid=<pid>:flow=<flow_id>` |
| 串行 console 批次中的活动 Flow | `console:pid=<worker_pid>:job=<job_id>:flow=<index>/<total>:<flow_id>` |
| Suite | `suite:pid=<pid>:job=<suite_id>:flow=<flow_id>` |
| 手动预热 | `console:pid=<pid>:manual` |

## Registry scope

`host_registry_directory("project", project_root=...)` 解析为
`<project_root>/.flowwright/hosts`，用于 workspace 本地隔离。
`host_registry_directory("machine", home=...)` 解析为 `<home>/.flowwright/hosts`，用于
跨 checkout 共享的单用户 registry。`explicit` 覆盖任一选择。

`HostManager.for_scope(scope, driver, ...)` 根据该选择构造管理器。

应慎重选择 project 或 machine scope。共享 machine 或多 workspace registry 中的 key 必须
来自规范资源标识。例如规范化绝对 project/path、数据 profile 或端口。不要使用
checkout 相对名称或进程本地名称。

示例：

```python
from flowwright.hosting import HostManager

manager = HostManager.for_scope("project", my_driver, project_root=project_root)
lease = manager.acquire("editor", spec={"mode": "headless"}, lease_ttl_s=120)
try:
    session = lease.session
    ...
finally:
    lease.release(keep_alive=True)  # later Flows reuse the host until idle_ttl_s
```

## 进程控制辅助函数

`flowwright.process_control.terminate_process_id` 按 pid 停止用
`new_process_group_kwargs` 启动的进程。适用于原始 `Popen` 句柄位于另一个 CLI 进程的
情况。

## Console 集成

长期运行的 `flowwright.console` 进程只读取 HostManager 文件 registry。它启动
`python -m flowwright.console.instance_worker` 来加载 workspace provider，并调用可选钩子：

- `instances_snapshot()`
- `instances_start(*, key=None, spec=None)`
- `instances_stop(key, *, force=False)`
- `instances_sweep()`

console provider action 必须遵守相同所有权规则。外部 host 只 detach。owned host 的停止
通过 `pre_stop`。

`GET/POST /api/instances*` 是唯一的实例 API。`/api/hosts` 已移除。
