"""File-backed lease registry for long-lived provider hosts.

A provider normally starts its process for one Flow and stops it when the Flow ends.
Providers for slow hosts (an editor, a game client, a browser) can instead register the
host here and reuse it across Flows and across CLI processes. The registry owns only the
cross-process bookkeeping: which host answers a key, its identity fingerprint, the
current lease and the idle lifetime. Starting, probing, attaching and stopping the
process stay in the provider's `HostDriver`.

The registry file and its lock live in one directory. Mutating operations take the lock
and replace the JSON file atomically; probes and process stops run outside the lock.
A lease reserves the host while a Flow drives it and renews itself while alive, so a
crashed owner becomes reclaimable after `lease_ttl_s`. Business-level reset and page
navigation are Flow responsibilities; this layer only prevents two Flows from driving
the same host at once and keeps an idle host alive for the next Flow.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping

from .errors import FlowwrightError

HOSTS_SCHEMA = "flowwright.hosts/v1"
DEFAULT_LEASE_TTL_S = 120.0
DEFAULT_IDLE_TTL_S = 600.0

HOST_OWNERSHIP_OWNED = "owned"
HOST_OWNERSHIP_EXTERNAL = "external"
HOST_OWNERSHIPS = (HOST_OWNERSHIP_OWNED, HOST_OWNERSHIP_EXTERNAL)

HOST_SCOPE_PROJECT = "project"
HOST_SCOPE_MACHINE = "machine"
HOST_SCOPES = (HOST_SCOPE_PROJECT, HOST_SCOPE_MACHINE)

def format_lease_owner(
    origin: str,
    pid: int | os.PathLike[str] | None = None,
    flow_id: str | None = None,
    *,
    job_id: str | None = None,
    flow_index: int | None = None,
    flow_total: int | None = None,
    manual: bool = False,
) -> str:
    """Canonical lease owner label with origin, PID, batch and Flow identity.

    Examples: ``cli:pid=1234:flow=console.root`` and
    ``console:pid=4321:job=abc123:flow=2/5:console.live``. The owner is attached to
    the per-Flow lease, so a serial batch shows its job id and position alongside the
    current worker PID and Flow id. A manual prewarm has no Flow: ``console:pid=...:manual``.
    """
    resolved_pid = os.getpid() if pid is None else int(pid)
    parts = [str(origin or "runtime"), f"pid={resolved_pid}"]
    if manual:
        parts.append("manual")
    if job_id:
        parts.append(f"job={job_id}")
    if flow_id:
        if flow_index is not None and flow_total is not None:
            parts.append(f"flow={int(flow_index)}/{int(flow_total)}:{flow_id}")
        else:
            parts.append(f"flow={flow_id}")
    return ":".join(parts)


def parse_lease_owner(value: str | None) -> dict[str, Any] | None:
    """Best-effort structured view of a lease owner label (never exposes tokens)."""
    if not isinstance(value, str) or not value.strip():
        return None
    head, _, rest = value.partition(":")
    parsed: dict[str, Any] = {"origin": head, "raw": value}
    tokens = rest.split(":") if rest else []
    index = 0
    while index < len(tokens):
        part = tokens[index]
        index += 1
        if part == "manual":
            parsed["manual"] = True
            continue
        key, sep, item = part.partition("=")
        if not sep:
            continue
        if key == "pid":
            try:
                parsed["pid"] = int(item)
            except ValueError:
                parsed["pid"] = item
        elif key == "job":
            parsed["job_id"] = item
        elif key == "flow":
            if "/" in item:
                position, _, total_text = item.partition("/")
                try:
                    parsed["flow_index"] = int(position)
                    parsed["flow_total"] = int(total_text)
                except ValueError:
                    pass
                flow_id = tokens[index] if index < len(tokens) else ""
                if flow_id and "=" not in flow_id:
                    parsed["flow_id"] = flow_id
                    index += 1
            else:
                parsed["flow_id"] = item
        else:
            parsed[key] = item
    return parsed

_LOCAL_LOCKS: dict[str, threading.Lock] = {}
_LOCAL_LOCKS_GUARD = threading.Lock()


class HostError(FlowwrightError):
    """The host registry or a host driver could not complete an operation."""


class HostBusyError(HostError):
    """Another Flow currently holds the lease for this host key."""


class HostConflictError(HostError):
    """An external instance occupies the resource and cannot be adopted."""

    def __init__(self, key: str, *, pid: int = 0, reason: str = "") -> None:
        self.key = key
        self.pid = int(pid)
        self.reason = reason
        message = f"host {key!r} is already occupied by an external instance"
        if self.pid > 0:
            message += f" (pid {self.pid})"
        if reason:
            message += f": {reason}"
        else:
            message += "; refusing to start a duplicate host"
        super().__init__(message)


@dataclasses.dataclass
class HostEndpoint:
    """What `HostDriver.start` reports for a freshly started host."""

    pid: int
    data: dict[str, Any] = dataclasses.field(default_factory=dict)


@dataclasses.dataclass(frozen=True)
class HostDiscovery:
    """What `HostDriver.discover` reports for an already-running external instance."""

    pid: int
    data: dict[str, Any] = dataclasses.field(default_factory=dict)
    adoptable: bool = True
    reason: str = ""


@dataclasses.dataclass(frozen=True)
class HostRecord:
    """One host tracked by a `HostManager`."""

    id: str
    key: str
    provider: str
    fingerprint: str
    state: str
    pid: int
    data: dict[str, Any]
    created_at: float
    last_used_at: float
    idle_ttl_s: float
    ownership: str = HOST_OWNERSHIP_OWNED
    lease_owner: str | None = None
    lease_token: str | None = None
    lease_expires_at: float | None = None
    keep_reason: str = ""
    keep_permanent: bool = False

    def as_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, value: Mapping[str, Any], *, key: str) -> HostRecord:
        try:
            ownership = str(value.get("ownership", HOST_OWNERSHIP_OWNED))
            if ownership not in HOST_OWNERSHIPS:
                raise HostError(
                    f"host registry entry {key!r} has unknown ownership {ownership!r}"
                )
            return cls(
                id=str(value["id"]),
                key=str(value.get("key", key)),
                provider=str(value.get("provider", "")),
                fingerprint=str(value["fingerprint"]),
                state=str(value["state"]),
                pid=int(value.get("pid", 0)),
                data=dict(value.get("data", {})),
                created_at=float(value["created_at"]),
                last_used_at=float(value["last_used_at"]),
                idle_ttl_s=float(value["idle_ttl_s"]),
                ownership=ownership,
                lease_owner=value.get("lease_owner"),
                lease_token=value.get("lease_token"),
                lease_expires_at=(
                    None
                    if value.get("lease_expires_at") is None
                    else float(value["lease_expires_at"])
                ),
                keep_reason=str(value.get("keep_reason", "")),
                keep_permanent=bool(value.get("keep_permanent", False)),
            )
        except (KeyError, TypeError, ValueError) as error:
            raise HostError(f"host registry entry {key!r} is malformed: {error}") from error


class HostDriver:
    """Provider-owned operations for one kind of reusable host."""

    name = "host"

    def start(self, key: str, spec: Mapping[str, Any]) -> HostEndpoint:
        raise NotImplementedError

    def probe(self, record: HostRecord) -> bool:
        raise NotImplementedError

    def stop(self, record: HostRecord) -> None:
        raise NotImplementedError

    def attach(self, record: HostRecord) -> Any:
        return record

    def discover(self, key: str, spec: Mapping[str, Any]) -> HostDiscovery | None:
        """Report an existing external instance for `key`, if its resource is occupied."""
        return None

    def detach(self, record: HostRecord) -> None:
        """Release an adopted external host without terminating its process."""
        return None

    def pre_stop(self, record: HostRecord) -> str | tuple[str, bool] | None:
        """Optional guard consulted before stopping an owned host.

        Return a non-empty reason to keep the record alive (explicit stop, release
        with stop, idle sweep or expired-lease sweep). Returning ``(reason, True)``
        marks a permanent handoff: automatic sweeps no longer retry the stop until the
        host is reused or explicitly stopped. Returning None or an empty string allows
        the stop. The guard runs outside the registry lock; a non-permanent refusal is
        retried by a later stop/sweep once the condition clears. External hosts are
        detached and never consult this hook.
        """
        return None


class HostLease:
    """Exclusive use of one host record; release clears the lease."""

    def __init__(
        self,
        manager: HostManager,
        *,
        record: HostRecord,
        session: Any,
        key: str,
        token: str,
        owner: str,
        lease_ttl_s: float,
        reused: bool,
        auto_renew: bool,
    ) -> None:
        self._manager = manager
        self.record = record
        self.session = session
        self.key = key
        self.token = token
        self.owner = owner
        self.reused = reused
        self._ttl_s = lease_ttl_s
        self._released = False
        self._lost = False
        self.last_release_reason = ""
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        if auto_renew:
            interval = max(0.05, min(lease_ttl_s / 3.0, 5.0))
            self._thread = threading.Thread(
                target=self._heartbeat,
                args=(interval,),
                name=f"flowwright-host-lease-{key}",
                daemon=True,
            )
            self._thread.start()

    @property
    def released(self) -> bool:
        return self._released

    @property
    def ownership(self) -> str:
        return self.record.ownership

    @property
    def owned(self) -> bool:
        return self.record.ownership == HOST_OWNERSHIP_OWNED

    @property
    def external(self) -> bool:
        return self.record.ownership == HOST_OWNERSHIP_EXTERNAL

    def _heartbeat(self, interval: float) -> None:
        while not self._stop_event.wait(interval):
            if not self.touch():
                self._lost = True
                return

    def touch(self) -> bool:
        """Renew the lease; False means the record moved to another owner."""
        if self._released:
            return False
        return self._manager._touch(self.key, self.token, self._ttl_s)

    def release(self, *, keep_alive: bool = True) -> bool:
        """Clear the lease; False means this token no longer owned the record.

        When an owned host is refused by the driver's pre-stop guard, the lease is
        still released but the record stays alive with ``keep_reason``; the reason is
        exposed as ``last_release_reason``.
        """
        if self._released:
            return False
        self._released = True
        self._stop_event.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.0)
        released = self._manager._release(self.key, self.token, keep_alive=keep_alive)
        if released and not keep_alive:
            for record in self._manager.records():
                if (
                    record.key == self.key
                    and record.pid == self.record.pid
                    and record.keep_reason
                ):
                    self.last_release_reason = record.keep_reason
                    break
        return released


class HostManager:
    """Cross-process registry and lease manager for one `HostDriver`."""

    def __init__(
        self,
        directory: Path | str,
        driver: HostDriver,
        *,
        clock: Callable[[], float] | None = None,
        auto_renew: bool = True,
    ) -> None:
        self.directory = Path(directory)
        self.driver = driver
        self._clock = clock or time.time
        self._auto_renew = auto_renew
        self._state_path = self.directory / "hosts.json"
        self._lock_path = self.directory / "hosts.lock"

    @classmethod
    def for_scope(
        cls,
        scope: str,
        driver: HostDriver,
        *,
        project_root: Path | str | None = None,
        home: Path | str | None = None,
        explicit: Path | str | None = None,
        clock: Callable[[], float] | None = None,
        auto_renew: bool = True,
    ) -> HostManager:
        return cls(
            host_registry_directory(
                scope,
                project_root=project_root,
                home=home,
                explicit=explicit,
            ),
            driver,
            clock=clock,
            auto_renew=auto_renew,
        )

    def acquire(
        self,
        key: str,
        *,
        spec: Mapping[str, Any] | None = None,
        fingerprint: str | None = None,
        owner: str = "",
        lease_ttl_s: float = DEFAULT_LEASE_TTL_S,
        idle_ttl_s: float = DEFAULT_IDLE_TTL_S,
        wait_timeout_s: float = 0.0,
        reuse: bool = True,
    ) -> HostLease:
        if not isinstance(key, str) or not key:
            raise HostError("host key must be a non-empty string")
        if lease_ttl_s <= 0:
            raise HostError("lease_ttl_s must be positive")
        if idle_ttl_s <= 0:
            raise HostError("idle_ttl_s must be positive")
        if wait_timeout_s < 0:
            raise HostError("wait_timeout_s must be non-negative")
        spec_dict = dict(spec or {})
        identity = fingerprint if fingerprint is not None else _spec_fingerprint(spec_dict)
        owner = owner or f"pid-{os.getpid()}"
        deadline = time.monotonic() + wait_timeout_s
        token = uuid.uuid4().hex
        while True:
            now = self._clock()
            busy_owner: str | None = None
            existing: HostRecord | None = None
            old: HostRecord | None = None
            start_new = False
            with self._state() as records:
                record = records.get(key)
                active = _lease_active(record, now) if record is not None else False
                if active:
                    busy_owner = record.lease_owner or "another Flow"
                elif (
                    reuse
                    and record is not None
                    and record.state == "ready"
                    and record.pid > 0
                    and record.fingerprint == identity
                ):
                    existing = dataclasses.replace(
                        record,
                        lease_owner=owner,
                        lease_token=token,
                        lease_expires_at=now + lease_ttl_s,
                        idle_ttl_s=idle_ttl_s,
                        keep_reason="",
                        keep_permanent=False,
                    )
                    records[key] = existing
                else:
                    old = record
                    records[key] = _starting_record(
                        key=key,
                        provider=getattr(self.driver, "name", "host"),
                        fingerprint=identity,
                        owner=owner,
                        token=token,
                        now=now,
                        lease_ttl_s=lease_ttl_s,
                        idle_ttl_s=idle_ttl_s,
                    )
                    start_new = True

            if busy_owner is not None:
                if wait_timeout_s <= 0 or time.monotonic() >= deadline:
                    raise HostBusyError(
                        f"host {key!r} is leased by {busy_owner}; wait for that Flow to release it"
                    )
                time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))
                continue

            if existing is not None:
                if self._probe(existing):
                    return self._attach_lease(
                        existing,
                        key=key,
                        token=token,
                        owner=owner,
                        lease_ttl_s=lease_ttl_s,
                        reused=True,
                    )
                # The record matched but its process is gone or unhealthy. Replace it.
                with self._state() as records:
                    record = records.get(key)
                    if record is None or record.lease_token != token:
                        continue
                    old = record
                    records[key] = _starting_record(
                        key=key,
                        provider=getattr(self.driver, "name", "host"),
                        fingerprint=identity,
                        owner=owner,
                        token=token,
                        now=self._clock(),
                        lease_ttl_s=lease_ttl_s,
                        idle_ttl_s=idle_ttl_s,
                    )
                start_new = True

            if start_new:
                heartbeat = self._start_starting_heartbeat(key, token, lease_ttl_s)
                try:
                    if old is not None:
                        self._dispose_quietly(old)
                    try:
                        discovery = self._discover(key, spec_dict)
                    except BaseException:
                        self._drop_reserved(key, token)
                        raise
                    if discovery is not None:
                        if not isinstance(discovery, HostDiscovery):
                            self._drop_reserved(key, token)
                            raise HostError(
                                "HostDriver.discover must return HostDiscovery or None"
                            )
                        if not discovery.adoptable:
                            self._drop_reserved(key, token)
                            raise HostConflictError(
                                key, pid=discovery.pid, reason=discovery.reason
                            )
                        if discovery.pid <= 0:
                            self._drop_reserved(key, token)
                            raise HostError(
                                "HostDriver.discover returned an adoptable instance without a pid"
                            )
                        now = self._clock()
                        adopted = HostRecord(
                            id=uuid.uuid4().hex,
                            key=key,
                            provider=getattr(self.driver, "name", "host"),
                            fingerprint=identity,
                            state="ready",
                            pid=int(discovery.pid),
                            data=dict(discovery.data),
                            created_at=now,
                            last_used_at=now,
                            idle_ttl_s=idle_ttl_s,
                            ownership=HOST_OWNERSHIP_EXTERNAL,
                            lease_owner=owner,
                            lease_token=token,
                            lease_expires_at=now + lease_ttl_s,
                        )
                        lost = False
                        with self._state() as records:
                            record = records.get(key)
                            if record is None or record.lease_token != token:
                                lost = True
                            else:
                                adopted = dataclasses.replace(
                                    adopted, id=record.id, created_at=record.created_at
                                )
                                records[key] = adopted
                        if lost:
                            raise HostError(
                                f"host lease for {key!r} was lost while adopting the existing host"
                            )
                        return self._attach_lease(
                            adopted,
                            key=key,
                            token=token,
                            owner=owner,
                            lease_ttl_s=lease_ttl_s,
                            reused=True,
                        )
                    try:
                        endpoint = self.driver.start(key, spec_dict)
                    except BaseException:
                        self._drop_reserved(key, token)
                        raise
                    now = self._clock()
                    ready = HostRecord(
                        id=uuid.uuid4().hex,
                        key=key,
                        provider=getattr(self.driver, "name", "host"),
                        fingerprint=identity,
                        state="ready",
                        pid=int(endpoint.pid),
                        data=dict(endpoint.data),
                        created_at=now,
                        last_used_at=now,
                        idle_ttl_s=idle_ttl_s,
                        lease_owner=owner,
                        lease_token=token,
                        lease_expires_at=now + lease_ttl_s,
                    )
                    lost = False
                    with self._state() as records:
                        record = records.get(key)
                        if record is None or record.lease_token != token:
                            lost = True
                        else:
                            ready = dataclasses.replace(
                                ready, id=record.id, created_at=record.created_at
                            )
                            records[key] = ready
                    if lost:
                        self._dispose_quietly(ready)
                        raise HostError(f"host lease for {key!r} was lost while the host started")
                    return self._attach_lease(
                        ready,
                        key=key,
                        token=token,
                        owner=owner,
                        lease_ttl_s=lease_ttl_s,
                        reused=False,
                    )
                finally:
                    self._stop_starting_heartbeat(heartbeat)

    def _start_starting_heartbeat(
        self, key: str, token: str, lease_ttl_s: float
    ) -> tuple[threading.Event, threading.Thread] | None:
        if not self._auto_renew:
            return None
        interval = max(0.05, min(lease_ttl_s / 3.0, 5.0))
        stop = threading.Event()

        def beat() -> None:
            while not stop.wait(interval):
                try:
                    if not self._touch(key, token, lease_ttl_s):
                        return
                except Exception:
                    continue

        thread = threading.Thread(
            target=beat,
            name=f"flowwright-host-start-{key}",
            daemon=True,
        )
        thread.start()
        return stop, thread

    @staticmethod
    def _stop_starting_heartbeat(
        heartbeat: tuple[threading.Event, threading.Thread] | None,
    ) -> None:
        if heartbeat is None:
            return
        stop, thread = heartbeat
        stop.set()
        if thread is not threading.current_thread():
            thread.join(timeout=1.0)

    def _attach_lease(
        self,
        record: HostRecord,
        *,
        key: str,
        token: str,
        owner: str,
        lease_ttl_s: float,
        reused: bool,
    ) -> HostLease:
        try:
            session = self.driver.attach(record)
        except BaseException:
            try:
                self._release(key, token, keep_alive=False)
            except Exception:
                pass
            raise
        return HostLease(
            self,
            record=record,
            session=session,
            key=key,
            token=token,
            owner=owner,
            lease_ttl_s=lease_ttl_s,
            reused=reused,
            auto_renew=self._auto_renew,
        )

    def _touch(self, key: str, token: str, lease_ttl_s: float) -> bool:
        now = self._clock()
        with self._state() as records:
            record = records.get(key)
            if record is None or record.lease_token != token:
                return False
            records[key] = dataclasses.replace(
                record,
                lease_expires_at=now + lease_ttl_s,
                last_used_at=now,
            )
            return True

    def _release(self, key: str, token: str, *, keep_alive: bool) -> bool:
        removed: HostRecord | None = None
        now = self._clock()
        with self._state() as records:
            record = records.get(key)
            if record is None or record.lease_token != token:
                return False
            if keep_alive and record.state == "ready":
                records[key] = dataclasses.replace(
                    record,
                    lease_owner=None,
                    lease_token=None,
                    lease_expires_at=None,
                    last_used_at=now,
                    keep_reason="",
                    keep_permanent=False,
                )
                return True
            candidate = record
        reason, permanent = self._pre_stop_decision(candidate)
        if reason:
            with self._state() as records:
                current = records.get(key)
                if current is None or current.lease_token != token:
                    return False
                records[key] = dataclasses.replace(
                    current,
                    lease_owner=None,
                    lease_token=None,
                    lease_expires_at=None,
                    last_used_at=now,
                    keep_reason=reason,
                    keep_permanent=permanent,
                )
            return True
        with self._state() as records:
            record = records.get(key)
            if record is None or record.lease_token != token:
                return False
            removed = record
            del records[key]
        if removed is not None:
            self._dispose(removed)
        return True

    def _drop_reserved(self, key: str, token: str) -> None:
        try:
            with self._state() as records:
                record = records.get(key)
                if record is not None and record.lease_token == token and record.state == "starting":
                    del records[key]
        except Exception:
            pass

    def _discover(self, key: str, spec: Mapping[str, Any]) -> HostDiscovery | None:
        hook = getattr(self.driver, "discover", None)
        if not callable(hook):
            return None
        result = hook(key, spec)
        if result is None:
            return None
        if not isinstance(result, HostDiscovery):
            raise HostError("HostDriver.discover must return HostDiscovery or None")
        return result

    def _probe(self, record: HostRecord) -> bool:
        try:
            return bool(self.driver.probe(record))
        except Exception:
            return False

    def _stop(self, record: HostRecord) -> None:
        if record.pid <= 0 and record.state == "starting":
            return
        self.driver.stop(record)

    def _dispose(self, record: HostRecord) -> None:
        if record.ownership == HOST_OWNERSHIP_EXTERNAL:
            hook = getattr(self.driver, "detach", None)
            if callable(hook):
                hook(record)
            return
        self._stop(record)

    def _dispose_quietly(self, record: HostRecord) -> None:
        try:
            self._dispose(record)
        except Exception:
            pass

    def _pre_stop_decision(self, record: HostRecord) -> tuple[str, bool]:
        if record.ownership == HOST_OWNERSHIP_EXTERNAL:
            return "", False
        hook = getattr(self.driver, "pre_stop", None)
        if not callable(hook):
            return "", False
        try:
            result = hook(record)
        except Exception as error:
            return f"pre-stop guard failed: {error}", False
        if result is None or result is False:
            return "", False
        if result is True:
            return "stop refused by host driver", False
        if isinstance(result, tuple):
            if len(result) == 2 and isinstance(result[0], str):
                text = result[0].strip()
                return (text or "stop refused by host driver"), bool(result[1])
            if len(result) == 1 and isinstance(result[0], str):
                text = result[0].strip()
                return (text or "stop refused by host driver"), False
            return f"pre-stop guard returned invalid result: {result!r}", False
        text = str(result).strip()
        return text or "stop refused by host driver", False

    def stop(self, key: str, *, force: bool = False) -> bool:
        """Stop and forget the host for `key`; refuses an active lease unless forced."""
        now = self._clock()
        with self._state() as records:
            record = records.get(key)
            if record is None:
                return False
            if _lease_active(record, now) and not force:
                raise HostBusyError(
                    f"host {key!r} is leased by {record.lease_owner or 'another Flow'}"
                )
            candidate = record
        reason, permanent = self._pre_stop_decision(candidate)
        if reason:
            with self._state() as records:
                current = records.get(key)
                if current is None or current.id != candidate.id:
                    return False
                records[key] = dataclasses.replace(
                    current, keep_reason=reason, keep_permanent=permanent
                )
            return False
        removed: HostRecord | None = None
        with self._state() as records:
            record = records.get(key)
            if record is None or record.id != candidate.id:
                return False
            if _lease_active(record, self._clock()) and not force:
                raise HostBusyError(
                    f"host {key!r} is leased by {record.lease_owner or 'another Flow'}"
                )
            removed = record
            del records[key]
        if removed is not None:
            self._dispose(removed)
        return removed is not None

    def sweep(self, *, now: float | None = None) -> list[HostRecord]:
        """Stop expired or idle records and forget unleased hosts that failed their probe."""
        current = self._clock() if now is None else now
        candidates: list[HostRecord] = []
        probes: list[HostRecord] = []
        with self._state() as records:
            for key, record in list(records.items()):
                expired_lease = (
                    record.lease_token is not None
                    and record.lease_expires_at is not None
                    and record.lease_expires_at <= current
                )
                idle = (
                    record.lease_token is None
                    and record.state == "ready"
                    and current - record.last_used_at >= record.idle_ttl_s
                )
                if (expired_lease or idle) and not record.keep_permanent:
                    candidates.append(record)
                elif (
                    record.lease_token is None
                    and record.state == "ready"
                    and record.pid > 0
                ):
                    probes.append(record)
        stopped: list[HostRecord] = []
        for record in candidates:
            reason, permanent = self._pre_stop_decision(record)
            if reason:
                with self._state() as records:
                    existing = records.get(record.key)
                    if existing is None or existing.id != record.id:
                        continue
                    lease_expired = (
                        existing.lease_token is not None
                        and existing.lease_expires_at is not None
                        and existing.lease_expires_at <= current
                    )
                    records[record.key] = dataclasses.replace(
                        existing,
                        lease_owner=None if lease_expired else existing.lease_owner,
                        lease_token=None if lease_expired else existing.lease_token,
                        lease_expires_at=None if lease_expired else existing.lease_expires_at,
                        keep_reason=reason,
                        keep_permanent=permanent,
                    )
                continue
            removed: HostRecord | None = None
            with self._state() as records:
                existing = records.get(record.key)
                if existing is None or existing.id != record.id:
                    continue
                if _lease_active(existing, current):
                    continue
                still_expired_lease = (
                    existing.lease_token is not None
                    and existing.lease_expires_at is not None
                    and existing.lease_expires_at <= current
                )
                still_idle = (
                    existing.lease_token is None
                    and existing.state == "ready"
                    and current - existing.last_used_at >= existing.idle_ttl_s
                )
                if not (still_expired_lease or still_idle):
                    continue
                removed = existing
                del records[record.key]
            if removed is not None and self._dispose_candidate(removed):
                stopped.append(removed)
        for record in probes:
            if self._probe(record):
                continue
            with self._state() as records:
                current_record = records.get(record.key)
                if (
                    current_record is None
                    or current_record.id != record.id
                    or current_record.lease_token is not None
                ):
                    continue
                del records[record.key]
            if self._dispose_candidate(record):
                stopped.append(record)
        return stopped

    def _dispose_candidate(self, record: HostRecord) -> bool:
        try:
            self._dispose(record)
        except Exception as error:
            with self._state() as records:
                existing = records.get(record.key)
                if existing is None or existing.id == record.id:
                    records[record.key] = dataclasses.replace(
                        record,
                        lease_owner=None,
                        lease_token=None,
                        lease_expires_at=None,
                        keep_reason=f"stop failed: {error}",
                    )
            return False
        return True

    def records(self) -> list[HostRecord]:
        with self._exclusive_lock():
            return list(self._read_locked().values())

    def _state(self):
        manager = self

        @contextmanager
        def context() -> Iterator[dict[str, HostRecord]]:
            manager.directory.mkdir(parents=True, exist_ok=True)
            with manager._exclusive_lock():
                records = manager._read_locked()
                yield records
                manager._write_locked(records)

        return context()

    @contextmanager
    def _exclusive_lock(self) -> Iterator[None]:
        self.directory.mkdir(parents=True, exist_ok=True)
        local_key = str(self._lock_path.resolve())
        with _LOCAL_LOCKS_GUARD:
            local = _LOCAL_LOCKS.setdefault(local_key, threading.Lock())
        with local:
            with open(self._lock_path, "a+b") as handle:
                handle.seek(0, os.SEEK_END)
                if handle.tell() == 0:
                    handle.write(b"\0")
                    handle.flush()
                if os.name == "nt":
                    import msvcrt

                    handle.seek(0)
                    deadline = time.monotonic() + 10.0
                    while True:
                        try:
                            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                            break
                        except OSError:
                            if time.monotonic() >= deadline:
                                raise HostError("timed out waiting for the host registry lock")
                            time.sleep(0.02)
                    try:
                        yield
                    finally:
                        handle.seek(0)
                        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
                    try:
                        yield
                    finally:
                        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def _read_locked(self) -> dict[str, HostRecord]:
        if not self._state_path.is_file():
            return {}
        try:
            document = json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise HostError(f"cannot read host registry {self._state_path}: {error}") from error
        if not isinstance(document, dict) or document.get("schema") != HOSTS_SCHEMA:
            raise HostError(f"host registry {self._state_path} has an unknown schema")
        raw = document.get("records", {})
        if not isinstance(raw, dict):
            raise HostError(f"host registry {self._state_path} has malformed records")
        return {
            str(key): HostRecord.from_dict(value, key=str(key))
            for key, value in raw.items()
            if isinstance(value, Mapping)
        }

    def _write_locked(self, records: Mapping[str, HostRecord]) -> None:
        document = {
            "schema": HOSTS_SCHEMA,
            "records": {key: record.as_dict() for key, record in records.items()},
        }
        payload = json.dumps(document, indent=2, ensure_ascii=True) + "\n"
        descriptor, temporary = tempfile.mkstemp(
            prefix=".hosts-", suffix=".tmp", dir=str(self.directory)
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(payload)
            os.replace(temporary, self._state_path)
        except BaseException:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise


def host_registry_directory(
    scope: str = HOST_SCOPE_PROJECT,
    *,
    project_root: Path | str | None = None,
    home: Path | str | None = None,
    explicit: Path | str | None = None,
) -> Path:
    """Resolve the registry directory for a project-local or machine-wide scope.

    A project scope lives inside the project so checkouts stay isolated; a machine
    scope shares one user home registry across workspaces. Callers that already own a
    path pass `explicit`. Host keys in a shared scope must be derived from canonical
    resource identity (normalized path/project/port), never from a raw checkout-relative
    string.
    """
    if scope not in HOST_SCOPES:
        raise HostError(f"unknown host scope {scope!r}; expected one of {HOST_SCOPES}")
    if explicit is not None:
        if not isinstance(explicit, (str, Path)) or not str(explicit):
            raise HostError("explicit host directory must be a non-empty path")
        return Path(explicit)
    if scope == HOST_SCOPE_PROJECT:
        if project_root is None or not str(project_root):
            raise HostError("project host scope requires project_root")
        return Path(project_root) / ".flowwright" / "hosts"
    base = Path(home) if home is not None else Path.home()
    return base / ".flowwright" / "hosts"


def _lease_active(record: HostRecord | None, now: float) -> bool:
    if record is None or record.lease_token is None:
        return False
    if record.lease_expires_at is None:
        return True
    return record.lease_expires_at > now


def _starting_record(
    *,
    key: str,
    provider: str,
    fingerprint: str,
    owner: str,
    token: str,
    now: float,
    lease_ttl_s: float,
    idle_ttl_s: float,
) -> HostRecord:
    return HostRecord(
        id=uuid.uuid4().hex,
        key=key,
        provider=provider,
        fingerprint=fingerprint,
        state="starting",
        pid=0,
        data={},
        created_at=now,
        last_used_at=now,
        idle_ttl_s=idle_ttl_s,
        lease_owner=owner,
        lease_token=token,
        lease_expires_at=now + lease_ttl_s,
    )


def _spec_fingerprint(spec: Mapping[str, Any]) -> str:
    try:
        canonical = json.dumps(spec, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    except (TypeError, ValueError) as error:
        raise HostError(f"host spec is not JSON serializable: {error}") from error
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
