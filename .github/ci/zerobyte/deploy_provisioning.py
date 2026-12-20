#!/usr/bin/env python3
"""Apply the merged zerobyte provisioning file to production via Arcane, then verify.

Sequence (all calls go through the Arcane API as X-API-Key; the key is read from
the ARCANE_API_KEY environment variable and is never logged):

1. POST /agents/0/gitops/syncs/<syncId>?action=sync  — sync the gitops sync that
   owns the Backups project (idempotent; brings the project files to the branch
   head, which is the merged commit being deployed).
2. Poll GET .../gitops/syncs/<syncId>/status until lastSyncCommit equals the
   expected commit (the exact merged SHA) and lastSyncStatus is success.
3. Snapshot the zerobyte container id from GET .../projects/<projectId>/runtime.
4. POST .../projects/<projectId>/deploy?action=redeploy with body
   {"forceRecreate": true, "pullPolicy": "missing"} — recreates only this
   project's single service (zerobyte; the provisioning file is applied at
   container startup, so a recreate is required) without pulling an image that
   is already present.
5. Poll runtime until the container id changed (proves the recreate happened)
   and status is running. If the container was never recreated, fail loudly.
6. Check zerobyte answers HTTP < 500 (read-only, unauthenticated).
7. Download the fresh container's logs until the upstream success line
   ("Synchronized N provisioned repositor... and M provisioned volume(s)")
   appears, then assert "Provisioning sync failed" is absent.
8. Final runtime check: lastSyncCommit == expected commit and zerobyte running.

The Backups project contains exactly one service (zerobyte), so a project
redeploy cannot touch any other service.

Stdlib only. Every failure exits non-zero with a `FAIL` line so the workflow
step fails visibly; a `--dry-run` mode performs the read-only checks only.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

PROVISIONING_SUCCESS_MARKER = "provisioned repositor"
PROVISIONING_FAILURE_MARKER = "Provisioning sync failed"


class DeployError(Exception):
    """A deployment or verification failure (message is log-safe)."""


class ArcaneClient:
    def __init__(self, host: str, api_key: str, timeout: float = 30.0) -> None:
        self.base = host.rstrip("/") + "/api"
        self.api_key = api_key
        self.timeout = timeout

    def request(self, method: str, path: str, query: dict[str, str] | None = None,
                body: dict[str, Any] | None = None, timeout: float | None = None) -> tuple[int, str]:
        url = self.base + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(
            url, data=data, method=method,
            headers={
                "X-API-Key": self.api_key,
                **({"Content-Type": "application/json"} if data else {}),
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout or self.timeout) as response:
                return response.status, response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "replace")[:300]
            except Exception:  # noqa: BLE001 - best-effort diagnostics only
                pass
            raise DeployError(f"Arcane {method} {path} returned HTTP {exc.code}{_compact(detail)}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise DeployError(f"Arcane {method} {path} failed: {_reason(exc)}") from exc

    def json_request(self, method: str, path: str, query: dict[str, str] | None = None,
                     body: dict[str, Any] | None = None, timeout: float | None = None) -> Any:
        status, text = self.request(method, path, query, body, timeout)
        try:
            payload = json.loads(text)
        except ValueError as exc:
            raise DeployError(f"Arcane {method} {path} returned non-JSON body (HTTP {status})") from exc
        if isinstance(payload, dict):
            if payload.get("success") is False:
                raise DeployError(f"Arcane {method} {path} reported success=false")
            data = payload.get("data")
            if isinstance(data, dict) and data.get("success") is False:
                message = data.get("message") or data.get("error") or "no message"
                raise DeployError(f"Arcane {method} {path} reported failure: {message}")
            return data if isinstance(payload, dict) and "data" in payload else payload
        return payload


def _compact(text: str) -> str:
    text = text.strip().replace("\n", " ")
    return f": {text}" if text else ""


def _reason(exc: Exception) -> str:
    text = str(exc)
    # urllib URLErrors embed the URL but never the API key (which travels in a header)
    return text if len(text) < 200 else text[:197] + "..."


def trigger_sync(client: ArcaneClient, sync_id: str) -> str | None:
    data = client.json_request("POST", f"/agents/0/gitops/syncs/{sync_id}", query={"action": "sync"})
    if isinstance(data, dict):
        return data.get("message")
    return None


def get_sync_status(client: ArcaneClient, sync_id: str) -> dict[str, Any]:
    data = client.json_request("GET", f"/agents/0/gitops/syncs/{sync_id}/status")
    if not isinstance(data, dict):
        raise DeployError("gitops sync status response had unexpected shape")
    return data


def wait_for_sync_commit(client: ArcaneClient, sync_id: str, expected: str,
                         timeout: float, interval: float) -> None:
    deadline = time.monotonic() + timeout
    last = ""
    while True:
        status = get_sync_status(client, sync_id)
        last = f"commit={status.get('lastSyncCommit')} status={status.get('lastSyncStatus')}"
        error = status.get("lastSyncError")
        if status.get("lastSyncStatus") not in (None, "success"):
            raise DeployError(f"gitops sync failed ({status.get('lastSyncStatus')}){_compact(str(error or ''))}")
        if status.get("lastSyncCommit") == expected:
            print(f"[ok] sync commit matches merged commit {expected}")
            return
        if time.monotonic() >= deadline:
            raise DeployError(
                f"timed out waiting for the sync commit to become {expected} (last: {last}); "
                "if main moved on, the newer commit's own run applies it"
            )
        time.sleep(interval)


def get_runtime(client: ArcaneClient, project_id: str) -> dict[str, Any]:
    data = client.json_request("GET", f"/agents/0/projects/{project_id}/runtime")
    if not isinstance(data, dict):
        raise DeployError("project runtime response had unexpected shape")
    return data


def zerobyte_service(runtime: dict[str, Any]) -> dict[str, Any]:
    services = runtime.get("runtimeServices")
    if not isinstance(services, list) or not services:
        raise DeployError("project runtime lists no services")
    for service in services:
        if isinstance(service, dict) and service.get("name") == "zerobyte":
            return service
    raise DeployError("project runtime does not include a 'zerobyte' service "
                      "(the Backups project must contain exactly zerobyte)")


def deploy_project(client: ArcaneClient, project_id: str) -> None:
    client.json_request(
        "POST", f"/agents/0/projects/{project_id}/deploy",
        query={"action": "redeploy"},
        body={"forceRecreate": True, "pullPolicy": "missing"},
        timeout=300.0,
    )
    print("[ok] redeploy requested (forceRecreate, pullPolicy=missing)")


def wait_for_recreate(client: ArcaneClient, project_id: str, previous_container: str,
                      timeout: float, interval: float) -> str:
    deadline = time.monotonic() + timeout
    while True:
        try:
            service = zerobyte_service(get_runtime(client, project_id))
        except DeployError as exc:
            if time.monotonic() >= deadline:
                raise
            print(f"[..] runtime not readable yet ({exc}); retrying")
            time.sleep(interval)
            continue
        container = str(service.get("containerId") or "")
        if container and container != previous_container:
            if service.get("status") not in ("running", None):
                # recreated but not yet up: keep polling until the deadline
                if time.monotonic() >= deadline:
                    raise DeployError(f"zerobyte recreated but status is {service.get('status')!r}")
                time.sleep(interval)
                continue
            print(f"[ok] zerobyte recreated (container {container[:12]}...) status={service.get('status')}")
            return container
        if time.monotonic() >= deadline:
            if container == previous_container:
                raise DeployError(
                    "zerobyte container was NOT recreated by the redeploy — a changed "
                    "provisioning file is only read at container startup, so this deploy "
                    "did not apply; refusing to report success"
                )
            raise DeployError(f"timed out waiting for zerobyte to be recreated and running (status={service.get('status')!r})")
        time.sleep(interval)


def check_http(zerobyte_url: str, timeout: float = 15.0) -> int:
    request = urllib.request.Request(zerobyte_url, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            code = response.status
    except urllib.error.HTTPError as exc:
        code = exc.code
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise DeployError(f"zerobyte HTTP check failed for {zerobyte_url}: {_reason(exc)}") from exc
    if code >= 500:
        raise DeployError(f"zerobyte HTTP check returned {code} (>=500)")
    print(f"[ok] zerobyte answers HTTP {code} on {zerobyte_url}")
    return code


def download_logs(client: ArcaneClient, container_id: str) -> str:
    status, text = client.request("GET", f"/agents/0/containers/{container_id}/logs/download")
    if status != 200:
        raise DeployError(f"container logs download returned HTTP {status}")
    return text


def wait_for_provisioning_logs(client: ArcaneClient, container_id: str,
                               timeout: float, interval: float) -> str:
    deadline = time.monotonic() + timeout
    logs = ""
    while True:
        try:
            logs = download_logs(client, container_id)
        except DeployError as exc:
            if time.monotonic() >= deadline:
                raise
            print(f"[..] logs not readable yet ({exc}); retrying")
            time.sleep(interval)
            continue
        if PROVISIONING_SUCCESS_MARKER in logs:
            break
        if PROVISIONING_FAILURE_MARKER in logs:
            break
        if time.monotonic() >= deadline:
            raise DeployError(
                "timed out waiting for the provisioning startup line in the zerobyte "
                "container logs; provisioning may not have run"
            )
        time.sleep(interval)
    if PROVISIONING_FAILURE_MARKER in logs:
        line = next(
            (l for l in logs.splitlines() if PROVISIONING_FAILURE_MARKER in l), "")
        raise DeployError(
            "zerobyte logged a provisioning failure at startup: "
            + (line[:200] if line else PROVISIONING_FAILURE_MARKER)
        )
    if not logs.strip():
        raise DeployError("container logs are empty; cannot confirm provisioning ran")
    line = next((l for l in logs.splitlines() if PROVISIONING_SUCCESS_MARKER in l), "")
    print("[ok] provisioning startup log: " + (line[-160:] if line else PROVISIONING_SUCCESS_MARKER))
    return logs


def final_verify(client: ArcaneClient, project_id: str, expected: str) -> dict[str, Any]:
    runtime = get_runtime(client, project_id)
    service = zerobyte_service(runtime)
    if service.get("status") != "running":
        raise DeployError(f"final check: zerobyte status is {service.get('status')!r}, expected 'running'")
    commit = runtime.get("lastSyncCommit")
    if commit != expected:
        raise DeployError(f"final check: project lastSyncCommit is {commit!r}, expected {expected!r}")
    print(f"[ok] final: zerobyte running, project pinned at merged commit {expected}")
    return runtime


def run(args: argparse.Namespace) -> int:
    api_key = os.environ.get("ARCANE_API_KEY")
    if not api_key:
        print("FAIL ARCANE_API_KEY environment variable is not set")
        return 2
    client = ArcaneClient(args.host, api_key)

    message = trigger_sync(client, args.sync_id)
    print(f"[ok] gitops sync triggered{_compact(str(message))}" if message else "[ok] gitops sync triggered")

    wait_for_sync_commit(client, args.sync_id, args.expected_commit,
                         args.sync_timeout, args.poll_interval)

    pre_container = str(zerobyte_service(get_runtime(client, args.project_id)).get("containerId") or "")
    print(f"[..] zerobyte container before deploy: {pre_container[:12] or '<unknown>'}...")

    deploy_project(client, args.project_id)
    container = wait_for_recreate(client, args.project_id, pre_container,
                                  args.recreate_timeout, args.poll_interval)

    wait_for_provisioning_logs(client, container, args.log_timeout, args.poll_interval)
    check_http(args.zerobyte_url)
    final_verify(client, args.project_id, args.expected_commit)
    print("deploy verified: provisioning file applied at startup, zerobyte healthy")
    return 0


def dry_run(args: argparse.Namespace) -> int:
    """Read-only mode: verify current state without triggering a sync or deploy."""
    api_key = os.environ.get("ARCANE_API_KEY")
    if not api_key:
        print("FAIL ARCANE_API_KEY environment variable is not set")
        return 2
    client = ArcaneClient(args.host, api_key)
    status = get_sync_status(client, args.sync_id)
    print(f"[ok] sync status: commit={status.get('lastSyncCommit')} status={status.get('lastSyncStatus')}")
    runtime = get_runtime(client, args.project_id)
    service = zerobyte_service(runtime)
    print(f"[ok] zerobyte: status={service.get('status')} container={str(service.get('containerId'))[:12]}...")
    check_http(args.zerobyte_url)
    if runtime.get("lastSyncCommit") != args.expected_commit:
        print(f"WARN project lastSyncCommit {runtime.get('lastSyncCommit')!r} != expected {args.expected_commit!r}")
    else:
        print(f"[ok] project pinned at {args.expected_commit}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--host", required=True, help="Arcane base URL, e.g. https://arcane.example.com")
    parser.add_argument("--sync-id", required=True, help="Arcane gitops sync id that owns the Backups project")
    parser.add_argument("--project-id", required=True, help="Arcane project id of the Backups project")
    parser.add_argument("--expected-commit", required=True, help="the exact merged commit that must be applied")
    parser.add_argument("--zerobyte-url", default="https://backup.patates.club",
                        help="public zerobyte URL for the read-only HTTP health check")
    parser.add_argument("--sync-timeout", type=float, default=120.0)
    parser.add_argument("--recreate-timeout", type=float, default=180.0)
    parser.add_argument("--log-timeout", type=float, default=180.0)
    parser.add_argument("--poll-interval", type=float, default=3.0)
    parser.add_argument("--dry-run", action="store_true",
                        help="read-only checks only (no sync, no redeploy)")
    args = parser.parse_args(argv)
    try:
        return dry_run(args) if args.dry_run else run(args)
    except DeployError as exc:
        print(f"FAIL {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
