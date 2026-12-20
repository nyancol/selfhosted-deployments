#!/usr/bin/env python3
"""OpenBao snapshot runner (stdlib only).

Webhook-driven sidecar for the OpenBao compose stack. Behavior contract
(BACKUP-DESIGN.md §3.2/§3.3/§3.3a/§3.7):

- POST /snapshot  — bearer-authenticated (constant-time compare; 401 missing,
  403 mismatch). Requires a nonempty OPENBAO_SOURCE_COMMIT (40 or 64 hex) and
  the AppRole pair; fails closed with a generic 5xx BEFORE any file is created
  when unset/invalid. Logs in via AppRole (JSON content type), streams the
  official GET /v1/sys/storage/raft/snapshot to a temp file in
  <SNAPSHOTS_DIR>/auto (cross-host redirects refused), fsyncs file+dir, renames
  atomically to mode 0600 in an auto/ dir enforced to 0700, verifies nonempty
  gzip magic, computes size/SHA-256, writes the non-secret .manifest.json
  sidecar, prunes exact runner-generated pairs inside auto/ only, revokes the
  token, and only then answers 200 with non-secret metadata. The whole
  snapshot/prune critical section is serialized: concurrent POSTs produce
  distinct valid pairs or a clean 5xx. Every failure after the .snap rename
  (manifest, inventory, prune, revoke, response) removes that run's unacked
  pair — never older ones; a revoke failure is a generic 5xx, never a 200.
- GET /health     — 200, no sensitive data.
- Any other route/method fails closed (404/405); errors are generic 5xx and
  never include exception text, tokens, credentials or URLs.

Freshness loop (every FRESHNESS_CHECK_MINUTES): executes
`restic snapshots --latest 1 --json` directly (no shell) against
RESTIC_REPOSITORY with RESTIC_PASSWORD from env (both outside OpenBao). Empty
result, an old snapshot, a parse error or a probe failure is STALE, never
fresh. After STALE_AFTER_HOURS it posts a generic warning to the Discord
webhook URL from env, deduplicated by a mode-0600 marker inside auto/
(excluded from backups by the zerobyte include filter), re-alerting every
REPEAT_ALERT_HOURS while stale, and on recovery it clears the marker only
after the recovery POST succeeds (a failed POST retains the marker for
retry). Discord posts use the same cross-host-redirect-protected opener as
the OpenBao calls; the webhook URL and response bodies are never logged.

Secret rules: AppRole credentials, webhook secret, restic password and the
Discord webhook URL are read from env, used in memory only, never logged and
never written to any file. Vault-content inventory (when
OPENBAO_METADATA_INVENTORY=enabled) records metadata NAMES and version counts
to depth 2 plus AppRole role NAMES only — no secret values, bounded recursion.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import stat
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

LOG = logging.getLogger("openbao-snapshot-runner")

COMMIT_RE = re.compile(r"^[0-9a-f]{40}$|^[0-9a-f]{64}$", re.IGNORECASE)
SNAP_RE = re.compile(r"^openbao-(\d{8}T\d{6}Z)\.snap$")
MANIFEST_RE = re.compile(r"^openbao-(\d{8}T\d{6}Z)\.manifest\.json$")
GZIP_MAGIC = b"\x1f\x8b"
MAX_SNAPSHOT_BYTES = 1 << 30  # 1 GiB defensive cap; real snapshots are ~174 KB
CHUNK = 64 * 1024

MARKER_NAME = ".freshness-alert-state.json"  # excluded from backups by design

DEFAULTS = {
    "BAO_ADDR": "http://openbao:8200",
    "SNAPSHOTS_DIR": "/snapshots",
    "LISTEN_PORT": "8080",
    "LISTEN_HOST": "0.0.0.0",
    "KEEP_LOCAL": "3",
    "OPENBAO_METADATA_INVENTORY": "disabled",
    "FRESHNESS_CHECK_MINUTES": "60",
    "STALE_AFTER_HOURS": "26",
    "REPEAT_ALERT_HOURS": "6",
    "RESTIC_BINARY": "restic",
    "HTTP_TIMEOUT_SECONDS": "300",
}

# Inventory bounds: metadata NAMES only, bounded recursion/entry counts.
INV_MAX_LISTINGS = 512
INV_MAX_LEAVES = 2048
INV_MAX_KEYS_PER_LIST = 1024
INV_MAX_ROLES = 256
INV_FOLDER_DEPTH_MAX = 2  # list folders no deeper than secret/metadata/<a>/<b>/

ERR_GENERIC = "snapshot failed"
ERR_MISCONFIGURED = "server misconfigured"
ERR_COMMIT = "source commit missing or invalid"


class RunnerError(Exception):
    """A failure with a fixed HTTP status and a generic, non-secret message."""

    def __init__(self, status: int, message: str, log: str | None = None):
        super().__init__(message)
        self.status = status
        self.message = message
        # Optional detail for the log; must already be secret-free.
        self.log = log


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _int_env(env: dict, name: str, default: int) -> int:
    try:
        return int(env.get(name, "") or default)
    except ValueError:
        return default


class Config:
    """Runner configuration, read once from the environment."""

    def __init__(self, env: dict):
        e = dict(DEFAULTS)
        e.update({k: v for k, v in env.items() if v is not None})
        self.bao_addr = e["BAO_ADDR"].rstrip("/")
        self.snapshots_dir = e["SNAPSHOTS_DIR"]
        self.listen_host = e["LISTEN_HOST"]
        self.listen_port = _int_env(e, "LISTEN_PORT", 8080)
        self.keep_local = _int_env(e, "KEEP_LOCAL", 3)
        self.metadata_inventory = e["OPENBAO_METADATA_INVENTORY"].strip().lower() == "enabled"
        self.freshness_minutes = _int_env(e, "FRESHNESS_CHECK_MINUTES", 60)
        self.stale_after_hours = _int_env(e, "STALE_AFTER_HOURS", 26)
        self.repeat_alert_hours = _int_env(e, "REPEAT_ALERT_HOURS", 6)
        self.restic_binary = e["RESTIC_BINARY"]
        self.restic_repository = e.get("RESTIC_REPOSITORY", "")
        self.restic_password = e.get("RESTIC_PASSWORD", "")
        self.bao_role_id = e.get("BAO_ROLE_ID", "")
        self.bao_secret_id = e.get("BAO_SECRET_ID", "")
        self.webhook_secret = e.get("OPENBAO_SNAPSHOT_WEBHOOK_SECRET", "")
        self.source_commit = e.get("OPENBAO_SOURCE_COMMIT", "")
        self.discord_webhook_url = e.get("DISCORD_WEBHOOK_URL", "")
        self.http_timeout = _int_env(e, "HTTP_TIMEOUT_SECONDS", 300)

    @property
    def auto_dir(self) -> str:
        return os.path.join(self.snapshots_dir, "auto")

    def snapshot_inputs_ready(self) -> bool:
        return bool(self.bao_role_id and self.bao_secret_id and self.webhook_secret)

    def source_commit_valid(self) -> bool:
        return bool(self.source_commit) and bool(COMMIT_RE.match(self.source_commit))


# ---------------------------------------------------------------------------
# OpenBao client
# ---------------------------------------------------------------------------


class _NoCrossHostRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse any redirect that leaves the original host (scheme/host/port)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        old = urlsplit(req.full_url)
        new = urlsplit(newurl)
        if (new.scheme, new.hostname, new.port) != (old.scheme, old.hostname, old.port):
            raise RunnerError(500, ERR_GENERIC, "snapshot redirect to another host refused")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_NoCrossHostRedirect)


class OpenBaoClient:
    def __init__(self, cfg: Config):
        self.cfg = cfg

    def _request(self, path: str, token: str | None = None, data: bytes | None = None,
                 method: str = "GET", timeout: float | None = None):
        headers = {"Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        if token:
            headers["X-Vault-Token"] = token
        req = urllib.request.Request(self.cfg.bao_addr + path, data=data,
                                     method=method, headers=headers)
        return _OPENER.open(req, timeout=timeout or self.cfg.http_timeout)

    def login(self) -> str:
        """AppRole login; returns the short-lived client token."""
        body = json.dumps({
            "role_id": self.cfg.bao_role_id,
            "secret_id": self.cfg.bao_secret_id,
        }).encode()
        try:
            with self._request("/v1/auth/approle/login", data=body, method="POST",
                               timeout=30) as resp:
                payload = json.load(resp)
        except RunnerError:
            raise
        except Exception:
            raise RunnerError(500, ERR_GENERIC, "approle login failed")
        token = (payload.get("auth") or {}).get("client_token") or ""
        if not token:
            raise RunnerError(500, ERR_GENERIC, "approle login returned no token")
        return token

    def revoke_self(self, token: str) -> bool:
        """Revoke the token. Returns True on success; generic logging only."""
        try:
            self._request("/v1/auth/token/revoke-self", token=token, data=b"",
                          method="POST", timeout=30)
            LOG.info("snapshot token revoked")
            return True
        except Exception:
            LOG.error("snapshot token revoke failed")
            return False

    def stream_snapshot(self, token: str):
        """Yield chunks of GET /v1/sys/storage/raft/snapshot.

        Cross-host redirects are refused; the body is never buffered whole.
        """
        try:
            with self._request("/v1/sys/storage/raft/snapshot", token=token) as resp:
                while True:
                    chunk = resp.read(CHUNK)
                    if not chunk:
                        return
                    yield chunk
        except RunnerError:
            raise
        except Exception:
            raise RunnerError(500, ERR_GENERIC, "snapshot download failed")

    # -- metadata-names-only inventory (no values, bounded) -----------------

    def _list(self, path: str, token: str) -> list:
        with self._request(path + "?list=true", token=token, timeout=30) as resp:
            payload = json.load(resp)
        keys = (payload.get("data") or {}).get("keys") or []
        return list(keys)[:INV_MAX_KEYS_PER_LIST]

    def _kv_inventory(self, token: str) -> dict:
        names: list = []
        truncated = {"flag": False}
        listings = {"n": 0}

        def read_leaf(rel: str) -> None:
            if len(names) >= INV_MAX_LEAVES:
                truncated["flag"] = True
                return
            try:
                with self._request("/v1/secret/metadata/" + rel, token=token,
                                   timeout=30) as resp:
                    data = (json.load(resp).get("data") or {})
                versions = len(data.get("versions") or [])
            except Exception:
                names.append({"path": rel, "versions": None,
                              "error": "metadata-read-failed"})
                return
            names.append({"path": rel, "versions": versions})

        def walk(rel: str, depth: int) -> None:
            if listings["n"] >= INV_MAX_LISTINGS:
                truncated["flag"] = True
                return
            listings["n"] += 1
            try:
                keys = self._list("/v1/secret/metadata" + ("" if not rel else "/" + rel),
                                  token)
            except Exception:
                names.append({"path": rel or "/", "error": "list-failed"})
                return
            for key in keys:
                if key.endswith("/"):
                    child_depth = depth + 1
                    if child_depth > INV_FOLDER_DEPTH_MAX:
                        truncated["flag"] = True
                        continue
                    walk(rel + key, child_depth)
                    if truncated["flag"] and len(names) >= INV_MAX_LEAVES:
                        return
                else:
                    read_leaf(rel + key)

        walk("", 0)
        return {"names": names, "truncated": truncated["flag"]}

    def _approle_inventory(self, token: str) -> dict:
        try:
            roles = self._list("/v1/auth/approle/role", token)
        except Exception:
            return {"error": "list-failed"}
        return {"names": roles[:INV_MAX_ROLES], "truncated": len(roles) > INV_MAX_ROLES}

    def collect_inventory(self, token: str) -> dict | str:
        if not self.cfg.metadata_inventory:
            return "not-granted"
        return {
            "kv_metadata": self._kv_inventory(token),
            "approle_roles": self._approle_inventory(token),
        }


# ---------------------------------------------------------------------------
# Snapshot store: atomic writes, manifest, prune, marker
# ---------------------------------------------------------------------------


class SnapshotStore:
    def __init__(self, cfg: Config):
        self.cfg = cfg

    def _check_auto_dir(self) -> str:
        """Fail closed when auto/ itself is a symlink.

        A symlinked staging dir could make an outside directory appear
        contained (prune resolves with realpath) and would be chmod'ed,
        written and pruned. Rejected before EVERY chmod, write and prune
        operation — not only once at startup. Returns the real auto path.
        """
        auto = self.cfg.auto_dir
        if os.path.islink(auto):
            raise RunnerError(500, ERR_MISCONFIGURED,
                              "auto staging dir must not be a symlink")
        return os.path.realpath(auto)

    def ensure_dirs(self) -> None:
        """Create the runner's auto/ staging dir, enforced to mode 0700.

        Only auto/ is ever chmod'ed — never the parent backups dir and never
        the preserved pre-cutover artifacts. A symlinked auto/ is rejected.
        """
        self._check_auto_dir()
        os.makedirs(self.cfg.auto_dir, mode=0o700, exist_ok=True)
        self._check_auto_dir()  # revalidate: makedirs must not have linked
        os.chmod(self.cfg.auto_dir, 0o700)  # enforce even if it pre-existed
        mode = stat.S_IMODE(os.stat(self.cfg.auto_dir).st_mode)
        if mode != 0o700:
            raise RunnerError(500, ERR_MISCONFIGURED,
                              "auto staging dir mode could not be enforced to 0700")

    def _fsync_dir(self, path: str) -> None:
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def atomic_write(self, final_path: str, chunks_iter, hash_state=None) -> tuple[int, str]:
        """Write temp file in auto/, fsync file+dir, rename atomically, mode 0600.

        Returns (size, sha256hex) of the written content (sha256hex is "" when
        no hash_state is given). Failure semantics: a pre-rename failure
        removes only the temp file; a post-rename failure (directory fsync)
        also removes the just-renamed final file, so no orphan ever survives
        a failed atomic_write.
        """
        self._check_auto_dir()
        tmp = os.path.join(self.cfg.auto_dir, ".tmp-%s.tmp" % uuid.uuid4().hex)
        size = 0
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as out:
                for chunk in chunks_iter:
                    size += len(chunk)
                    if size > MAX_SNAPSHOT_BYTES:
                        raise RunnerError(500, ERR_GENERIC, "snapshot exceeds size cap")
                    if hash_state is not None:
                        hash_state.update(chunk)
                    out.write(chunk)
                out.flush()
                os.fsync(out.fileno())
            os.chmod(tmp, 0o600)
            os.replace(tmp, final_path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        # Post-rename window: if the directory fsync fails, the just-renamed
        # final file must not survive the failed write.
        try:
            self._fsync_dir(self.cfg.auto_dir)
        except Exception:
            _unlink_quiet(final_path)
            raise
        return size, (hash_state.hexdigest() if hash_state is not None else "")

    def verify_gzip_magic(self, path: str) -> bool:
        try:
            with open(path, "rb") as f:
                head = f.read(2)
        except OSError:
            return False
        return len(head) == 2 and head == GZIP_MAGIC

    def write_manifest(self, manifest: dict, ts: str) -> str:
        final = os.path.join(self.cfg.auto_dir, "openbao-%s.manifest.json" % ts)
        data = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
        self.atomic_write(final, iter([data]))
        return final

    # -- pruning ------------------------------------------------------------

    def prune(self, keep: int) -> dict:
        """Prune only exact runner-generated pairs inside auto/, newest first.

        Never follows symlinks, never leaves auto/, never touches temp files,
        the marker, or anything not matching the exact runner name patterns.
        A symlinked auto/ is rejected before any scan or unlink.
        """
        auto = self._check_auto_dir()
        try:
            entries = list(os.scandir(auto))
        except OSError:
            return {"deleted": 0, "kept": 0, "skipped": 0}
        by_ts: dict = {}
        skipped = 0
        for entry in entries:
            ts = None
            m = SNAP_RE.match(entry.name)
            if not m:
                m = MANIFEST_RE.match(entry.name)
            if m:
                ts = m.group(1)
            if ts is None or not entry.is_file(follow_symlinks=False):
                skipped += 1  # symlinks, temp files, marker, anything else
                continue
            # Paranoid containment check: target must resolve inside auto/.
            if os.path.dirname(os.path.realpath(entry.path)) != auto:
                skipped += 1
                continue
            by_ts.setdefault(ts, []).append(entry.path)
        timestamps = sorted(by_ts, reverse=True)
        kept_ts = set(timestamps[:keep])
        deleted = 0
        for ts in timestamps[keep:]:
            for path in by_ts[ts]:
                try:
                    os.unlink(path)
                    deleted += 1
                except OSError:
                    LOG.error("prune unlink failed for a runner-pair file")
        return {"deleted": deleted, "kept": len(kept_ts), "skipped": skipped}

    # -- freshness marker + local artifact age ------------------------------

    @property
    def marker_path(self) -> str:
        return os.path.join(self.cfg.auto_dir, MARKER_NAME)

    def read_marker(self) -> dict | None:
        try:
            with open(self.marker_path, "rb") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def write_marker(self, state: dict) -> None:
        data = (json.dumps(state, sort_keys=True) + "\n").encode()
        self.atomic_write(self.marker_path, iter([data]))

    def clear_marker(self) -> None:
        try:
            os.unlink(self.marker_path)
        except FileNotFoundError:
            pass

    def newest_snap_age_hours(self) -> float | None:
        newest: float | None = None
        try:
            for entry in os.scandir(self.cfg.auto_dir):
                if entry.is_file(follow_symlinks=False) and SNAP_RE.match(entry.name):
                    mtime = entry.stat(follow_symlinks=False).st_mtime
                    newest = mtime if newest is None else max(newest, mtime)
        except OSError:
            return None
        if newest is None:
            return None
        return max(0.0, (utcnow().timestamp() - newest) / 3600.0)


# ---------------------------------------------------------------------------
# Freshness probe + Discord alerting
# ---------------------------------------------------------------------------


class ResticProbe:
    def __init__(self, cfg: Config):
        self.cfg = cfg

    def latest(self) -> dict:
        """Read-only probe: `restic snapshots --latest 1 --json` (no shell).

        Returns {"fresh": bool, "reason": str, "age_hours": float|None}.
        Empty result, old snapshot, parse error or probe failure is stale.
        """
        if not self.cfg.restic_repository or not self.cfg.restic_password:
            return {"fresh": False, "reason": "probe-unconfigured", "age_hours": None}
        cmd = [self.cfg.restic_binary, "snapshots", "--latest", "1", "--json"]
        # Minimal child environment: only required non-secret runtime variables
        # plus the two restic inputs. Runner secrets (AppRole pair, snapshot
        # webhook secret, Discord webhook URL, …) must never reach the child.
        env = {}
        for key in ("PATH", "HOME", "TMPDIR", "LANG", "LC_ALL",
                    "SSL_CERT_FILE", "SSL_CERT_DIR"):
            if key in os.environ:
                env[key] = os.environ[key]
        env["RESTIC_REPOSITORY"] = self.cfg.restic_repository
        env["RESTIC_PASSWORD"] = self.cfg.restic_password
        try:
            proc = subprocess.run(cmd, env=env, capture_output=True,
                                  timeout=self.cfg.http_timeout)
        except (subprocess.TimeoutExpired, OSError):
            LOG.error("freshness probe failed rc=subprocess-error")
            return {"fresh": False, "reason": "probe-failed", "age_hours": None}
        if proc.returncode != 0:
            # stderr is never logged (it could name repo paths); code only.
            LOG.error("freshness probe failed rc=%d", proc.returncode)
            return {"fresh": False, "reason": "probe-failed", "age_hours": None}
        try:
            data = json.loads(proc.stdout.decode("utf-8", "replace"))
            if not isinstance(data, list):
                raise ValueError("unexpected probe payload shape")
            if not data:
                return {"fresh": False, "reason": "empty-repository", "age_hours": None}
            newest_txt = max(s["time"] for s in data)
            newest = datetime.fromisoformat(str(newest_txt).replace("Z", "+00:00"))
            if newest.tzinfo is None:
                newest = newest.replace(tzinfo=timezone.utc)
            age_h = (utcnow() - newest).total_seconds() / 3600.0
        except (ValueError, KeyError, TypeError):
            LOG.error("freshness probe parse failed")
            return {"fresh": False, "reason": "parse-error", "age_hours": None}
        fresh = age_h <= self.cfg.stale_after_hours
        return {"fresh": fresh, "reason": "ok" if fresh else "stale-snapshot",
                "age_hours": age_h}


class DiscordAlert:
    def __init__(self, cfg: Config):
        self.cfg = cfg

    def post(self, content: str) -> bool:
        """POST a generic message. Never logs the URL or the response body."""
        if not self.cfg.discord_webhook_url:
            LOG.error("freshness alert not sent: webhook not configured")
            return False
        body = json.dumps({"content": content}).encode()
        req = urllib.request.Request(
            self.cfg.discord_webhook_url, data=body, method="POST",
            headers={"Content-Type": "application/json"})
        try:
            # Same cross-host-redirect-protected opener as the OpenBao calls.
            with _OPENER.open(req, timeout=15) as resp:
                ok = 200 <= resp.status < 300
        except Exception:
            LOG.error("freshness alert post failed")  # no URL, no body, ever
            return False
        if not ok:
            LOG.error("freshness alert post rejected (non-2xx)")
        return ok


def _parse_iso(value) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _unlink_quiet(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


def evaluate_freshness(cfg: Config, store: SnapshotStore, probe: ResticProbe,
                       alert: DiscordAlert) -> str:
    """One freshness cycle. Returns a generic action label (also used by tests)."""
    result = probe.latest()
    local_age = store.newest_snap_age_hours()
    local_txt = "%.1fh ago" % local_age if local_age is not None else "none present"
    marker = store.read_marker()
    if result["fresh"]:
        if marker:
            age_txt = ("%.1fh" % result["age_hours"]) if result["age_hours"] is not None else "?"
            if alert.post("[openbao-backup] freshness RECOVERED: the restic freshness "
                          "probe reports a recent snapshot again (newest snapshot %s old)."
                          % age_txt):
                store.clear_marker()
                LOG.info("freshness recovered; recovery message sent")
                return "recovered"
            # Never report recovery (or lose the marker) on a failed POST:
            # the next cycle retries the recovery message.
            LOG.error("freshness recovery alert failed; marker retained for retry")
            return "recovery-failed"
        return "fresh"
    # Stale (empty, old, parse error or probe failure) — never fresh.
    if marker is None:
        sent = alert.post(
            "[openbao-backup] freshness WARNING: no successful restic snapshot in "
            "the OpenBao backup repository within the last %dh (probe: %s). Newest "
            "local auto/ snapshot artifact: %s (secondary context). Check the "
            "zerobyte job and the Pi REST server."
            % (cfg.stale_after_hours, result["reason"], local_txt))
        if sent:
            store.write_marker({"last_alert_utc": utcnow().isoformat(),
                                "stale_since_utc": utcnow().isoformat()})
        LOG.info("freshness stale (probe reason classed); first warning sent=%s", sent)
        return "alerted"
    last = _parse_iso(marker.get("last_alert_utc"))
    if last is None or (utcnow() - last).total_seconds() >= cfg.repeat_alert_hours * 3600:
        sent = alert.post(
            "[openbao-backup] freshness WARNING (repeat): the OpenBao backup "
            "repository is still stale (probe: %s). Newest local auto/ snapshot "
            "artifact: %s (secondary context)." % (result["reason"], local_txt))
        if sent:
            store.write_marker({**marker, "last_alert_utc": utcnow().isoformat()})
        LOG.info("freshness stale; repeat warning sent=%s", sent)
        return "re-alerted"
    return "stale-quiet"


# ---------------------------------------------------------------------------
# HTTP server
# ---------------------------------------------------------------------------


class SnapshotHandler(BaseHTTPRequestHandler):
    server_version = "openbao-snapshot-runner/1.0"
    protocol_version = "HTTP/1.1"

    # -- helpers ------------------------------------------------------------

    @property
    def cfg(self) -> Config:
        return self.server.cfg  # type: ignore[attr-defined]

    def _json(self, status: int, payload: dict) -> None:
        body = (json.dumps(payload, sort_keys=True) + "\n").encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt: str, *args) -> None:  # noqa: ANN001
        # Generic request log only: method, path. No headers, ever.
        LOG.info("%s %s", self.command, self.path.split("?")[0])

    def _auth_status(self) -> int | None:
        """None = authorized; otherwise the failing HTTP status (fail closed)."""
        cfg = self.cfg
        if not cfg.webhook_secret:
            return 500  # server cannot authenticate anyone: refuse everything
        header = self.headers.get("Authorization")
        if header is None or not header.startswith("Bearer "):
            return 401
        provided = header[len("Bearer "):].encode("utf-8", "replace")
        expected = cfg.webhook_secret.encode("utf-8")
        if not hmac.compare_digest(provided, expected):
            return 403
        return None

    def _safe_500(self) -> None:
        try:
            self._json(500, {"error": "internal error"})
        except Exception:
            pass

    # -- routes (fail closed: unknown routes 404, wrong methods 405) ---------

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?")[0]
        try:
            if path == "/health":
                self._json(200, {"status": "ok"})
            elif path == "/snapshot":
                self._json(405, {"error": "method not allowed"})
            else:
                self._json(404, {"error": "not found"})
        except Exception:
            LOG.error("unhandled error in GET %s", path)
            self._safe_500()

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?")[0]
        try:
            if path == "/snapshot":
                self._handle_snapshot()
            elif path == "/health":
                self._json(405, {"error": "method not allowed"})
            else:
                self._json(404, {"error": "not found"})
        except RunnerError as exc:
            if exc.log:
                LOG.error("%s", exc.log)
            self._json(exc.status, {"error": exc.message})
        except Exception:
            LOG.error("unhandled error in POST %s", path)
            self._safe_500()

    def do_PUT(self) -> None:  # noqa: N802
        try:
            self._json(405, {"error": "method not allowed"})
        except Exception:
            self._safe_500()

    do_DELETE = do_PUT
    do_PATCH = do_PUT
    do_HEAD = do_PUT

    # -- snapshot flow -------------------------------------------------------

    def _cleanup_new_pair(self, ts: str) -> None:
        """Remove ONLY this run's unacknowledged artifacts (never older pairs)."""
        for name in ("openbao-%s.snap" % ts, "openbao-%s.manifest.json" % ts):
            _unlink_quiet(os.path.join(self.cfg.auto_dir, name))

    def _handle_snapshot(self) -> None:
        cfg = self.cfg
        auth = self._auth_status()
        if auth is not None:
            if auth == 401:
                self._json(401, {"error": "unauthorized"})
            elif auth == 403:
                self._json(403, {"error": "forbidden"})
            else:
                self._json(500, {"error": ERR_MISCONFIGURED})
            return
        # Fail closed BEFORE creating any file when required inputs are missing.
        if not cfg.snapshot_inputs_ready():
            raise RunnerError(500, ERR_MISCONFIGURED, "snapshot inputs incomplete")
        if not cfg.source_commit_valid():
            raise RunnerError(500, ERR_COMMIT, "OPENBAO_SOURCE_COMMIT unset or invalid")

        store = SnapshotStore(cfg)
        client = OpenBaoClient(cfg)
        store.ensure_dirs()
        token = None
        revoke_attempted = False
        try:
            token = client.login()  # authentication stays outside the snapshot lock
            with _SNAPSHOT_LOCK:
                ts = self._unique_ts()
                snap_name = "openbao-%s.snap" % ts
                snap_path = os.path.join(cfg.auto_dir, snap_name)
                try:
                    # The cleanup boundary starts BEFORE the snapshot write:
                    # every failure from atomic_write (including a post-rename
                    # directory-fsync failure) through gzip validation, the
                    # manifest, inventory, prune, revocation and the 200 send
                    # must leave no unpaired new artifact — older pairs are
                    # never touched (atomic_write additionally removes its own
                    # renamed file on a post-rename fsync failure).
                    digest = hashlib.sha256()
                    size, sha_hex = store.atomic_write(
                        snap_path, client.stream_snapshot(token), digest)
                    if size == 0 or not store.verify_gzip_magic(snap_path):
                        raise RunnerError(500, ERR_GENERIC,
                                          "snapshot body failed validation")
                    manifest = {
                        "timestamp_utc": _ts_to_iso(ts),
                        "file": snap_name,
                        "size": size,
                        "sha256": sha_hex,
                        "source_git_commit": cfg.source_commit.lower(),
                        "inventory": client.collect_inventory(token),
                    }
                    store.write_manifest(manifest, ts)
                    prune = store.prune(cfg.keep_local)
                    payload = {
                        "file": snap_name,
                        "size": size,
                        "sha256": sha_hex,
                        "source_git_commit": cfg.source_commit.lower(),
                    }
                    LOG.info("snapshot written size=%d prune deleted=%d kept=%d "
                             "skipped=%d", size, prune["deleted"], prune["kept"],
                             prune["skipped"])
                    # Revoke BEFORE acknowledging: a revoke failure must
                    # produce a generic failure, never a 200, and no
                    # unacknowledged pair.
                    if not client.revoke_self(token):
                        revoke_attempted = True
                        raise RunnerError(500, ERR_GENERIC,
                                          "token revocation failed")
                    revoke_attempted = True
                    self._json(200, payload)  # the single acknowledgment point
                except Exception:
                    self._cleanup_new_pair(ts)
                    raise
        finally:
            if token is not None and not revoke_attempted:
                # Best-effort on earlier-failure paths only: never masks the
                # original error (already logged by revoke_self).
                client.revoke_self(token)

    def _unique_ts(self) -> str:
        for _ in range(5):
            ts = utcnow().strftime("%Y%m%dT%H%M%SZ")
            snap = os.path.join(self.cfg.auto_dir, "openbao-%s.snap" % ts)
            mani = os.path.join(self.cfg.auto_dir, "openbao-%s.manifest.json" % ts)
            if not (os.path.exists(snap) or os.path.exists(mani)):
                return ts
            time.sleep(1)
        raise RunnerError(500, ERR_GENERIC, "could not allocate snapshot timestamp")


def _ts_to_iso(ts: str) -> str:
    return "%s-%s-%sT%s:%s:%sZ" % (ts[0:4], ts[4:6], ts[6:8], ts[9:11], ts[11:13], ts[13:15])


# Serializes the complete snapshot/prune critical section: timestamp
# allocation, artifact writes, prune and the acknowledgment all happen under
# this lock so concurrent POSTs can never produce same-timestamp or
# mismatched pairs. Authentication (AppRole login) stays outside it.
_SNAPSHOT_LOCK = threading.Lock()


# ---------------------------------------------------------------------------
# entrypoint
# ---------------------------------------------------------------------------


def build_server(cfg: Config) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((cfg.listen_host, cfg.listen_port), SnapshotHandler)
    server.cfg = cfg  # type: ignore[attr-defined]
    return server


def freshness_loop(cfg: Config, stop: threading.Event) -> None:
    store = SnapshotStore(cfg)
    probe = ResticProbe(cfg)
    alert = DiscordAlert(cfg)
    while not stop.is_set():
        try:
            evaluate_freshness(cfg, store, probe, alert)
        except Exception:
            LOG.error("freshness cycle failed")
        stop.wait(cfg.freshness_minutes * 60)


def main() -> None:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    cfg = Config(os.environ)
    if not cfg.snapshot_inputs_ready():
        LOG.error("snapshot inputs incomplete; POST /snapshot will fail closed")
    if not cfg.source_commit_valid():
        LOG.error("OPENBAO_SOURCE_COMMIT unset or invalid; POST /snapshot will fail closed")
    store = SnapshotStore(cfg)
    try:
        store.ensure_dirs()
    except Exception:
        # Fail closed but keep serving /health; snapshots refuse to run.
        LOG.error("snapshot staging directory unavailable or unsafe; "
                  "snapshots will fail closed")
    stop = threading.Event()
    threading.Thread(target=freshness_loop, args=(cfg, stop), daemon=True).start()
    server = build_server(cfg)
    LOG.info("listening on port %d", cfg.listen_port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()


if __name__ == "__main__":
    main()
