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

_LOCAL_LOCKS: dict[str, threading.Lock] = {}
_LOCAL_LOCKS_GUARD = threading.Lock()


class HostError(FlowwrightError):
    """The host registry or a host driver could not complete an operation."""


class HostBusyError(HostError):
    """Another Flow currently holds the lease for this host key."""


@dataclasses.dataclass
class HostEndpoint:
    """What `HostDriver.start` reports for a freshly started host."""

    pid: int
    data: dict[str, Any] = dataclasses.field(default_factory=dict)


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
    lease_owner: str | None = None
    lease_token: str | None = None
    lease_expires_at: float | None = None

    def as_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, value: Mapping[str, Any], *, key: str) -> HostRecord:
        try:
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
                lease_owner=value.get("lease_owner"),
                lease_token=value.get("lease_token"),
                lease_expires_at=(
                    None
                    if value.get("lease_expires_at") is None
                    else float(value["lease_expires_at"])
                ),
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
        """Clear the lease; False means this token no longer owned the record."""
        if self._released:
            return False
        self._released = True
        self._stop_event.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.0)
        return self._manager._release(self.key, self.token, keep_alive=keep_alive)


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
                if old is not None:
                    self._stop_quietly(old)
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
                        ready = dataclasses.replace(ready, id=record.id, created_at=record.created_at)
                        records[key] = ready
                if lost:
                    self._stop_quietly(ready)
                    raise HostError(f"host lease for {key!r} was lost while the host started")
                return self._attach_lease(
                    ready,
                    key=key,
                    token=token,
                    owner=owner,
                    lease_ttl_s=lease_ttl_s,
                    reused=False,
                )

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
        owned = False
        now = self._clock()
        with self._state() as records:
            record = records.get(key)
            if record is None or record.lease_token != token:
                return False
            owned = True
            if keep_alive and record.state == "ready":
                records[key] = dataclasses.replace(
                    record,
                    lease_owner=None,
                    lease_token=None,
                    lease_expires_at=None,
                    last_used_at=now,
                )
            else:
                removed = record
                del records[key]
        if removed is not None:
            self._stop(removed)
        return owned

    def _drop_reserved(self, key: str, token: str) -> None:
        try:
            with self._state() as records:
                record = records.get(key)
                if record is not None and record.lease_token == token and record.state == "starting":
                    del records[key]
        except Exception:
            pass

    def _probe(self, record: HostRecord) -> bool:
        try:
            return bool(self.driver.probe(record))
        except Exception:
            return False

    def _stop(self, record: HostRecord) -> None:
        if record.pid <= 0 and record.state == "starting":
            return
        self.driver.stop(record)

    def _stop_quietly(self, record: HostRecord) -> None:
        try:
            self._stop(record)
        except Exception:
            pass

    def stop(self, key: str, *, force: bool = False) -> bool:
        """Stop and forget the host for `key`; refuses an active lease unless forced."""
        now = self._clock()
        removed: HostRecord | None = None
        with self._state() as records:
            record = records.get(key)
            if record is None:
                return False
            if _lease_active(record, now) and not force:
                raise HostBusyError(
                    f"host {key!r} is leased by {record.lease_owner or 'another Flow'}"
                )
            removed = record
            del records[key]
        if removed is not None:
            self._stop(removed)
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
                if expired_lease or idle:
                    candidates.append(record)
                    del records[key]
                elif (
                    record.lease_token is None
                    and record.state == "ready"
                    and record.pid > 0
                ):
                    probes.append(record)
        stopped: list[HostRecord] = []
        for record in candidates:
            if self._stop_candidate(record):
                stopped.append(record)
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
            if self._stop_candidate(record):
                stopped.append(record)
        return stopped

    def _stop_candidate(self, record: HostRecord) -> bool:
        try:
            self._stop(record)
        except Exception:
            with self._state() as records:
                existing = records.get(record.key)
                if existing is None or existing.id == record.id:
                    records[record.key] = dataclasses.replace(
                        record,
                        lease_owner=None,
                        lease_token=None,
                        lease_expires_at=None,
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
