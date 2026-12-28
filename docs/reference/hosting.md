[English](hosting.md) | [中文](hosting.zh-CN.md) · [README](../../README.md)

# Hosted Instances Reference

This page documents `flowwright.hosting`, host ownership, discovery, leases, scope and
console integration. For runtime lifecycle hooks (`prepare`/`session_report`), see
[flows-runtime.md](flows-runtime.md). For governing rules, see
[invariants.md](../invariants.md).

## Overview

Providers that start slow hosts can keep the host across Flows and across CLI processes.
Examples are an editor, a game client and a browser. They use `flowwright.hosting` for
this.

- A provider implements `HostDriver` (`start`, `probe`, `stop`, `attach`, and optional
  `discover`/`detach`). It opts in when a Flow requests it.
- `HostManager` stores a JSON registry and a cross-process file lock in one directory.
- Registry records hold the key, a spec fingerprint, pid, driver data, ownership
  (`owned` or `external`), timestamps, idle lifetime and the current lease.

## Ownership rules

A provider `owned` by `HostManager` is started and stopped by it. A discovered `external`
host may be adopted when `discover` returns `HostDiscovery(adoptable=True)`. Never kill an
external instance.

A conflicting non-adoptable instance raises `HostConflictError` before `start`. Report
the conflict instead of terminating the occupant.

## Acquire, discovery and replacement

`acquire(key, spec=..., fingerprint=...)` reserves a free or expired record. It probes a
matching ready host outside the lock. It reuses the host or starts a replacement. A
mismatched fingerprint or failed probe replaces the record.

Before starting a fresh host, `HostManager` calls `driver.discover(key, spec)`:

- `HostDiscovery(pid, data, adoptable=True)` is adopted as an external record.
- `lease.external`/`lease.owned` expose ownership.
- `adoptable=False` raises `HostConflictError` with `key`/`pid`/`reason`. The manager
  never starts a duplicate process.

External records only call `driver.detach(record)` on `release(keep_alive=False)`,
`stop`, idle/expired `sweep` and replacement. Only owned hosts are terminated through
`driver.stop`.

## Leases

`HostLease` renews its lease while the Flow runs. `HostManager` also renews a `starting`
reservation while `driver.start` blocks. A slow host therefore cannot lose its lease
before `HostLease` exists.

`release(keep_alive=...)` either leaves the host idle or disposes it. Later operations
sweep an idle or expired lease. `HostManager.stop(key)` disposes one host. It refuses an
active lease unless `force=True`.

Leases are per Flow. Every item of a serial batch acquires and releases its own lease.
Between items, the host stays idle without an active lease.

Business reset and page navigation remain Flow responsibilities. The registry only
prevents concurrent clients and keeps hosts alive between Flows.

## Stop guard: `pre_stop`

Before stopping an owned host, `HostManager` consults the optional
`HostDriver.pre_stop(record)` guard. The guard applies to explicit stop, release with
`keep_alive=False`, idle/expired sweep and replacement.

- A non-empty reason keeps the record with `keep_reason`.
- Returning `(reason, True)` also sets `keep_permanent`. Automatic sweeps stop retrying.
- `HostLease.last_release_reason` exposes why a stop-on-release kept the host.
- External hosts are detached only and never consult the guard.

## Lease owner labels

`format_lease_owner(...)` and `parse_lease_owner(...)` are public. They build and parse
the lease owner label stored in the registry as `lease_owner`. Never expose lease tokens.

| Origin | Format |
| --- | --- |
| CLI run | `cli:pid=<pid>:flow=<flow_id>` |
| Active Flow in a serial console batch | `console:pid=<worker_pid>:job=<job_id>:flow=<index>/<total>:<flow_id>` |
| Suite | `suite:pid=<pid>:job=<suite_id>:flow=<flow_id>` |
| Manual prewarm | `console:pid=<pid>:manual` |

## Registry scope

`host_registry_directory("project", project_root=...)` resolves
`<project_root>/.flowwright/hosts` for workspace-local isolation.
`host_registry_directory("machine", home=...)` resolves `<home>/.flowwright/hosts` for one
user-wide registry shared across checkouts. `explicit` overrides either choice.

`HostManager.for_scope(scope, driver, ...)` constructs a manager from that choice.

Choose project vs machine scope deliberately. Keys in a shared machine or multi-workspace
registry must derive from canonical resource identity. Examples are a normalized absolute
project/path, data profile or port. Do not use checkout-relative or process-local names.

Example:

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

## Process control helper

`flowwright.process_control.terminate_process_id` stops a process launched with
`new_process_group_kwargs` by pid. Use it when the original `Popen` handle lives in
another CLI process.

## Console integration

The long-running `flowwright.console` process only reads the HostManager file registry.
It spawns `python -m flowwright.console.instance_worker` to load workspace providers and
call optional hooks:

- `instances_snapshot()`
- `instances_start(*, key=None, spec=None)`
- `instances_stop(key, *, force=False)`
- `instances_sweep()`

Console provider actions must preserve the same ownership rules. External hosts are
detach-only. Owned stops go through `pre_stop`.

`GET/POST /api/instances*` is the only instance API. `/api/hosts` was removed.
