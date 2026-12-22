from __future__ import annotations

import signal
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

from flowwright import process_control
from flowwright.process_control import (
    new_process_group_kwargs,
    signal_process_tree,
    terminate_process_id,
    terminate_process_tree,
)


class ProcessControlTests(unittest.TestCase):
    def test_new_process_group_kwargs_match_platform(self):
        with mock.patch.object(process_control, "_is_windows", return_value=True), \
                mock.patch.object(
                    process_control.subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200, create=True
                ):
            self.assertEqual(new_process_group_kwargs(), {"creationflags": 0x200})
        with mock.patch.object(process_control, "_is_windows", return_value=False):
            self.assertEqual(new_process_group_kwargs(), {"start_new_session": True})

    def test_windows_termination_asks_taskkill_tree_then_force(self):
        process = mock.Mock()
        process.poll.return_value = None
        process.wait.return_value = 0
        calls = []

        def run(arguments, **_kwargs):
            calls.append(arguments)
            return mock.Mock(returncode=0 if "/F" not in arguments else 1)

        with mock.patch.object(process_control, "_is_windows", return_value=True), \
                mock.patch.object(process_control.subprocess, "run", side_effect=run):
            self.assertEqual(terminate_process_tree(process, timeout_s=1), 0)
        self.assertEqual(calls, [["taskkill", "/PID", str(process.pid), "/T"]])

        calls.clear()

        def refuse_graceful(arguments, **_kwargs):
            calls.append(arguments)
            return mock.Mock(returncode=1)

        with mock.patch.object(process_control, "_is_windows", return_value=True), \
                mock.patch.object(process_control.subprocess, "run", side_effect=refuse_graceful):
            self.assertEqual(terminate_process_tree(process, timeout_s=1), 0)
        self.assertEqual(calls, [
            ["taskkill", "/PID", str(process.pid), "/T"],
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
        ])

    def test_windows_termination_falls_back_to_process_terminate(self):
        process = mock.Mock()
        process.poll.return_value = None
        process.wait.return_value = 7
        with mock.patch.object(process_control, "_is_windows", return_value=True), \
                mock.patch.object(
                    process_control.subprocess, "run",
                    side_effect=FileNotFoundError("taskkill"),
                ):
            self.assertEqual(terminate_process_tree(process, timeout_s=1), 7)
        process.terminate.assert_not_called()

        process.wait.side_effect = [subprocess.TimeoutExpired(["taskkill"], 1), 7]
        with mock.patch.object(process_control, "_is_windows", return_value=True), \
                mock.patch.object(
                    process_control.subprocess, "run",
                    side_effect=FileNotFoundError("taskkill"),
                ):
            self.assertEqual(terminate_process_tree(process, timeout_s=1), 7)
        process.terminate.assert_called_once_with()

    def test_signal_and_termination_use_real_process_group(self):
        process = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **new_process_group_kwargs(),
        )
        try:
            signal_process_tree(process, signal.SIGTERM)
            code = process.wait(timeout=5)
            self.assertIsNotNone(code)
            self.assertNotEqual(code, 0)
        finally:
            if process.poll() is None:
                terminate_process_tree(process, timeout_s=1)

        process = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **new_process_group_kwargs(),
        )
        started = time.monotonic()
        try:
            code = terminate_process_tree(process, timeout_s=2)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=2)
        self.assertIsNotNone(code)
        self.assertLess(time.monotonic() - started, 5)

    def test_terminate_process_id_stops_an_unowned_group_leader(self):
        self.assertFalse(terminate_process_id(0))
        process = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **new_process_group_kwargs(),
        )
        try:
            results: list[bool] = []
            thread = threading.Thread(
                target=lambda: results.append(terminate_process_id(process.pid, timeout_s=2))
            )
            thread.start()
            self.assertIsNotNone(process.wait(timeout=5))
            thread.join(timeout=5)
            self.assertEqual(results, [True])
        finally:
            if process.poll() is None:
                terminate_process_tree(process, timeout_s=1)

    def test_signal_after_exit_is_a_noop(self):
        process = mock.Mock()
        process.poll.return_value = 0
        signal_process_tree(process, signal.SIGTERM)
        process.send_signal.assert_not_called()


if __name__ == "__main__":
    unittest.main()
