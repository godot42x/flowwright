from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from flowwright.hosting import (
    HOST_OWNERSHIP_EXTERNAL,
    HOST_OWNERSHIP_OWNED,
    HostBusyError,
    HostConflictError,
    HostDiscovery,
    HostDriver,
    HostEndpoint,
    HostError,
    HostManager,
    format_lease_owner,
    host_registry_directory,
    parse_lease_owner,
)


class FakeDriver(HostDriver):
    name = "fake-host"

    def __init__(self, state: dict) -> None:
        self.state = state

    def discover(self, key: str, spec):
        self.state["discovered"].append((key, dict(spec)))
        return self.state.get("discovery")

    def start(self, key: str, spec) -> HostEndpoint:
        self.state["next_pid"] += 1
        pid = self.state["next_pid"]
        self.state["alive"].add(pid)
        self.state["started"].append((key, dict(spec), pid))
        return HostEndpoint(pid, {"spec": dict(spec), "port": pid + 1000})

    def probe(self, record) -> bool:
        self.state["probes"].append(record.pid)
        return record.pid in self.state["alive"]

    def stop(self, record) -> None:
        self.state["stopped"].append(record.pid)
        self.state["alive"].discard(record.pid)

    def attach(self, record):
        self.state["attached"].append(record.pid)
        return SimpleNamespace(pid=record.pid, key=record.key, port=record.data.get("port"))

    def detach(self, record) -> None:
        self.state["detached"].append(record.pid)


def driver_state() -> dict:
    return {
        "next_pid": 0,
        "alive": set(),
        "started": [],
        "stopped": [],
        "probes": [],
        "discovered": [],
        "attached": [],
        "detached": [],
        "discovery": None,
    }


class HostManagerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.now = 1000.0
        self.state = driver_state()

    def manager(self, *, auto_renew: bool = False) -> HostManager:
        return HostManager(
            self.root,
            FakeDriver(self.state),
            clock=lambda: self.now,
            auto_renew=auto_renew,
        )

    def test_reuses_a_kept_host_across_managers_and_stops_on_release(self):
        first = self.manager()
        lease = first.acquire("pool", spec={"mode": "headless"})
        self.assertFalse(lease.reused)
        self.assertEqual(lease.session.pid, 1)
        self.assertEqual(lease.record.state, "ready")
        self.assertTrue(lease.release(keep_alive=True))
        self.assertEqual(len(self.state["stopped"]), 0)
        stored = first.records()
        self.assertEqual([(record.key, record.pid) for record in stored], [("pool", 1)])
        self.assertIsNone(stored[0].lease_token)

        second = self.manager()
        reused = second.acquire("pool", spec={"mode": "headless"})
        self.assertTrue(reused.reused)
        self.assertEqual(reused.session.pid, 1)
        self.assertEqual(len(self.state["started"]), 1)
        self.assertTrue(reused.release(keep_alive=False))
        self.assertEqual(self.state["stopped"], [1])
        self.assertEqual(second.records(), [])

    def test_fingerprint_mismatch_replaces_the_record_and_override_is_honored(self):
        first = self.manager()
        lease = first.acquire("pool", spec={"mode": "headless"})
        self.assertEqual(lease.session.pid, 1)
        lease.release(keep_alive=True)

        replaced = first.acquire("pool", spec={"mode": "windowed"})
        self.assertFalse(replaced.reused)
        self.assertEqual(replaced.session.pid, 2)
        self.assertEqual(self.state["stopped"], [1])
        replaced.release(keep_alive=False)

        lease = first.acquire("pool", spec={"page": "Widgets"}, fingerprint="identity")
        self.assertEqual(lease.session.pid, 3)
        lease.release(keep_alive=True)
        other_page = first.acquire("pool", spec={"page": "Editor"}, fingerprint="identity")
        self.assertTrue(other_page.reused)
        self.assertEqual(other_page.session.pid, 3)
        other_page.release(keep_alive=False)

    def test_busy_lease_rejects_or_waits_for_release(self):
        first = self.manager()
        lease = first.acquire("pool")
        second = self.manager()
        with self.assertRaises(HostBusyError):
            second.acquire("pool")

        released = threading.Event()

        def release_later() -> None:
            time.sleep(0.1)
            lease.release(keep_alive=True)
            released.set()

        thread = threading.Thread(target=release_later)
        thread.start()
        waited = second.acquire("pool", wait_timeout_s=2.0)
        thread.join(timeout=2.0)
        self.assertTrue(released.is_set())
        self.assertTrue(waited.reused)
        self.assertEqual(waited.session.pid, 1)
        waited.release(keep_alive=False)

    def test_expired_lease_is_reclaimed_and_stale_owner_cannot_release(self):
        first = self.manager()
        lease = first.acquire("pool", lease_ttl_s=10.0)
        self.now += 11.0
        second = self.manager()
        reclaimed = second.acquire("pool", lease_ttl_s=10.0)
        self.assertTrue(reclaimed.reused)
        self.assertEqual(reclaimed.session.pid, 1)
        self.assertFalse(lease.release(keep_alive=False))
        self.assertFalse(lease.touch())
        reclaimed.release(keep_alive=False)

    def test_touch_renews_an_unrenewed_lease(self):
        first = self.manager()
        lease = first.acquire("pool", lease_ttl_s=10.0)
        self.now += 6.0
        self.assertTrue(lease.touch())
        self.now += 5.0
        second = self.manager()
        with self.assertRaises(HostBusyError):
            second.acquire("pool", lease_ttl_s=10.0)
        lease.release(keep_alive=False)

    def test_dead_host_is_replaced_on_acquire_and_reaped_by_sweep(self):
        first = self.manager()
        lease = first.acquire("pool")
        lease.release(keep_alive=True)
        self.state["alive"].discard(1)
        replaced = first.acquire("pool")
        self.assertFalse(replaced.reused)
        self.assertEqual(replaced.session.pid, 2)
        self.assertIn(1, self.state["stopped"])
        replaced.release(keep_alive=True)

        self.state["alive"].discard(2)
        stopped = first.sweep()
        self.assertEqual([record.pid for record in stopped], [2])
        self.assertEqual(first.records(), [])

    def test_idle_host_expires_and_stop_refuses_active_leases(self):
        first = self.manager()
        lease = first.acquire("pool", idle_ttl_s=20.0)
        with self.assertRaises(HostBusyError):
            first.stop("pool")
        lease.release(keep_alive=True)
        self.now += 21.0
        stopped = first.sweep()
        self.assertEqual([record.pid for record in stopped], [1])
        self.assertEqual(first.records(), [])

        active = first.acquire("pool")
        forced = first.stop("pool", force=True)
        self.assertTrue(forced)
        self.assertEqual(self.state["stopped"][-1], active.session.pid)
        self.assertFalse(active.release(keep_alive=False))

    def test_heartbeat_renews_until_release(self):
        manager = HostManager(
            self.root,
            FakeDriver(self.state),
            auto_renew=True,
        )
        lease = manager.acquire("pool", lease_ttl_s=0.3)
        time.sleep(0.25)
        with self.assertRaises(HostBusyError):
            HostManager(self.root, FakeDriver(self.state), auto_renew=False).acquire("pool")
        lease.release(keep_alive=False)
        self.assertFalse(lease.touch())

    def test_slow_start_renews_starting_lease_and_blocks_duplicate_start(self):
        started = threading.Event()
        release_start = threading.Event()
        state = self.state

        class SlowDriver(FakeDriver):
            def start(self, key: str, spec):
                started.set()
                if not release_start.wait(timeout=5.0):
                    raise HostError("test did not release slow start")
                return super().start(key, spec)

        manager = HostManager(
            self.root,
            SlowDriver(state),
            auto_renew=True,
        )
        box: dict[str, object] = {}

        def run_acquire() -> None:
            try:
                box["lease"] = manager.acquire(
                    "slow-editor", spec={"mode": "editor"}, lease_ttl_s=0.3
                )
            except BaseException as error:  # pragma: no cover - reported below
                box["error"] = error

        worker = threading.Thread(target=run_acquire)
        worker.start()
        self.assertTrue(started.wait(timeout=2.0))
        time.sleep(0.7)
        other = HostManager(
            self.root,
            FakeDriver(self.state),
            auto_renew=False,
        )
        with self.assertRaises(HostBusyError):
            other.acquire("slow-editor", spec={"mode": "editor"}, lease_ttl_s=0.3)
        self.assertEqual(self.state["started"], [])
        release_start.set()
        worker.join(timeout=5.0)
        self.assertFalse(worker.is_alive())
        self.assertNotIn("error", box)
        lease = box["lease"]
        self.assertEqual(lease.session.pid, 1)
        self.assertFalse(lease.reused)
        self.assertEqual(len(self.state["started"]), 1)
        stored = manager.records()
        self.assertEqual([(record.state, record.pid) for record in stored], [("ready", 1)])
        lease.release(keep_alive=False)
        self.assertEqual(self.state["stopped"], [1])

    def test_failed_start_drops_starting_reservation_and_stops_heartbeat(self):
        class FailingDriver(FakeDriver):
            def start(self, key: str, spec):
                time.sleep(0.25)
                raise HostError("editor failed to start")

        manager = HostManager(
            self.root,
            FailingDriver(self.state),
            auto_renew=True,
        )
        with self.assertRaises(HostError):
            manager.acquire("failing-editor", lease_ttl_s=0.15)
        self.assertEqual(manager.records(), [])
        time.sleep(0.25)
        self.assertEqual(manager.records(), [])

    def test_external_host_is_adopted_and_only_detached_on_release_stop_and_sweep(self):
        self.state["alive"].add(77)
        self.state["discovery"] = HostDiscovery(pid=77, data={"port": 1777})
        manager = self.manager()
        lease = manager.acquire("editor", spec={"project": "demo"}, idle_ttl_s=20.0)
        self.assertTrue(lease.reused)
        self.assertTrue(lease.external)
        self.assertFalse(lease.owned)
        self.assertEqual(lease.ownership, HOST_OWNERSHIP_EXTERNAL)
        self.assertEqual(lease.record.ownership, HOST_OWNERSHIP_EXTERNAL)
        self.assertEqual(lease.record.pid, 77)
        self.assertEqual(lease.session.pid, 77)
        self.assertEqual(self.state["started"], [])
        self.assertEqual(self.state["discovered"], [("editor", {"project": "demo"})])
        self.assertEqual(self.state["attached"], [77])
        self.assertTrue(lease.release(keep_alive=True))
        stored = manager.records()
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0].ownership, HOST_OWNERSHIP_EXTERNAL)
        self.assertIsNone(stored[0].lease_token)
        self.assertEqual(self.state["detached"], [])

        other = self.manager()
        reused = other.acquire("editor", spec={"project": "demo"}, idle_ttl_s=20.0)
        self.assertTrue(reused.reused)
        self.assertEqual(reused.record.ownership, HOST_OWNERSHIP_EXTERNAL)
        self.assertEqual(len(self.state["discovered"]), 1)
        self.assertTrue(reused.release(keep_alive=False))
        self.assertEqual(self.state["detached"], [77])
        self.assertEqual(self.state["stopped"], [])
        self.assertIn(77, self.state["alive"])
        self.assertEqual(other.records(), [])

        stopped = manager.acquire("editor", spec={"project": "demo"}, idle_ttl_s=20.0)
        stopped.release(keep_alive=True)
        self.assertTrue(manager.stop("editor"))
        self.assertEqual(self.state["detached"], [77, 77])
        self.assertEqual(self.state["stopped"], [])
        self.assertIn(77, self.state["alive"])

        idle = manager.acquire("editor", spec={"project": "demo"}, idle_ttl_s=20.0)
        idle.release(keep_alive=True)
        self.now += 21.0
        swept = manager.sweep()
        self.assertEqual([record.pid for record in swept], [77])
        self.assertEqual(self.state["detached"], [77, 77, 77])
        self.assertEqual(self.state["stopped"], [])
        self.assertIn(77, self.state["alive"])
        self.assertEqual(manager.records(), [])

    def test_non_adoptable_existing_instance_is_a_conflict_without_duplicate_start(self):
        self.state["alive"].add(88)
        self.state["discovery"] = HostDiscovery(
            pid=88,
            adoptable=False,
            reason="another project owns this editor instance",
        )
        manager = self.manager()
        with self.assertRaises(HostConflictError) as caught:
            manager.acquire("editor", spec={"project": "demo"})
        self.assertIsInstance(caught.exception, HostError)
        self.assertEqual(caught.exception.key, "editor")
        self.assertEqual(caught.exception.pid, 88)
        self.assertIn("already occupied", str(caught.exception))
        self.assertIn("another project owns", str(caught.exception))
        self.assertEqual(self.state["started"], [])
        self.assertEqual(self.state["stopped"], [])
        self.assertEqual(self.state["detached"], [])
        self.assertIn(88, self.state["alive"])
        self.assertEqual(manager.records(), [])

    def test_registry_scope_directories_and_manager_factory(self):
        project = self.root / "project"
        home = self.root / "home"
        explicit = self.root / "custom-hosts"
        self.assertEqual(
            host_registry_directory("project", project_root=project),
            project / ".flowwright" / "hosts",
        )
        self.assertEqual(
            host_registry_directory("machine", home=home),
            home / ".flowwright" / "hosts",
        )
        self.assertEqual(
            host_registry_directory("machine", explicit=explicit, home=home),
            explicit,
        )
        with self.assertRaises(HostError):
            host_registry_directory("unknown")
        with self.assertRaises(HostError):
            host_registry_directory("project")
        project_manager = HostManager.for_scope(
            "project",
            FakeDriver(self.state),
            project_root=project,
            clock=lambda: self.now,
            auto_renew=False,
        )
        lease = project_manager.acquire("pool")
        lease.release(keep_alive=False)
        self.assertTrue((project / ".flowwright" / "hosts" / "hosts.json").is_file())
        machine_manager = HostManager.for_scope(
            "machine",
            FakeDriver(self.state),
            home=home,
            clock=lambda: self.now,
            auto_renew=False,
        )
        self.assertEqual(machine_manager.directory, home / ".flowwright" / "hosts")

    def test_stale_starting_record_is_replaced_without_leaking_a_process(self):
        fingerprint = hashlib.sha256(b"{}").hexdigest()
        stale = {
            "schema": "flowwright.hosts/v1",
            "records": {
                "pool": {
                    "id": "stale-start",
                    "key": "pool",
                    "provider": "fake-host",
                    "fingerprint": fingerprint,
                    "state": "starting",
                    "pid": 0,
                    "data": {},
                    "created_at": 1.0,
                    "last_used_at": 1.0,
                    "idle_ttl_s": 600.0,
                    "ownership": "owned",
                    "lease_owner": "dead-owner",
                    "lease_token": "dead-token",
                    "lease_expires_at": 2.0,
                }
            },
        }
        (self.root / "hosts.json").write_text(json.dumps(stale), encoding="utf-8")
        manager = self.manager()
        lease = manager.acquire("pool")
        self.assertFalse(lease.reused)
        self.assertEqual(lease.ownership, HOST_OWNERSHIP_OWNED)
        self.assertEqual(lease.session.pid, 1)
        self.assertEqual(len(self.state["started"]), 1)
        self.assertEqual(self.state["stopped"], [])
        self.assertEqual([record.state for record in manager.records()], ["ready"])
        lease.release(keep_alive=False)
        self.assertEqual(self.state["stopped"], [1])

    def test_two_processes_coordinate_a_busy_lease_and_reuse(self):
        package_root = Path(__file__).resolve().parents[1]
        manager = self.manager()
        lease = manager.acquire("pool", spec={"mode": "shared"}, lease_ttl_s=10.0)
        marker = self.root / "child-started"
        script = """
import json
import sys
from pathlib import Path
from flowwright.hosting import HostDriver, HostManager

class Driver(HostDriver):
    name = "fake-host"

    def start(self, key, spec):
        raise HostError("child must not start a duplicate host")

    def probe(self, record):
        return True

    def stop(self, record):
        raise HostError("child must not stop a reused host")

    def attach(self, record):
        return {"pid": record.pid, "key": record.key}

from flowwright.hosting import HostError
Path(sys.argv[2]).write_text("started", encoding="utf-8")
manager = HostManager(Path(sys.argv[1]), Driver(), auto_renew=False)
child = manager.acquire("pool", spec={"mode": "shared"}, wait_timeout_s=8.0)
print(json.dumps({"pid": child.session["pid"], "reused": child.reused, "ownership": child.ownership}))
child.release(keep_alive=True)
"""
        env = dict(os.environ)
        existing = env.get("PYTHONPATH")
        env["PYTHONPATH"] = str(package_root) + (os.pathsep + existing if existing else "")
        process = subprocess.Popen(
            [sys.executable, "-c", script, str(self.root), str(marker)],
            cwd=str(package_root),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        deadline = time.monotonic() + 4.0
        while not marker.is_file() and time.monotonic() < deadline:
            time.sleep(0.02)
        time.sleep(0.15)
        lease.release(keep_alive=True)
        stdout, stderr = process.communicate(timeout=10.0)
        self.assertEqual(process.returncode, 0, stderr)
        child = json.loads(stdout)
        self.assertTrue(child["reused"])
        self.assertEqual(child["pid"], 1)
        self.assertEqual(child["ownership"], HOST_OWNERSHIP_OWNED)
        self.assertEqual(len(self.state["started"]), 1)
        self.assertEqual(self.state["stopped"], [])
        self.assertEqual(manager.records()[0].pid, 1)

    def test_invalid_spec_and_corrupt_registry_report_host_errors(self):
        manager = self.manager()
        with self.assertRaises(HostError):
            manager.acquire("pool", spec={"path": Path("/tmp")})
        with self.assertRaises(HostError):
            manager.acquire("")
        (self.root / "hosts.json").write_text("{not json", encoding="utf-8")
        with self.assertRaises(HostError):
            manager.acquire("pool")


class PreStopGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.now = 1000.0
        self.state = driver_state()
        self.refusals: list[str] = []
        driver = self.guarded_driver()

    def guarded_driver(self):
        refusals = self.refusals

        class GuardedDriver(FakeDriver):
            def pre_stop(self, record):
                if refusals:
                    return refusals.pop(0)
                return None

        return GuardedDriver(self.state)

    def manager(self) -> HostManager:
        return HostManager(
            self.root,
            self.guarded_driver(),
            clock=lambda: self.now,
            auto_renew=False,
        )

    def test_explicit_stop_refusal_keeps_record_with_reason_and_retries(self):
        manager = self.manager()
        lease = manager.acquire("pool")
        lease.release(keep_alive=True)
        self.refusals.append("user has unsaved edits")
        self.assertFalse(manager.stop("pool"))
        records = manager.records()
        self.assertEqual([(record.pid, record.keep_reason) for record in records], [
            (1, "user has unsaved edits"),
        ])
        self.assertEqual(self.state["stopped"], [])
        self.assertIn(1, self.state["alive"])

        self.assertTrue(manager.stop("pool"))
        self.assertEqual(manager.records(), [])
        self.assertEqual(self.state["stopped"], [1])

    def test_idle_sweep_refusal_keeps_record_and_later_sweep_stops(self):
        manager = self.manager()
        lease = manager.acquire("pool", idle_ttl_s=20.0)
        lease.release(keep_alive=True)
        self.now += 21.0
        self.refusals.append("pre-existing user dirty package")
        self.assertEqual(manager.sweep(), [])
        records = manager.records()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].keep_reason, "pre-existing user dirty package")
        self.assertEqual(self.state["stopped"], [])

        self.assertEqual([record.pid for record in manager.sweep()], [1])
        self.assertEqual(manager.records(), [])
        self.assertEqual(self.state["stopped"], [1])

    def test_expired_lease_sweep_refusal_clears_lease_and_keeps_record(self):
        manager = self.manager()
        lease = manager.acquire("pool", lease_ttl_s=10.0)
        self.now += 11.0
        self.refusals.append("waiting for human")
        self.assertEqual(manager.sweep(), [])
        records = manager.records()
        self.assertEqual([(record.pid, record.keep_reason) for record in records], [
            (1, "waiting for human"),
        ])
        self.assertIsNone(records[0].lease_token)
        self.assertEqual(self.state["stopped"], [])
        self.assertTrue(manager.stop("pool"))
        self.assertEqual(self.state["stopped"], [1])

    def test_guard_failure_refuses_stop_and_external_hosts_skip_guard(self):
        class BrokenGuard(FakeDriver):
            def pre_stop(self, record):
                raise RuntimeError("bridge unavailable")

        manager = HostManager(
            self.root, BrokenGuard(self.state), clock=lambda: self.now, auto_renew=False
        )
        lease = manager.acquire("pool")
        lease.release(keep_alive=True)
        self.assertFalse(manager.stop("pool"))
        self.assertIn("pre-stop guard failed", manager.records()[0].keep_reason)
        self.assertEqual(self.state["stopped"], [])

        self.state["alive"].add(77)
        self.state["discovery"] = HostDiscovery(pid=77, data={"port": 1777})
        external = manager.acquire("editor", spec={"project": "demo"}, idle_ttl_s=20.0)
        self.assertTrue(external.external)
        external.release(keep_alive=True)
        self.now += 21.0
        swept = manager.sweep()
        self.assertIn(77, [record.pid for record in swept])
        self.assertEqual(self.state["stopped"], [])
        self.assertIn(77, self.state["alive"])


class LeaseOwnerTests(unittest.TestCase):
    def test_formats_cli_and_batch_owners_with_pid_and_flow(self):
        self.assertEqual(
            format_lease_owner("cli", 1234, "console.root"),
            "cli:pid=1234:flow=console.root",
        )
        self.assertEqual(
            format_lease_owner(
                "console", 4321, "console.live",
                job_id="batch-1", flow_index=2, flow_total=5,
            ),
            "console:pid=4321:job=batch-1:flow=2/5:console.live",
        )
        self.assertEqual(
            format_lease_owner("console", 4321, manual=True),
            "console:pid=4321:manual",
        )

    def test_parses_structured_owner_fields(self):
        parsed = parse_lease_owner(
            "console:pid=4321:job=batch-1:flow=2/5:console.live"
        )
        self.assertEqual(parsed, {
            "origin": "console",
            "raw": "console:pid=4321:job=batch-1:flow=2/5:console.live",
            "pid": 4321,
            "job_id": "batch-1",
            "flow_index": 2,
            "flow_total": 5,
            "flow_id": "console.live",
        })
        self.assertEqual(parse_lease_owner("worker-1"), {
            "origin": "worker-1", "raw": "worker-1",
        })
        self.assertIsNone(parse_lease_owner(None))
        self.assertIsNone(parse_lease_owner("  "))


if __name__ == "__main__":
    unittest.main()
