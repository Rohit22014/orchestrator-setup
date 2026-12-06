from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch


script = Path(__file__).parents[1] / "bin" / "photography-runtime-supervisor"
loader = importlib.machinery.SourceFileLoader("photography_runtime_supervisor", str(script))
spec = importlib.util.spec_from_loader(loader.name, loader)
if spec is None:
    raise RuntimeError("cannot load photography-runtime-supervisor")
supervisor = importlib.util.module_from_spec(spec)
loader.exec_module(supervisor)


class TerminationProofTests(unittest.TestCase):
    def check_proof(self, text: str, container_state: str = "exited", owned: bool = True):
        cwd = "/app/tmp/worktrees/MEDIA-03-example"
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "verifier.log"
            log_path.write_text(text)
            then = time.time() - 600
            os.utime(log_path, (then, then))
            verifier = {
                "ticket": "MEDIA-03",
                "cwd": cwd,
                "age_seconds": 600,
                "log": supervisor.read_log_health(log_path),
            }
        container = {
            "name": "photography-media-03",
            "workdir": cwd if owned else "/elsewhere",
            "state": container_state,
        }
        return supervisor.high_confidence_proof(verifier, [container])

    def test_automatic_termination_is_opt_in(self) -> None:
        for value, expected in (("", supervisor.ALERT_ONLY), (supervisor.AUTO_TERM, supervisor.AUTO_TERM)):
            with patch.dict(os.environ, {"PHOTOGRAPHY_RUNTIME_SUPERVISOR_MODE": value}):
                self.assertEqual(supervisor.supervisor_mode(), expected)

    def test_retries_before_failure_do_not_count(self) -> None:
        self.assertIsNone(self.check_proof("ECONNREFUSED\n" * 3 + "RUNTIME_FAILED\n"))

    def test_preceding_success_does_not_count_after_failure(self) -> None:
        self.assertIsNone(
            self.check_proof("RUNTIME_COMPREHENSIVE_PASSED\nRUNTIME_LEAK_CHECK_PASS\nRUNTIME_FAILED\n")
        )

    def test_failure_and_later_retries_require_proven_stopped_containers(self) -> None:
        log = "RUNTIME_FAILED\n" + "ECONNREFUSED\n" * 3
        self.assertIsNotNone(self.check_proof(log))
        for state in ("running", "restarting", "paused", ""):
            with self.subTest(state=state):
                self.assertIsNone(self.check_proof(log, container_state=state))
        self.assertIsNone(self.check_proof(log, owned=False))
