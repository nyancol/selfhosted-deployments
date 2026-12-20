#!/usr/bin/env python3
"""unittest coverage for the OpenBao snapshot runner.

Every network dependency is a fake running on loopback (fake OpenBao, fake
Discord, fake restic executable on PATH). No real OpenBao, Pi, Discord, root
token or production data is used — all credentials are dummies. Directories
are temp dirs created per test.
"""

from __future__ import annotations

import gzip
import hashlib
import http.server
import json
import logging
import os
import shutil
import stat
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import runner  # noqa: E402

# Fixed dummy credentials — these must NEVER show up in logs or responses.
WEBHOOK_SECRET = "dummy-webhook-secret"
ROLE_ID = "dummy-role-id"
SECRET_ID = "dummy-secret-id"
FAKE_TOKEN = "fake-token-abc"
RESTIC_PASSWORD = "dummy-restic-pass"
DISCORD_TOKEN = "discord-secret-token"
COMMIT = "a" * 40

GZIP_BODY = gzip.compress(b"fake raft snapshot payload")


def _mode(path: str) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


class _FakeHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length) if length else b""

    def _send(self, status: int, body: bytes, ctype: str = "application/json") -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for key, value in (self.server.extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _handle(self) -> None:
        srv = self.server
        path = self.path.split("?")[0]
        record = {"method": self.command, "path": path, "query": self.path,
                  "is_list": "list=true" in self.path.split("?", 1)[1:],
                  "headers": dict(self.headers), "body": self._read_body()}
        srv.requests.append(record)
        handler = srv.routes.get((self.command, path))
        if handler is None:
            for (method, prefix), h in srv.prefix_routes.items():
                if method == self.command and path.startswith(prefix):
                    handler = h
                    break
                if method == self.command and prefix.endswith("*") \
                        and path.startswith(prefix[:-1]):
                    handler = h
                    break
        if handler is None:
            self._send(404, b'{"error":"fake: no route"}')
            return
        status, body, ctype = handler(record)
        self._send(status, body, ctype or "application/json")

    do_GET = do_POST = do_PUT = do_DELETE = _handle

    def log_message(self, fmt, *args):  # silence fake-server logs
        pass


class FakeService:
    """A tiny recording HTTP server for faking OpenBao or Discord."""

    def __init__(self):
        self.requests: list = []
        self.routes: dict = {}
        self.prefix_routes: dict = {}
        self.extra_headers: dict = {}
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _FakeHandler)
        self.server.requests = self.requests
        self.server.routes = self.routes
        self.server.prefix_routes = self.prefix_routes
        self.server.extra_headers = self.extra_headers
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def url(self, path: str) -> str:
        return "http://127.0.0.1:%d%s" % (self.port, path)

    def record(self, method: str, path: str, fn):
        self.routes[(method, path)] = fn

    def set_extra_headers(self, headers: dict) -> None:
        """Replace the extra response headers (mutates the dict the server
        object holds a reference to)."""
        self.extra_headers.clear()
        self.extra_headers.update(headers)

    @property
    def calls(self, ):
        return self.requests


class LogCapture(logging.Handler):
    def __init__(self):
        super().__init__()
        self.messages: list = []

    def emit(self, record):
        try:
            self.messages.append(record.getMessage())
        except Exception:
            pass

    def text(self) -> str:
        return "\n".join(self.messages)


def make_cfg(snapshots_dir: str, bao_addr: str, **overrides) -> runner.Config:
    env = {
        "BAO_ADDR": bao_addr,
        "SNAPSHOTS_DIR": snapshots_dir,
        "LISTEN_PORT": "0",
        "BAO_ROLE_ID": ROLE_ID,
        "BAO_SECRET_ID": SECRET_ID,
        "OPENBAO_SNAPSHOT_WEBHOOK_SECRET": WEBHOOK_SECRET,
        "OPENBAO_SOURCE_COMMIT": COMMIT,
        "RESTIC_REPOSITORY": "rest:http://192.168.1.121:8000/openbao",
        "RESTIC_PASSWORD": RESTIC_PASSWORD,
        "DISCORD_WEBHOOK_URL": "",
        "OPENBAO_METADATA_INVENTORY": "disabled",
    }
    env.update(overrides)
    return runner.Config(env)


def start_runner(cfg: runner.Config):
    server = runner.build_server(cfg)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def post_snapshot(port: int, bearer: str | None = None, method: str = "POST"):
    url = "http://127.0.0.1:%d/snapshot" % port
    headers = {}
    if bearer is not None:
        headers["Authorization"] = "Bearer %s" % bearer
    req = urllib.request.Request(url, data=b"", method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode() or "{}")


def get_health(port: int, method: str = "GET", path: str = "/health"):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path),
                                 data=b"", method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode() or "{}")


def standard_openbao_routes(bao: FakeService, body: bytes = GZIP_BODY,
                            login_status: int = 200,
                            snapshot_status: int = 200,
                            metadata: dict | None = None,
                            snapshot_delay: float = 0.0):
    """Install the usual OpenBao routes; metadata is the optional inventory map."""
    def login(rec):
        # The fake now enforces the JSON contract instead of accepting
        # everything: a missing/wrong content type must fail the login.
        if "application/json" not in rec["headers"].get("Content-Type", ""):
            return 415, b'{"error":"unsupported media type"}', None
        payload = json.loads(rec["body"].decode())
        assert payload["role_id"] == ROLE_ID and payload["secret_id"] == SECRET_ID
        return login_status, json.dumps(
            {"auth": {"client_token": FAKE_TOKEN, "lease_duration": 900}}).encode(), None

    def snapshot(rec):
        if rec["headers"].get("X-Vault-Token") != FAKE_TOKEN:
            return 403, b'{"error":"permission denied"}', None
        if snapshot_delay:
            time.sleep(snapshot_delay)
        return snapshot_status, body, "application/octet-stream"

    def revoke(rec):
        return 204, b"", None

    bao.record("POST", "/v1/auth/approle/login", login)
    bao.record("GET", "/v1/sys/storage/raft/snapshot", snapshot)
    bao.record("POST", "/v1/auth/token/revoke-self", revoke)
    if metadata is not None:
        def meta_dispatch(rec):
            rel = rec["path"][len("/v1/secret/metadata"):].strip("/")
            if rec["is_list"]:
                # LIST semantics: rel must be an existing folder ("" is root).
                if rel and not any(k.startswith(rel + "/") for k in metadata):
                    return 404, b'{"error":"not found"}', None
                subs = {k if not rel else k[len(rel) + 1:] for k in metadata
                        if not rel or k.startswith(rel + "/")}
                keys = sorted({s.split("/")[0] + ("/" if "/" in s else "")
                               for s in subs})
                return 200, json.dumps({"data": {"keys": keys}}).encode(), None
            # READ semantics: rel must be a leaf with version metadata.
            if rel not in metadata:
                return 404, b'{"error":"not found"}', None
            return 200, json.dumps({"data": {"versions": [
                {"created_time": "2026-01-01T00:00:00Z"}
                for _ in range(metadata[rel])
            ]}}).encode(), None

        def approle_list(rec):
            return 200, json.dumps({"data": {"keys": ["brick-dev", "santa-prod"]}}).encode(), None

        bao.prefix_routes[("GET", "/v1/secret/metadata*")] = meta_dispatch
        bao.record("GET", "/v1/auth/approle/role", approle_list)


def restic_snapshot_json(age_hours: float) -> bytes:
    from datetime import datetime, timedelta
    ts = (runner.utcnow() - timedelta(hours=age_hours)).isoformat()
    return json.dumps([{"time": ts, "id": "deadbeef"}]).encode()


def install_fake_restic(tmp: str, output: bytes, rc: int = 0) -> tuple[str, dict, str]:
    """Create a fake `restic` executable; returns (bin_dir, env, argv_log_path).

    The fake reads its own configuration from a file next to the executable
    (the runner's minimal child environment deliberately passes no extra
    variables), so the test also proves the child receives only allowlisted
    environment variables.
    """
    log_path = os.path.join(tmp, "restic-calls.log")
    envlog_path = os.path.join(tmp, "restic-env.log")
    out_path = os.path.join(tmp, "restic-out.txt")
    rc_path = os.path.join(tmp, "restic-rc.txt")
    with open(out_path, "wb") as f:
        f.write(output)
    with open(rc_path, "w") as f:
        f.write(str(rc))
    bin_dir = os.path.join(tmp, "bin")
    os.makedirs(bin_dir, exist_ok=True)
    script_path = os.path.join(bin_dir, "restic")
    with open(script_path, "w") as f:
        f.write(
            "#!/bin/sh\n"
            'here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)\n'
            '. "$here/config"\n'
            'echo "$@" >> "$FAKE_LOG"\n'
            'printf "restic_password_set=%s\\n" '
            '"$([ -n "$RESTIC_PASSWORD" ] && echo yes || echo no)" >> "$FAKE_LOG"\n'
            'printf "restic_repo_set=%s\\n" '
            '"$([ -n "$RESTIC_REPOSITORY" ] && echo yes || echo no)" >> "$FAKE_LOG"\n'
            'env > "$FAKE_ENVLOG"\n'
            'cat "$FAKE_OUT"\n'
            'exit "$(cat "$FAKE_RC")"\n'
        )
    os.chmod(script_path, 0o755)
    with open(os.path.join(bin_dir, "config"), "w") as f:
        f.write('FAKE_LOG="%s"\nFAKE_OUT="%s"\nFAKE_RC="%s"\nFAKE_ENVLOG="%s"\n'
                % (log_path, out_path, rc_path, envlog_path))
    return bin_dir, {}, log_path


class SnapshotEndpointTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="runner-test-")
        self.auto = os.path.join(self.tmp, "auto")
        self.logs = LogCapture()
        runner.LOG.addHandler(self.logs)
        runner.LOG.setLevel(logging.DEBUG)

    def tearDown(self):
        runner.LOG.removeHandler(self.logs)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _auto_list(self) -> list:
        # auto/ may not exist at all when the runner fails closed pre-mkdir.
        return os.listdir(self.auto) if os.path.isdir(self.auto) else []

    def run_snapshot(self, bao: FakeService, body: bytes = GZIP_BODY,
                     login_status: int = 200, snapshot_status: int = 200,
                     metadata: dict | None = None, **cfg_over):
        standard_openbao_routes(bao, body=body, login_status=login_status,
                                snapshot_status=snapshot_status, metadata=metadata)
        cfg = make_cfg(self.tmp, bao.url(""), **cfg_over)
        server, _thread = start_runner(cfg)
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        return cfg, post_snapshot(server.server_address[1], bearer=WEBHOOK_SECRET)

    def test_missing_auth_401(self):
        bao = FakeService()
        self.addCleanup(bao.stop)
        standard_openbao_routes(bao)
        cfg = make_cfg(self.tmp, bao.url(""))
        server, _t = start_runner(cfg)
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        status, payload = post_snapshot(server.server_address[1], bearer=None)
        self.assertEqual(status, 401)
        self.assertEqual(payload, {"error": "unauthorized"})
        self.assertEqual(bao.requests, [])  # no backend side effects

    def test_wrong_bearer_403(self):
        bao = FakeService()
        self.addCleanup(bao.stop)
        standard_openbao_routes(bao)
        cfg = make_cfg(self.tmp, bao.url(""))
        server, _t = start_runner(cfg)
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        status, payload = post_snapshot(server.server_address[1], bearer="wrong-token")
        self.assertEqual(status, 403)
        self.assertEqual(payload, {"error": "forbidden"})
        self.assertEqual(bao.requests, [])

    def test_unset_commit_fails_closed_before_any_file_or_backend_call(self):
        bao = FakeService()
        self.addCleanup(bao.stop)
        cfg, (status, payload) = self.run_snapshot(bao, OPENBAO_SOURCE_COMMIT="")
        self.assertEqual(status, 500)
        self.assertIn("commit", payload["error"])
        self.assertEqual(bao.requests, [])  # not even the login happened
        self.assertEqual(self._auto_list(), [])  # no file, not even temp

    def test_invalid_commit_fails_closed(self):
        for bad in ("HEAD", "main", "abc", "z" * 40, "a" * 12, "a" * 41, "  "):
            bao = FakeService()
            self.addCleanup(bao.stop)
            cfg, (status, _p) = self.run_snapshot(bao, OPENBAO_SOURCE_COMMIT=bad)
            self.assertEqual(status, 500)
            self.assertEqual(bao.requests, [])
            self.assertEqual(self._auto_list(), [])

    def test_successful_snapshot_manifest_and_revocation(self):
        bao = FakeService()
        self.addCleanup(bao.stop)
        cfg, (status, payload) = self.run_snapshot(bao)
        self.assertEqual(status, 200)
        self.assertEqual(
            set(payload), {"file", "size", "sha256", "source_git_commit"})
        self.assertEqual(payload["source_git_commit"], COMMIT)
        snap_path = os.path.join(self.auto, payload["file"])
        self.assertTrue(os.path.isfile(snap_path))
        with open(snap_path, "rb") as f:
            self.assertEqual(f.read(2), b"\x1f\x8b")  # gzip magic
        self.assertEqual(_mode(snap_path), 0o600)
        self.assertEqual(payload["size"], len(GZIP_BODY))
        digest = hashlib.sha256(GZIP_BODY).hexdigest()
        self.assertEqual(payload["sha256"], digest)

        manifest_path = os.path.join(self.auto, payload["file"].replace(".snap",
                                                                       ".manifest.json"))
        self.assertTrue(os.path.isfile(manifest_path))
        self.assertEqual(_mode(manifest_path), 0o600)
        with open(manifest_path) as f:
            manifest = json.load(f)
        self.assertEqual(manifest["file"], payload["file"])
        self.assertEqual(manifest["size"], len(GZIP_BODY))
        self.assertEqual(manifest["sha256"], digest)
        self.assertEqual(manifest["source_git_commit"], COMMIT)
        self.assertTrue(manifest["timestamp_utc"].endswith("Z"))
        self.assertEqual(manifest["inventory"], "not-granted")  # disabled by default
        self.assertNotIn("vault_token", json.dumps(manifest))

        # Token lifecycle: login + snapshot + revoke-self, and only those.
        kinds = [(r["method"], r["path"]) for r in bao.requests]
        self.assertEqual(kinds, [
            ("POST", "/v1/auth/approle/login"),
            ("GET", "/v1/sys/storage/raft/snapshot"),
            ("POST", "/v1/auth/token/revoke-self"),
        ])
        # The login used the JSON HTTP contract (fake also enforces it).
        login_headers = bao.requests[0]["headers"]
        self.assertIn("application/json", login_headers.get("Content-Type", ""))
        self.assertEqual(login_headers.get("Accept"), "application/json")

        # No leftover temp files.
        self.assertEqual(sorted(p for p in os.listdir(self.auto)
                                if p.startswith(".tmp-")), [])
        # The runner's auto/ dir is enforced to 0700.
        self.assertEqual(_mode(self.auto), 0o700)

    def test_invalid_gzip_body_cleaned_up_and_5xx(self):
        bao = FakeService()
        self.addCleanup(bao.stop)
        cfg, (status, payload) = self.run_snapshot(bao, body=b"definitely not gzip")
        self.assertEqual(status, 500)
        self.assertEqual(payload, {"error": "snapshot failed"})
        self.assertEqual(self._auto_list(), [])  # no snap, no manifest, no temp
        # Token still revoked on the failure path.
        kinds = [(r["method"], r["path"]) for r in bao.requests]
        self.assertIn(("POST", "/v1/auth/token/revoke-self"), kinds)

    def test_empty_body_fails(self):
        bao = FakeService()
        self.addCleanup(bao.stop)
        cfg, (status, _p) = self.run_snapshot(bao, body=b"")
        self.assertEqual(status, 500)
        self.assertEqual(os.listdir(self.auto), [])

    def test_login_failure_5xx_no_files(self):
        bao = FakeService()
        self.addCleanup(bao.stop)
        cfg, (status, _p) = self.run_snapshot(bao, login_status=403)
        self.assertEqual(status, 500)
        self.assertEqual(self._auto_list(), [])

    def test_snapshot_backend_failure_5xx_no_files(self):
        bao = FakeService()
        self.addCleanup(bao.stop)
        cfg, (status, _p) = self.run_snapshot(bao, snapshot_status=500)
        self.assertEqual(status, 500)
        self.assertEqual(os.listdir(self.auto), [])

    def test_cross_host_redirect_refused(self):
        bao = FakeService()
        self.addCleanup(bao.stop)
        standard_openbao_routes(bao, snapshot_status=302)
        # 302 with a real Location header to another host (different port =
        # other host tuple): the runner must refuse to follow it.
        bao.set_extra_headers({"Location": "http://127.0.0.1:1/elsewhere"})
        cfg = make_cfg(self.tmp, bao.url(""))
        server, _t = start_runner(cfg)
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        status, payload = post_snapshot(server.server_address[1], bearer=WEBHOOK_SECRET)
        self.assertEqual(status, 500)
        self.assertEqual(payload, {"error": "snapshot failed"})
        # The redirect was NOT followed (no request to any /elsewhere route and
        # exactly one snapshot attempt reached the fake).
        snap_calls = [r for r in bao.requests
                      if r["path"] == "/v1/sys/storage/raft/snapshot"]
        self.assertEqual(len(snap_calls), 1)
        self.assertEqual(self._auto_list(), [])

    def test_inventory_enabled_names_and_counts_only(self):
        bao = FakeService()
        self.addCleanup(bao.stop)
        metadata = {"arcane": 2, "santa/dev/app": 3, "santa/dev/pocketid": 1,
                    "santa/dev/sub/deeper": 1}
        cfg, (status, payload) = self.run_snapshot(
            bao, metadata=metadata, OPENBAO_METADATA_INVENTORY="enabled")
        self.assertEqual(status, 200)
        with open(os.path.join(self.auto,
                               payload["file"].replace(".snap", ".manifest.json"))) as f:
            manifest = json.load(f)
        inv = manifest["inventory"]
        self.assertNotEqual(inv, "not-granted")
        names = {n["path"]: n["versions"] for n in inv["kv_metadata"]["names"]}
        self.assertEqual(names, {"arcane": 2, "santa/dev/app": 3,
                                 "santa/dev/pocketid": 1})
        # A folder three levels below the root is never listed (depth bound).
        self.assertTrue(inv["kv_metadata"]["truncated"])
        self.assertNotIn("santa/dev/sub/deeper", json.dumps(inv))
        self.assertEqual(inv["approle_roles"]["names"], ["brick-dev", "santa-prod"])
        # Names and version counts only — never a value blob.
        self.assertNotIn("client_secret", json.dumps(manifest))
        self.assertNotIn(FAKE_TOKEN, json.dumps(manifest))

    def test_no_secret_values_in_logs_or_responses(self):
        bao = FakeService()
        self.addCleanup(bao.stop)
        discord = FakeService()
        self.addCleanup(discord.stop)
        discord.record("POST", "/webhook/" + DISCORD_TOKEN,
                       lambda rec: (204, b"", None))
        cfg, (status, payload) = self.run_snapshot(
            bao, DISCORD_WEBHOOK_URL=discord.url("/webhook/" + DISCORD_TOKEN))
        self.assertEqual(status, 200)
        log_text = self.logs.text()
        for secret in (WEBHOOK_SECRET, ROLE_ID, SECRET_ID, FAKE_TOKEN,
                       RESTIC_PASSWORD, DISCORD_TOKEN,
                       discord.url("/webhook/" + DISCORD_TOKEN)):
            self.assertNotIn(secret, log_text, "secret leaked to log: %r" % secret[:8])
        # Response metadata only.
        self.assertEqual(
            set(payload), {"file", "size", "sha256", "source_git_commit"})
        with open(os.path.join(self.auto,
                               payload["file"].replace(".snap", ".manifest.json"))) as f:
            manifest_text = f.read()
        for secret in (WEBHOOK_SECRET, ROLE_ID, SECRET_ID, FAKE_TOKEN, RESTIC_PASSWORD):
            self.assertNotIn(secret, manifest_text)

    # -- post-write failure containment (no unpaired new artifact) ----------

    def _older_pairs(self, count=2):
        """Pre-create older, valid runner pairs that must survive failures."""
        os.makedirs(self.auto, exist_ok=True)
        for i in range(1, count + 1):
            ts = "20260101T%06dZ" % (i * 1111)
            for suffix in (".snap", ".manifest.json"):
                path = os.path.join(self.auto, "openbao-%s%s" % (ts, suffix))
                with open(path, "wb") as f:
                    f.write(b"older")
        return set(os.listdir(self.auto))

    def _assert_only_older_pairs_remain(self, older: set):
        self.assertEqual(set(os.listdir(self.auto)), older)

    def test_manifest_write_failure_leaves_no_orphan(self):
        bao = FakeService()
        self.addCleanup(bao.stop)
        older = self._older_pairs()
        standard_openbao_routes(bao)
        cfg = make_cfg(self.tmp, bao.url(""))
        server, _t = start_runner(cfg)
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        with mock.patch.object(runner.SnapshotStore, "write_manifest",
                               side_effect=OSError("disk full")):
            status, _p = post_snapshot(server.server_address[1], bearer=WEBHOOK_SECRET)
        self.assertEqual(status, 500)
        self._assert_only_older_pairs_remain(older)

    def test_inventory_failure_leaves_no_orphan(self):
        bao = FakeService()
        self.addCleanup(bao.stop)
        older = self._older_pairs()
        standard_openbao_routes(bao)
        cfg = make_cfg(self.tmp, bao.url(""), OPENBAO_METADATA_INVENTORY="enabled")
        server, _t = start_runner(cfg)
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        with mock.patch.object(runner.OpenBaoClient, "collect_inventory",
                               side_effect=RuntimeError("inventory boom")):
            status, _p = post_snapshot(server.server_address[1], bearer=WEBHOOK_SECRET)
        self.assertEqual(status, 500)
        self._assert_only_older_pairs_remain(older)

    def test_prune_failure_leaves_no_orphan(self):
        bao = FakeService()
        self.addCleanup(bao.stop)
        older = self._older_pairs()
        standard_openbao_routes(bao)
        cfg = make_cfg(self.tmp, bao.url(""))
        server, _t = start_runner(cfg)
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        with mock.patch.object(runner.SnapshotStore, "prune",
                               side_effect=OSError("prune boom")):
            status, _p = post_snapshot(server.server_address[1], bearer=WEBHOOK_SECRET)
        self.assertEqual(status, 500)
        self._assert_only_older_pairs_remain(older)

    def test_response_failure_leaves_no_orphan(self):
        bao = FakeService()
        self.addCleanup(bao.stop)
        older = self._older_pairs()
        standard_openbao_routes(bao)
        cfg = make_cfg(self.tmp, bao.url(""))
        server, _t = start_runner(cfg)
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        with mock.patch.object(runner.SnapshotHandler, "_json",
                               side_effect=BrokenPipeError("peer gone")):
            try:
                status, _p = post_snapshot(server.server_address[1],
                                           bearer=WEBHOOK_SECRET)
            except Exception:
                status = None  # connection died without a response
        self.assertIn(status, (500, None))
        self._assert_only_older_pairs_remain(older)
        # The token was still revoked before the failed acknowledgment.
        kinds = [(r["method"], r["path"]) for r in bao.requests]
        self.assertIn(("POST", "/v1/auth/token/revoke-self"), kinds)

    # -- post-rename / pre-rename failure windows ----------------------------

    def test_dir_fsync_failure_after_snapshot_rename_leaves_no_orphan(self):
        """Injected failure right after os.replace (directory fsync): the
        final .snap must not survive the failed atomic_write."""
        bao = FakeService()
        self.addCleanup(bao.stop)
        older = self._older_pairs()
        standard_openbao_routes(bao)
        cfg = make_cfg(self.tmp, bao.url(""))
        server, _t = start_runner(cfg)
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        with mock.patch.object(runner.SnapshotStore, "_fsync_dir",
                               side_effect=OSError("dir fsync failed")):
            status, _p = post_snapshot(server.server_address[1],
                                       bearer=WEBHOOK_SECRET)
        self.assertEqual(status, 500)
        self._assert_only_older_pairs_remain(older)

    def test_dir_fsync_failure_after_manifest_rename_leaves_no_orphan(self):
        """The snapshot survives its fsync but the manifest's post-rename
        fsync fails: no snap/manifest pair may remain."""
        bao = FakeService()
        self.addCleanup(bao.stop)
        older = self._older_pairs()
        standard_openbao_routes(bao)
        cfg = make_cfg(self.tmp, bao.url(""))
        server, _t = start_runner(cfg)
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        with mock.patch.object(runner.SnapshotStore, "_fsync_dir",
                               side_effect=[None, OSError("dir fsync failed")]):
            status, _p = post_snapshot(server.server_address[1],
                                       bearer=WEBHOOK_SECRET)
        self.assertEqual(status, 500)
        self._assert_only_older_pairs_remain(older)

    def test_pre_rename_write_failure_leaves_nothing(self):
        """A mid-stream write failure (before the rename) leaves neither a
        final file nor a temp file — comparison case for the post-rename
        window."""
        bao = FakeService()
        self.addCleanup(bao.stop)
        older = self._older_pairs()
        standard_openbao_routes(bao)
        cfg = make_cfg(self.tmp, bao.url(""))
        server, _t = start_runner(cfg)
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)

        def failing_stream(token):
            yield b"\x1f\x8bpartial"
            raise OSError("download died mid-stream")

        with mock.patch.object(runner.OpenBaoClient, "stream_snapshot",
                               side_effect=failing_stream):
            status, _p = post_snapshot(server.server_address[1],
                                       bearer=WEBHOOK_SECRET)
        self.assertEqual(status, 500)
        self._assert_only_older_pairs_remain(older)

    def test_symlinked_auto_dir_fails_closed_over_http(self):
        """End-to-end: a symlinked auto/ fails the snapshot closed and the
        outside target is never chmod'ed, created, written or deleted."""
        bao = FakeService()
        self.addCleanup(bao.stop)
        standard_openbao_routes(bao)
        outside = os.path.join(self.tmp, "outside-auto-target")
        os.makedirs(outside)
        os.chmod(outside, 0o755)
        keep_file = os.path.join(outside, "precious.txt")
        with open(keep_file, "w") as f:
            f.write("do not touch")
        outside_listing = sorted(os.listdir(outside))
        os.symlink(outside, self.auto)
        cfg = make_cfg(self.tmp, bao.url(""))
        server, _t = start_runner(cfg)
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        status, payload = post_snapshot(server.server_address[1],
                                        bearer=WEBHOOK_SECRET)
        self.assertEqual(status, 500)
        self.assertEqual(payload, {"error": "server misconfigured"})
        self.assertEqual(_mode(outside), 0o755)
        self.assertEqual(sorted(os.listdir(outside)), outside_listing)
        self.assertTrue(os.path.exists(keep_file))
        # Not even the login+snapshot chain ran to the point of writing: the
        # fake saw only the login before the staging check refused.
        kinds = [(r["method"], r["path"]) for r in bao.requests]
        self.assertNotIn(("GET", "/v1/sys/storage/raft/snapshot"), kinds)

    # -- token revocation contract ------------------------------------------

    def _revoke_failing_bao(self, body=GZIP_BODY):
        bao = FakeService()
        self.addCleanup(bao.stop)
        standard_openbao_routes(bao, body=body)
        bao.record("POST", "/v1/auth/token/revoke-self",
                   lambda rec: (500, b'{"error":"nope"}', None))
        return bao

    def test_revoke_failure_on_success_is_5xx_never_200(self):
        bao = self._revoke_failing_bao()
        older = self._older_pairs()
        cfg = make_cfg(self.tmp, bao.url(""))
        server, _t = start_runner(cfg)
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        status, payload = post_snapshot(server.server_address[1], bearer=WEBHOOK_SECRET)
        self.assertEqual(status, 500)
        self.assertEqual(payload, {"error": "snapshot failed"})
        # No unacknowledged new pair remains; older pairs preserved.
        self._assert_only_older_pairs_remain(older)
        # The revoke was genuinely attempted after login + snapshot.
        kinds = [(r["method"], r["path"]) for r in bao.requests]
        self.assertEqual(kinds, [
            ("POST", "/v1/auth/approle/login"),
            ("GET", "/v1/sys/storage/raft/snapshot"),
            ("POST", "/v1/auth/token/revoke-self"),
        ])

    def test_revoke_failure_on_earlier_failure_preserves_original_error(self):
        bao = self._revoke_failing_bao(body=b"definitely not gzip")
        cfg = make_cfg(self.tmp, bao.url(""))
        server, _t = start_runner(cfg)
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        status, payload = post_snapshot(server.server_address[1], bearer=WEBHOOK_SECRET)
        self.assertEqual(status, 500)
        self.assertEqual(payload, {"error": "snapshot failed"})  # original error
        self.assertEqual(self._auto_list(), [])
        # The original failure is what the logs record; the revoke failure is
        # logged too but never overrides the response.
        log_text = self.logs.text()
        self.assertIn("snapshot body failed validation", log_text)
        self.assertIn("snapshot token revoke failed", log_text)

    # -- concurrency ---------------------------------------------------------

    def test_concurrent_snapshots_never_collide(self):
        bao = FakeService()
        self.addCleanup(bao.stop)
        standard_openbao_routes(bao, snapshot_delay=0.25)
        cfg = make_cfg(self.tmp, bao.url(""))
        server, _t = start_runner(cfg)
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        port = server.server_address[1]
        results = {}

        def call(i):
            try:
                results[i] = post_snapshot(port, bearer=WEBHOOK_SECRET)
            except Exception as exc:  # pragma: no cover - defensive
                results[i] = (None, {"exc": repr(exc)})

        threads = [threading.Thread(target=call, args=(i,)) for i in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        statuses = [results[i][0] for i in sorted(results)]
        self.assertTrue(all(s in (200, 500) for s in statuses), statuses)
        ok_files = [results[i][1]["file"] for i in sorted(results)
                    if results[i][0] == 200]
        # No same-name artifact: distinct files or clean 5xx only.
        self.assertEqual(len(set(ok_files)), len(ok_files))
        # Every 200 left a properly matched pair; nothing mismatched/leftover.
        listing = os.listdir(self.auto)
        snaps = sorted(f for f in listing if f.endswith(".snap"))
        manis = sorted(f for f in listing if f.endswith(".manifest.json"))
        self.assertEqual(len(snaps), len(ok_files))
        self.assertEqual(len(manis), len(ok_files))
        self.assertEqual({f[:-len(".snap")] for f in snaps},
                         {f[:-len(".manifest.json")] for f in manis})
        self.assertEqual([f for f in listing if f.startswith(".tmp-")], [])


class SnapshotRouteAndConfigTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="runner-test-")
        self.auto = os.path.join(self.tmp, "auto")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _auto_list(self) -> list:
        return os.listdir(self.auto) if os.path.isdir(self.auto) else []

    def test_health_ok_and_no_sensitive_data(self):
        bao = FakeService()
        self.addCleanup(bao.stop)
        cfg = make_cfg(self.tmp, bao.url(""))
        server, _t = start_runner(cfg)
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        status, payload = get_health(server.server_address[1])
        self.assertEqual(status, 200)
        self.assertEqual(payload, {"status": "ok"})

    def test_unknown_routes_and_methods_fail_closed(self):
        bao = FakeService()
        self.addCleanup(bao.stop)
        cfg = make_cfg(self.tmp, bao.url(""))
        server, _t = start_runner(cfg)
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        port = server.server_address[1]
        self.assertEqual(get_health(port, path="/nope")[0], 404)
        self.assertEqual(get_health(port, method="POST")[0], 405)
        self.assertEqual(get_health(port, method="GET", path="/snapshot")[0], 405)
        req = urllib.request.Request("http://127.0.0.1:%d/snapshot" % port,
                                     data=b"", method="DELETE",
                                     headers={"Authorization": "Bearer " + WEBHOOK_SECRET})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                status = resp.status
        except urllib.error.HTTPError as exc:
            status = exc.code
        self.assertEqual(status, 405)
        self.assertEqual(bao.requests, [])

    def test_unconfigured_webhook_secret_fails_closed(self):
        bao = FakeService()
        self.addCleanup(bao.stop)
        standard_openbao_routes(bao)
        cfg = make_cfg(self.tmp, bao.url(""), OPENBAO_SNAPSHOT_WEBHOOK_SECRET="")
        server, _t = start_runner(cfg)
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        status, payload = post_snapshot(server.server_address[1], bearer=WEBHOOK_SECRET)
        self.assertEqual(status, 500)
        self.assertEqual(bao.requests, [])
        self.assertEqual(self._auto_list(), [])

    def test_missing_approle_inputs_fail_closed(self):
        bao = FakeService()
        self.addCleanup(bao.stop)
        standard_openbao_routes(bao)
        cfg = make_cfg(self.tmp, bao.url(""), BAO_ROLE_ID="", BAO_SECRET_ID="")
        server, _t = start_runner(cfg)
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        status, _p = post_snapshot(server.server_address[1], bearer=WEBHOOK_SECRET)
        self.assertEqual(status, 500)
        self.assertEqual(self._auto_list(), [])

    def test_64_hex_commit_accepted_and_normalized(self):
        bao = FakeService()
        self.addCleanup(bao.stop)
        standard_openbao_routes(bao)
        cfg = make_cfg(self.tmp, bao.url(""), OPENBAO_SOURCE_COMMIT=("A" * 64))
        server, _t = start_runner(cfg)
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        status, payload = post_snapshot(server.server_address[1], bearer=WEBHOOK_SECRET)
        self.assertEqual(status, 200)
        self.assertEqual(payload["source_git_commit"], "a" * 64)
        with open(os.path.join(self.auto,
                               payload["file"].replace(".snap", ".manifest.json"))) as f:
            manifest = json.load(f)
        self.assertEqual(manifest["source_git_commit"], "a" * 64)


class PruneRulesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="runner-test-")
        self.cfg = make_cfg(self.tmp, "http://127.0.0.1:1")
        self.store = runner.SnapshotStore(self.cfg)
        self.store.ensure_dirs()
        self.auto = os.path.join(self.tmp, "auto")
        self.parent = self.tmp  # SNAPSHOTS_DIR itself

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _pair(self, ts: str):
        for suffix in (".snap", ".manifest.json"):
            with open(os.path.join(self.auto, "openbao-%s%s" % (ts, suffix)), "wb") as f:
                f.write(b"x")

    def test_symlinked_auto_dir_fails_closed_everywhere(self):
        """auto/ itself as a symlink must be rejected before any chmod,
        write or prune; the outside target is never touched."""
        outside = os.path.join(self.tmp, "outside-auto-target")
        os.makedirs(outside)
        os.chmod(outside, 0o755)
        keep_file = os.path.join(outside, "precious.txt")
        with open(keep_file, "w") as f:
            f.write("do not touch")
        outside_listing = sorted(os.listdir(outside))
        shutil.rmtree(self.auto)  # setUp pre-created a real auto/; replace it
        os.symlink(outside, self.auto)

        # ensure_dirs refuses and never chmods/creates inside the target.
        with self.assertRaises(runner.RunnerError):
            self.store.ensure_dirs()
        self.assertEqual(_mode(outside), 0o755)
        self.assertEqual(sorted(os.listdir(outside)), outside_listing)

        # atomic_write refuses: nothing is written through the link.
        with self.assertRaises(runner.RunnerError):
            self.store.atomic_write(os.path.join(self.auto, "openbao-20260101T000000Z.snap"),
                                    iter([b"data"]))

        # prune refuses: the pre-existing target content is never deleted.
        with self.assertRaises(runner.RunnerError):
            self.store.prune(3)
        self.assertTrue(os.path.exists(keep_file))
        self.assertEqual(sorted(os.listdir(outside)), outside_listing)
        self.assertTrue(os.path.islink(self.auto))  # the link itself untouched

    def test_auto_dir_enforced_0700_and_parent_never_touched(self):
        # Pre-existing auto/ with a too-open mode is corrected on ensure.
        os.makedirs(self.auto, mode=0o755, exist_ok=True)
        parent_mode_before = _mode(self.tmp)
        self.store.ensure_dirs()
        self.assertEqual(_mode(self.auto), 0o700)
        self.assertEqual(_mode(self.tmp), parent_mode_before)  # parent untouched
        # Fresh creation is 0700 as well.
        shutil.rmtree(self.auto)
        self.store.ensure_dirs()
        self.assertEqual(_mode(self.auto), 0o700)
        self.assertEqual(_mode(self.tmp), parent_mode_before)

    def test_keeps_newest_three_pairs_and_deletes_older_pairs_together(self):
        for i in range(1, 6):
            self._pair("20260101T%06dZ" % (i * 1111))
        result = self.store.prune(3)
        remaining = sorted(os.listdir(self.auto))
        self.assertEqual(len(remaining), 6)  # 3 pairs
        self.assertEqual(result["deleted"], 4)
        self.assertEqual(result["kept"], 3)
        # The two OLDEST timestamps are gone, both file kinds together.
        self.assertNotIn("openbao-20260101T001111Z.snap", " ".join(remaining))
        self.assertNotIn("openbao-20260101T002222Z.manifest.json", " ".join(remaining))

    def test_preserves_non_runner_files_inside_and_outside_auto(self):
        for i in range(1, 5):
            self._pair("20260101T%06dZ" % (i * 1111))
        # Preserved pre-cutover artifact copies (names as on the host, in the
        # parent dir AND inside auto/ — prune must touch neither).
        preserved_names = ["openbao-pre-arcane-20261219T121520Z.snap",
                           "compose-pre-arcane.yaml"]
        for name in preserved_names:
            with open(os.path.join(self.parent, name), "wb") as f:
                f.write(b"preserve")
            with open(os.path.join(self.auto, name), "wb") as f:
                f.write(b"preserve")
        # A manual snapshot with a different naming scheme, another run's temp
        # file, and the freshness marker.
        with open(os.path.join(self.auto, "manual-snapshot.snap"), "wb") as f:
            f.write(b"manual")
        with open(os.path.join(self.auto, ".tmp-other-run.tmp"), "wb") as f:
            f.write(b"temp")
        self.store.write_marker({"last_alert_utc": "2026-01-01T00:00:00+00:00"})
        self.store.prune(3)
        for name in preserved_names:
            self.assertTrue(os.path.exists(os.path.join(self.parent, name)))
            self.assertTrue(os.path.exists(os.path.join(self.auto, name)))
        self.assertTrue(os.path.exists(os.path.join(self.auto, "manual-snapshot.snap")))
        self.assertTrue(os.path.exists(os.path.join(self.auto, ".tmp-other-run.tmp")))
        self.assertTrue(os.path.exists(self.store.marker_path))

    def test_never_follows_symlinks_or_escapes_auto(self):
        for i in range(1, 5):
            self._pair("20260101T%06dZ" % (i * 1111))
        # A symlink whose NAME matches the runner pattern but points outside
        # auto/ (at the parent dir here): must be skipped, never unlinked, and
        # its target must survive.
        outside = os.path.join(self.parent, "outside-target.txt")
        with open(outside, "wb") as f:
            f.write(b"target")
        link = os.path.join(self.auto, "openbao-20260101T444444Z.snap")
        os.symlink(outside, link)
        result = self.store.prune(3)
        self.assertTrue(os.path.islink(link))
        self.assertTrue(os.path.exists(outside))
        self.assertEqual(result["skipped"], 1)

    def test_prune_union_keeps_no_manifest_outliving_its_snapshot(self):
        # An orphan manifest (crash between the two writes) prunes together
        # with its timestamp once the pair falls out of the keep window.
        self._pair("20260101T000000Z")
        self._pair("20260101T001111Z")
        self._pair("20260101T002222Z")
        self._pair("20260101T003333Z")
        os.unlink(os.path.join(self.auto, "openbao-20260101T000000Z.snap"))
        self.store.prune(3)
        remaining = sorted(os.listdir(self.auto))
        self.assertNotIn("openbao-20260101T000000Z.manifest.json", remaining)
        self.assertEqual(len(remaining), 6)  # newest 3 timestamps, both kinds
        self.assertTrue(all("20260101T000000Z" not in name for name in remaining))


class FreshnessTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="runner-test-")
        self.auto = os.path.join(self.tmp, "auto")
        self.cfg = make_cfg(self.tmp, "http://127.0.0.1:1", DISCORD_WEBHOOK_URL="")
        self.store = runner.SnapshotStore(self.cfg)
        self.store.ensure_dirs()
        self.logs = LogCapture()
        runner.LOG.addHandler(self.logs)
        runner.LOG.setLevel(logging.DEBUG)

    def tearDown(self):
        runner.LOG.removeHandler(self.logs)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _discord(self) -> FakeService:
        if not hasattr(self, "_discord_svc"):
            self._discord_svc = FakeService()
            self.addCleanup(self._discord_svc.stop)
            self._discord_svc.record(
                "POST", "/webhook/" + DISCORD_TOKEN,
                lambda rec: (getattr(self, "_discord_status", 204), b"ignored", None))
        return self._discord_svc

    def _evaluate(self, output: bytes, rc: int = 0, with_discord=True,
                  discord_status=204, extra_env: dict | None = None):
        self._discord_status = discord_status
        if with_discord:
            self.cfg.discord_webhook_url = self._discord().url(
                "/webhook/" + DISCORD_TOKEN)
        else:
            self.cfg.discord_webhook_url = ""
        self.bin_dir, self.restic_env, self.restic_log = install_fake_restic(
            self.tmp, output, rc)
        self.restic_envlog = os.path.join(self.tmp, "restic-env.log")
        probe = runner.ResticProbe(self.cfg)
        alert = runner.DiscordAlert(self.cfg)
        env = {**self.restic_env, "PATH": self.bin_dir + os.pathsep +
               os.environ["PATH"]}
        env.update(extra_env or {})
        with mock.patch.dict(os.environ, env):
            action = runner.evaluate_freshness(self.cfg, self.store, probe, alert)
        return action

    def _envlog(self) -> str:
        with open(self.restic_envlog) as f:
            return f.read()

    def _restic_argv(self) -> list:
        with open(self.restic_log) as f:
            lines = f.read().splitlines()
        return lines[0].split(" ") if lines else []

    def test_probe_runs_snapshots_latest_1_json_without_shell(self):
        self.assertEqual(self._evaluate(restic_snapshot_json(1)), "fresh")
        self.assertEqual(self._restic_argv(),
                         ["snapshots", "--latest", "1", "--json"])
        with open(self.restic_log) as f:
            content = f.read()
        self.assertIn("restic_password_set=yes", content)
        self.assertIn("restic_repo_set=yes", content)
        # No shell wrapper: the fake was invoked directly as an executable and
        # the argv has no shell metacharacters.
        self.assertEqual(len(self._discord().requests), 0)  # fresh: no alert

    def test_fresh_result_no_alert_no_marker(self):
        self.assertEqual(self._evaluate(restic_snapshot_json(1)), "fresh")
        self.assertIsNone(self.store.read_marker())
        self.assertEqual(os.listdir(self.auto), [])

    def test_old_snapshot_is_stale_and_alerts_once(self):
        action = self._evaluate(restic_snapshot_json(30))
        self.assertEqual(action, "alerted")
        self.assertEqual(len(self._discord().requests), 1)
        body = json.loads(self._discord().requests[0]["body"].decode())
        self.assertIn("freshness WARNING", body["content"])
        # Generic alert: no repo URL, no password, no webhook URL.
        self.assertNotIn("192.168.1.121", body["content"])
        self.assertNotIn(RESTIC_PASSWORD, body["content"])
        self.assertNotIn(DISCORD_TOKEN, body["content"])
        marker = self.store.read_marker()
        self.assertIsNotNone(marker)
        self.assertEqual(_mode(self.store.marker_path), 0o600)
        # Dedupe: an immediate second cycle stays quiet.
        action = self._evaluate(restic_snapshot_json(30))
        self.assertEqual(action, "stale-quiet")
        self.assertEqual(len(self._discord().requests), 1)

    def test_repeat_alert_after_repeat_window(self):
        self._evaluate(restic_snapshot_json(30))
        first = len(self._discord().requests)
        # Age the marker past REPEAT_ALERT_HOURS (6h).
        marker = self.store.read_marker()
        from datetime import timedelta
        marker["last_alert_utc"] = (runner.utcnow() - timedelta(hours=7)).isoformat()
        self.store.write_marker(marker)
        action = self._evaluate(restic_snapshot_json(30))
        self.assertEqual(action, "re-alerted")
        self.assertEqual(len(self._discord().requests), first + 1)

    def test_recovery_message_sent_once_and_marker_cleared(self):
        self._evaluate(restic_snapshot_json(30))  # goes stale, marker written
        action = self._evaluate(restic_snapshot_json(1))  # fresh again
        self.assertEqual(action, "recovered")
        self.assertEqual(len(self._discord().requests), 2)
        body = json.loads(self._discord().requests[1]["body"].decode())
        self.assertIn("RECOVERED", body["content"])
        self.assertIsNone(self.store.read_marker())
        # A subsequent fresh cycle sends nothing further.
        action = self._evaluate(restic_snapshot_json(1))
        self.assertEqual(action, "fresh")
        self.assertEqual(len(self._discord().requests), 2)

    def test_empty_repository_is_stale(self):
        action = self._evaluate(json.dumps([]).encode())
        self.assertEqual(action, "alerted")
        self.assertEqual(self._discord().requests[0] and
                         json.loads(self._discord().requests[0]["body"].decode())
                         ["content"].split("(probe: ")[1].split(")")[0],
                         "empty-repository")

    def test_probe_failure_is_stale_never_fresh(self):
        action = self._evaluate(b"", rc=1)
        self.assertEqual(action, "alerted")
        content = json.loads(self._discord().requests[0]["body"].decode())["content"]
        self.assertIn("probe-failed", content)

    def test_parse_error_is_stale(self):
        action = self._evaluate(b"not json at all", rc=0)
        self.assertEqual(action, "alerted")
        content = json.loads(self._discord().requests[0]["body"].decode())["content"]
        self.assertIn("parse-error", content)

    def test_unconfigured_probe_is_stale(self):
        cfg = make_cfg(self.tmp, "http://127.0.0.1:1", RESTIC_REPOSITORY="",
                       RESTIC_PASSWORD="")
        self._discord_svc = FakeService()
        self.addCleanup(self._discord_svc.stop)
        self._discord_svc.record("POST", "/webhook/" + DISCORD_TOKEN,
                                 lambda rec: (204, b"", None))
        cfg.discord_webhook_url = self._discord_svc.url("/webhook/" + DISCORD_TOKEN)
        store = runner.SnapshotStore(cfg)
        store.ensure_dirs()
        action = runner.evaluate_freshness(
            cfg, store, runner.ResticProbe(cfg), runner.DiscordAlert(cfg))
        self.assertEqual(action, "alerted")
        content = json.loads(self._discord().requests[0]["body"].decode())["content"]
        self.assertIn("probe-unconfigured", content)

    def test_no_webhook_configured_still_classifies(self):
        action = self._evaluate(restic_snapshot_json(30), with_discord=False)
        self.assertEqual(action, "alerted")
        self.assertEqual(self._discord().requests, [])

    def test_alert_response_body_never_logged(self):
        self._evaluate(restic_snapshot_json(30))
        log_text = self.logs.text()
        self.assertNotIn("ignored", log_text)  # fake response body
        self.assertNotIn(DISCORD_TOKEN, log_text)
        self.assertNotIn(self._discord().url("/webhook/" + DISCORD_TOKEN), log_text)

    def test_restic_child_env_is_minimal_and_secret_free(self):
        """The restic child gets only allowlisted vars + the restic inputs."""
        secrets = {
            "BAO_ROLE_ID": ROLE_ID,
            "BAO_SECRET_ID": SECRET_ID,
            "OPENBAO_SNAPSHOT_WEBHOOK_SECRET": WEBHOOK_SECRET,
            "DISCORD_WEBHOOK_URL": "http://127.0.0.1:9/webhook/" + DISCORD_TOKEN,
        }
        action = self._evaluate(restic_snapshot_json(1), extra_env=secrets)
        self.assertEqual(action, "fresh")
        child_env = self._envlog()
        # Runner secrets must be absent from the child environment...
        for value in (ROLE_ID, SECRET_ID, WEBHOOK_SECRET, DISCORD_TOKEN):
            self.assertNotIn(value, child_env)
        self.assertNotIn("OPENBAO_SNAPSHOT_WEBHOOK_SECRET=", child_env)
        self.assertNotIn("DISCORD_WEBHOOK_URL=", child_env)
        self.assertNotIn("BAO_SECRET_ID=", child_env)
        # ...while restic auth still works.
        self.assertIn("RESTIC_REPOSITORY=rest:http://192.168.1.121:8000/openbao",
                      child_env)
        self.assertIn("RESTIC_PASSWORD=" + RESTIC_PASSWORD, child_env)
        self.assertIn("PATH=", child_env)

    def test_failed_recovery_retains_marker_and_retries(self):
        self._evaluate(restic_snapshot_json(30))  # stale → marker written
        self.assertIsNotNone(self.store.read_marker())
        # Fresh again, but the recovery POST fails → no data loss.
        action = self._evaluate(restic_snapshot_json(1), discord_status=500)
        self.assertEqual(action, "recovery-failed")
        self.assertIsNotNone(self.store.read_marker())  # marker retained
        self.assertIn("recovery alert failed", self.logs.text())
        # A later cycle with a working webhook completes the recovery.
        action = self._evaluate(restic_snapshot_json(1), discord_status=204)
        self.assertEqual(action, "recovered")
        self.assertIsNone(self.store.read_marker())

    def test_recovery_without_webhook_retains_marker(self):
        self._evaluate(restic_snapshot_json(30))  # stale → marker written
        action = self._evaluate(restic_snapshot_json(1), with_discord=False)
        self.assertEqual(action, "recovery-failed")
        self.assertIsNotNone(self.store.read_marker())

    def test_discord_cross_host_redirect_refused(self):
        self._evaluate(restic_snapshot_json(30))  # stale → marker written
        svc = self._discord()
        svc.set_extra_headers({"Location": "http://127.0.0.1:1/redirected"})
        # Fresh probe → recovery POST hits a real 302 to another host →
        # refused by the protected opener (the same one OpenBao requests
        # use) → recovery-failed, marker retained for retry.
        before = len(svc.requests)
        action = self._evaluate(restic_snapshot_json(1), discord_status=302)
        self.assertEqual(action, "recovery-failed")
        self.assertIsNotNone(self.store.read_marker())
        # Exactly one recovery POST was made and it was not followed.
        recovery_calls = svc.requests[before:]
        self.assertEqual(len(recovery_calls), 1)
        # The webhook URL is still never logged.
        self.assertNotIn(DISCORD_TOKEN, self.logs.text())
        svc.set_extra_headers({})
        self._discord_status = 204


if __name__ == "__main__":
    unittest.main()
