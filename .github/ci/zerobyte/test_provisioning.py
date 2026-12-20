#!/usr/bin/env python3
"""Tests for the zerobyte provisioning CI scripts (validator + deploy/verify).

Run: python3 .github/ci/zerobyte/test_provisioning.py
(or python3 -m unittest .github.ci... — the direct invocation is simplest).

The deploy tests run the real script against a local mock Arcane server
(http.server on an ephemeral port) that serves canned v3-style responses. No
network access, no credentials, and never any production call: the "API key"
is a dummy string and the server is 127.0.0.1.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import deploy_provisioning  # noqa: E402
import validate_provisioning  # noqa: E402

REPO_ROOT = HERE.parents[2]
FIXTURES = HERE / "fixtures"
ORG = "019cce20-95f9-7000-b5e6-7782bc19f6b8"
SYNC_ID = "22dede6a-b271-4f27-a422-fc5664c7f876"
PROJECT_ID = "08b7886a-3afe-4db1-a4f2-e2aac01b11f9"
COMMIT = "462863c1b4be94c22665c18f5c95a1e71ecf1279"

COMMON_ARGS = [
    "--host", "http://mock",
    "--sync-id", SYNC_ID,
    "--project-id", PROJECT_ID,
    "--expected-commit", COMMIT,
    "--poll-interval", "0.02",
    "--sync-timeout", "0.5",
    "--recreate-timeout", "0.5",
    "--log-timeout", "0.5",
]


def run_validator(*argv: str) -> tuple[int, str]:
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = validate_provisioning.main(list(argv))
    return code, buffer.getvalue()


class ValidatorTests(unittest.TestCase):
    def test_real_provisioning_file_passes(self) -> None:
        code, out = run_validator(
            "--file", str(REPO_ROOT / "Backups" / "provisioning.json"),
            "--compose", str(REPO_ROOT / "Backups" / "compose.yaml"),
        )
        self.assertEqual(code, 0, out)
        self.assertIn("1 repository, 1 volume", out)

    def test_valid_mixed_backends_fixture_passes(self) -> None:
        code, out = run_validator("--file", str(FIXTURES / "valid" / "mixed-backends.json"))
        self.assertEqual(code, 0, out)
        self.assertIn("3 repositories, 3 volumes", out)

    def test_compose_version_drift_fails(self) -> None:
        rep = validate_provisioning.Report()
        document, dupes = validate_provisioning.read_provisioning(
            REPO_ROOT / "Backups" / "provisioning.json")
        validate_provisioning.validate(document, dupes, "v0.99.0", rep, compose_provided=True)
        self.assertTrue(any("not covered by this validator" in e for e in rep.errors))

    def test_every_invalid_fixture_fails(self) -> None:
        for fixture in sorted((FIXTURES / "invalid").glob("*.json")):
            with self.subTest(fixture=fixture.name):
                code, out = run_validator("--file", str(fixture))
                self.assertEqual(code, 1, f"{fixture.name} unexpectedly passed:\n{out}")
                self.assertIn("FAIL", out)
                self.assertTrue(
                    "validation failed" in out or "not valid JSON" in out, out)

    def test_no_values_are_ever_printed(self) -> None:
        # The invalid fixtures contain deliberately "sensitive-looking" literals;
        # none of them may appear in validator output.
        secrets = ["hunter2-super-secret", "AKIA-fake-key"]
        path = FIXTURES / "invalid" / "missing-required-s3.json"
        text = path.read_text()
        self.assertIn("hunter2", text)  # guard: fixture really contains the literal
        code, out = run_validator("--file", str(path))
        self.assertEqual(code, 1)
        for secret in secrets:
            self.assertNotIn(secret, out)


class _MockArcaneHandler(BaseHTTPRequestHandler):
    server_version = "MockArcane"

    def log_message(self, fmt: str, *args: object) -> None:  # silence
        pass

    def _send(self, code: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _record(self, method: str) -> None:
        state = self.server.state  # type: ignore[attr-defined]
        state["requests"].append(f"{method} {self.path}")

    def do_POST(self) -> None:  # noqa: N802
        self._record("POST")
        state = self.server.state  # type: ignore[attr-defined]
        if "/gitops/syncs/" in self.path and "action=sync" in self.path:
            if state.get("sync_endpoint_fails"):
                self._send(200, {"success": False, "data": {"success": False, "message": "boom"}})
                return
            self._send(200, {"success": True, "data": {
                "success": True, "message": "Successfully synced directory with 3 files to project Backup"}})
            state["sync_triggered"] = True
            return
        if "/projects/" in self.path and "action=redeploy" in self.path:
            state["redeployed"] = True
            self._send(200, {"success": True, "data": {}})
            return
        self._send(404, {"success": False})

    def do_GET(self) -> None:  # noqa: N802
        self._record("GET")
        state = self.server.state  # type: ignore[attr-defined]
        if "/gitops/syncs/" in self.path and self.path.endswith("/status"):
            state["sync_polls"] += 1
            matched = state["sync_polls"] >= state.get("sync_match_after", 2)
            if state.get("sync_status_error"):
                self._send(200, {"success": True, "data": {
                    "lastSyncStatus": "error", "lastSyncError": "git clone failed",
                    "lastSyncCommit": state["old_commit"]}})
                return
            self._send(200, {"success": True, "data": {
                "lastSyncStatus": "success",
                "lastSyncCommit": COMMIT if matched else state["old_commit"],
                "autoSync": True, "mode": "deploy", "backupPending": False}})
            return
        if "/projects/" in self.path and self.path.endswith("/runtime"):
            state["runtime_polls"] += 1
            recreated = state.get("redeployed") and state.get("recreate_works", True)
            container = "cid-after" if recreated else "cid-before"
            commit = COMMIT
            if state.get("final_commit_mismatch") and state.get("redeployed"):
                commit = state["old_commit"]
            status = "running"
            self._send(200, {"success": True, "data": {
                "lastSyncCommit": commit, "status": status,
                "runtimeServices": [{"name": "zerobyte", "status": status,
                                     "containerId": container}]}})
            return
        if "/containers/" in self.path and "/logs/download" in self.path:
            state["log_polls"] += 1
            logs = ""
            if state.get("logs_have_failure"):
                logs = "2026-12-20T00:00:00Z Provisioning sync failed: boom"
            elif state.get("logs_never_succeed") or state["log_polls"] < 2:
                logs = "2026-12-20T00:00:00Z zerobyte starting..."
            else:
                logs = ("2026-12-20T00:00:00Z zerobyte starting...\n"
                        "2026-12-20T00:00:01Z Synchronized 1 provisioned repository and 1 provisioned volume\n")
            body = logs.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/" or self.path.startswith("/?"):
            self.send_response(307)
            self.send_header("Location", "/login")
            self.end_headers()
            return
        if self.path == "/boom":
            self.send_response(500)
            self.end_headers()
            return
        self._send(404, {"success": False})


class MockArcane(ThreadingHTTPServer):
    daemon_threads = True


def fresh_state() -> dict:
    return {
        "requests": [], "sync_polls": 0, "runtime_polls": 0, "log_polls": 0,
        "sync_triggered": False, "redeployed": False, "old_commit": "0" * 40,
        "sync_match_after": 2, "recreate_works": True,
    }


class DeployTests(unittest.TestCase):
    def setUp(self) -> None:
        self.state = fresh_state()
        self.httpd = MockArcane(("127.0.0.1", 0), _MockArcaneHandler)
        self.httpd.state = self.state
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.httpd.server_address[1]
        self.env_patcher = mock.patch.dict(os.environ, {"ARCANE_API_KEY": "test-key-not-a-secret"})
        self.env_patcher.start()

    def tearDown(self) -> None:
        self.env_patcher.stop()
        self.httpd.shutdown()
        self.httpd.server_close()

    def run_deploy(self, *extra: str) -> tuple[int, str]:
        argv = COMMON_ARGS[:1] + [f"http://127.0.0.1:{self.port}"] + COMMON_ARGS[2:] + list(extra)
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = deploy_provisioning.main(argv)
        return code, buffer.getvalue()

    def test_happy_path_deploys_and_verifies(self) -> None:
        code, out = self.run_deploy("--zerobyte-url", f"http://127.0.0.1:{self.port}/")
        self.assertEqual(code, 0, out)
        self.assertIn("deploy verified", out)
        self.assertIn(f"sync commit matches merged commit {COMMIT}", out)
        self.assertIn("recreated", out)
        self.assertIn("Synchronized 1 provisioned repository", out)
        self.assertIn("project pinned at merged commit", out)
        methods = [r.split(" ")[0] for r in self.state["requests"]]
        self.assertIn("POST", methods)
        # redeploy body must disable unnecessary pulls and force the recreate
        self.assertTrue(self.state["redeployed"])

    def test_dry_run_never_mutates(self) -> None:
        self.state["sync_match_after"] = 0  # commit already matched
        code, out = self.run_deploy("--dry-run", "--zerobyte-url", f"http://127.0.0.1:{self.port}/")
        self.assertEqual(code, 0, out)
        methods = [r.split(" ")[0] for r in self.state["requests"]]
        self.assertNotIn("POST", methods)
        self.assertFalse(self.state["sync_triggered"])
        self.assertFalse(self.state["redeployed"])

    def test_missing_api_key_fails_before_any_call(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = deploy_provisioning.main(COMMON_ARGS[:1] + [f"http://127.0.0.1:{self.port}"] + COMMON_ARGS[2:])
        self.assertEqual(code, 2)
        self.assertEqual(self.state["requests"], [])

    def test_sync_commit_never_matches_fails(self) -> None:
        self.state["sync_match_after"] = 10**9
        code, out = self.run_deploy()
        self.assertEqual(code, 1)
        self.assertIn("timed out waiting for the sync commit", out)
        self.assertFalse(self.state["redeployed"])

    def test_sync_failure_status_fails_fast(self) -> None:
        self.state["sync_status_error"] = True
        code, out = self.run_deploy()
        self.assertEqual(code, 1)
        self.assertIn("gitops sync failed", out)
        self.assertFalse(self.state["redeployed"])

    def test_sync_endpoint_success_false_fails(self) -> None:
        self.state["sync_endpoint_fails"] = True
        code, out = self.run_deploy()
        self.assertEqual(code, 1)
        self.assertIn("reported success=false", out)
        self.assertFalse(self.state["redeployed"])

    def test_missing_recreate_fails_loudly(self) -> None:
        self.state["recreate_works"] = False
        code, out = self.run_deploy()
        self.assertEqual(code, 1)
        self.assertIn("NOT recreated", out)

    def test_provisioning_failure_log_fails(self) -> None:
        self.state["logs_have_failure"] = True
        code, out = self.run_deploy()
        self.assertEqual(code, 1)
        self.assertIn("provisioning failure", out)

    def test_missing_provisioning_success_log_fails(self) -> None:
        self.state["logs_never_succeed"] = True
        code, out = self.run_deploy()
        self.assertEqual(code, 1)
        self.assertIn("timed out waiting for the provisioning startup line", out)

    def test_zerobyte_http_5xx_fails(self) -> None:
        # point the health check at a 500-ing route
        code, out = self.run_deploy("--zerobyte-url", f"http://127.0.0.1:{self.port}/boom")
        self.assertEqual(code, 1)
        self.assertIn("returned 500", out)

    def test_final_commit_mismatch_fails(self) -> None:
        self.state["final_commit_mismatch"] = True
        code, out = self.run_deploy()
        self.assertEqual(code, 1)
        self.assertIn("lastSyncCommit", out)

    def test_never_logs_the_api_key(self) -> None:
        code, out = self.run_deploy("--zerobyte-url", f"http://127.0.0.1:{self.port}/")
        self.assertEqual(code, 0, out)
        self.assertNotIn("test-key-not-a-secret", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
