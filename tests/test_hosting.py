from __future__ import annotations

import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from flowwright.hosting import (
    HostBusyError,
    HostDriver,
    HostEndpoint,
    HostError,
    HostManager,
)


class FakeDriver(HostDriver):
    name = "fake-host"

    def __init__(self, state: dict) -> None:
        self.state = state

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
        return SimpleNamespace(pid=record.pid, key=record.key, port=record.data.get("port"))


def driver_state() -> dict:
    return {"next_pid": 0, "alive": set(), "started": [], "stopped": [], "probes": []}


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

    def test_invalid_spec_and_corrupt_registry_report_host_errors(self):
        manager = self.manager()
        with self.assertRaises(HostError):
            manager.acquire("pool", spec={"path": Path("/tmp")})
        with self.assertRaises(HostError):
            manager.acquire("")
        (self.root / "hosts.json").write_text("{not json", encoding="utf-8")
        with self.assertRaises(HostError):
            manager.acquire("pool")


if __name__ == "__main__":
    unittest.main()
