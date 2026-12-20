#!/usr/bin/env python3
"""Validate zerobyte's declarative provisioning file before it reaches production.

Faithful re-implementation of the upstream zod validation that zerobyte runs on
this file at container startup (schema version 1), derived from the pinned
image version in the stack's compose file:

- v0.46.0: app/server/modules/provisioning/provisioning.ts,
  packages/core/src/restic/schemas.ts, packages/contracts/src/volumes.ts.

Checks (without resolving or printing any secret value):
- JSON parses cleanly (no duplicate keys, no NaN/Infinity, no trailing data)
- root shape: version 1, repositories[], volumes[] (unknown root keys rejected —
  upstream silently strips them, e.g. a hand-written "jobs" key would be dropped)
- every entry: non-empty id/organizationId/name, backend discriminator, and a
  config whose `backend` matches the entry's top-level `backend`
- backend-specific required fields (s3/r2/gcs/azure/rest/local/rclone/sftp;
  nfs/smb/directory/webdav/rclone/sftp), enum and port/range constraints, and
  the upstream cross-checks (`directory` readOnly must not be true; sftp
  allowUnsafeSymlinkTargets requires known-hosts verification)
- secret-reference SYNTAX only (`env://NAME`, `file://name` under /run/secrets/):
  malformed refs are rejected, refs in fields upstream would treat literally are
  rejected. Values are never fetched or echoed.
- duplicate (organizationId, id) pairs within repositories and volumes

Stdlib only (python3), so it runs identically on GitHub-hosted and self-hosted
runners. Exit 1 on any validation error; exit 0 with warnings when the file is
structurally valid but needs operator attention (restic init / deletes).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# The only zerobyte versions whose provisioning schema this validator knows.
# Bumping the compose pin without extending this table fails validation, so the
# rules can never silently drift from the binary that will parse the file.
SUPPORTED_ZEROBYTE_VERSIONS = {"v0.46.0"}
ZERBYTE_IMAGE = "ghcr.io/nicotsx/zerobyte:"

REPO_BACKENDS = {"local", "s3", "r2", "gcs", "azure", "rclone", "rest", "sftp"}
COMPRESSION_MODES = {"off", "auto", "max"}
BANDWIDTH_UNITS = {"Kbps", "Mbps", "Gbps"}
VOLUME_BACKENDS = {"nfs", "smb", "directory", "webdav", "rclone", "sftp"}
NFS_VERSIONS = {"3", "4", "4.1"}
SMB_VERS = {"1.0", "2.0", "2.1", "3.0", "auto"}
TRUSTED_ROOT_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]*$")

REPO_ENTRY_KEYS = {
    "id", "organizationId", "name", "compressionMode", "autoCheckEnabled",
    "config", "backend", "delete",
}
REPO_CONFIG_KEYS = {
    "backend", "isExistingRepository", "customPassword", "cacert", "insecureTls",
    "uploadLimit", "downloadLimit", "endpoint", "bucket", "accessKeyId",
    "secretAccessKey", "path", "projectId", "credentialsJson", "container",
    "accountName", "accountKey", "endpointSuffix", "remote", "url", "username",
    "password", "host", "port", "user", "privateKey", "skipHostKeyCheck",
    "knownHosts", "allowLegacySshRsa",
}
MANAGED_VOLUME_ENTRY_KEYS = {
    "id", "organizationId", "name", "autoRemount", "config", "backend",
    "delete", "sourceKind",
}
FILESYSTEM_VOLUME_ENTRY_KEYS = {
    "sourceKind", "agentId", "trustedRootId", "relativePath",
    "id", "organizationId", "name", "delete",
}
VOLUME_CONFIG_KEYS = {
    "backend", "server", "exportPath", "port", "version", "readOnly", "share",
    "username", "password", "guest", "mapToContainerUidGid", "vers", "domain",
    "path", "ssl", "remote", "host", "privateKey", "skipHostKeyCheck",
    "knownHosts", "allowLegacySshRsa", "allowUnsafeSymlinkTargets",
}

# Fields upstream resolves as secret references (env:// / file://). A
# secret-reference-looking value anywhere else would be stored literally, so it
# is rejected. Mirrors repository-config-secrets.ts / volume-config-secrets.ts
# at v0.46.0.
REPO_SECRET_FIELDS = {"customPassword", "cacert"}
REPO_SECRET_FIELDS_PER_BACKEND = {
    "s3": {"accessKeyId", "secretAccessKey"},
    "r2": {"accessKeyId", "secretAccessKey"},
    "gcs": {"credentialsJson"},
    "azure": {"accountKey"},
    "rest": {"username", "password"},
    "sftp": {"privateKey"},
    "local": set(),
    "rclone": set(),
}
VOLUME_SECRET_FIELDS_PER_BACKEND = {
    "smb": {"password"},
    "webdav": {"password"},
    "sftp": {"password", "privateKey"},
    "nfs": set(),
    "directory": set(),
    "rclone": set(),
}


class Report:
    """Collects errors (fail) and warnings (pass with notice). Never echoes values."""

    def __init__(self) -> None:
        self.errors: list[str] = []
        self.warnings: list[str] = []

    def error(self, where: str, problem: str) -> None:
        self.errors.append(f"{where}: {problem}")

    def warn(self, where: str, problem: str) -> None:
        self.warnings.append(f"{where}: {problem}")


def _fail(rep: Report, where: str, problem: str) -> None:
    rep.error(where, problem)


def _want_object(rep: Report, where: str, value: object) -> dict:
    if not isinstance(value, dict):
        _fail(rep, where, "must be a JSON object")
        return {}
    return value


def _non_empty_str(rep: Report, where: str, value: object) -> bool:
    if not isinstance(value, str) or not value:
        _fail(rep, where, "must be a non-empty string")
        return False
    return True


def _opt_bool(rep: Report, where: str, value: object) -> bool:
    if value is None:
        return True
    if not isinstance(value, bool):
        _fail(rep, where, "must be a boolean")
        return False
    return True


def _opt_int_port(rep: Report, where: str, value: object) -> bool:
    if value is None:
        return True
    number = None
    if isinstance(value, bool):
        _fail(rep, where, "must be an integer port in [1, 65535]")
        return False
    if isinstance(value, int):
        number = value
    elif isinstance(value, str):
        try:
            number = int(value, 10)
        except ValueError:
            _fail(rep, where, "must be an integer port in [1, 65535]")
            return False
    if number is None or not (1 <= number <= 65535):
        _fail(rep, where, "must be an integer port in [1, 65535]")
        return False
    return True


def _check_secret_ref(rep: Report, where: str, value: object, capable: bool) -> None:
    """Syntax-check env:// / file:// references; never resolve, never echo."""
    if not isinstance(value, str) or not value:
        return
    if not value.startswith(("env:", "file:")):
        return  # plain literal value: valid anywhere
    if not capable:
        _fail(
            rep, where,
            "secret references (env://, file://) are not resolved in this field by "
            "zerobyte — the string would be stored literally; move it to a "
            "secret-capable field or inline the value",
        )
        return
    if value.startswith("env://"):
        if not value[6:]:
            _fail(rep, where, "env:// reference is missing the variable name")
    elif value.startswith("file://"):
        name = value[7:].lstrip("/")
        if not name:
            _fail(rep, where, "file:// reference is missing the secret name")
        elif "/" in name or "\\" in name or "\0" in name:
            _fail(rep, where, "file:// reference must be a single path segment "
                              "(resolved under /run/secrets/)")
    else:
        # Near-miss (env:/name, env//name): upstream would store it literally.
        _fail(rep, where, "malformed secret reference (must be env://NAME or file://name)")


def _check_string_fields_secret_refs(
    rep: Report, where: str, config: dict, capable_fields: set[str]
) -> None:
    for key, value in config.items():
        if not isinstance(value, str):
            continue
        _check_secret_ref(rep, f"{where}.{key}", value, key in capable_fields)


def _check_bandwidth_limit(rep: Report, where: str, value: object) -> None:
    if value is None:
        return
    limit = _want_object(rep, where, value)
    if not limit:
        return
    enabled = limit.get("enabled")
    if enabled is not None and not isinstance(enabled, bool):
        _fail(rep, f"{where}.enabled", "must be a boolean")
    unit = limit.get("unit")
    if unit is not None and (not isinstance(unit, str) or unit not in BANDWIDTH_UNITS):
        _fail(rep, f"{where}.unit", f"must be one of {sorted(BANDWIDTH_UNITS)}")
    numeric = limit.get("value")
    if numeric is not None:
        if isinstance(numeric, bool) or not isinstance(numeric, (int, float)) or numeric <= 0:
            _fail(rep, f"{where}.value", "must be a positive number")


def _check_repo_config(rep: Report, where: str, entry: dict) -> None:
    backend = entry.get("backend")
    config = _want_object(rep, f"{where}.config", entry.get("config"))
    if not config:
        return
    unknown = sorted(set(config) - REPO_CONFIG_KEYS)
    if unknown:
        _fail(rep, f"{where}.config", f"unknown field(s) {unknown} (upstream would drop them silently)")
    config_backend = config.get("backend")
    if config_backend != backend:
        _fail(
            rep, f"{where}.config.backend",
            f"must equal the entry backend {backend!r} (zod discriminator); got "
            f"{'<missing>' if config_backend is None else '<redacted>'}",
        )
        return

    capable = set(REPO_SECRET_FIELDS) | REPO_SECRET_FIELDS_PER_BACKEND.get(backend, set())
    _check_string_fields_secret_refs(rep, f"{where}.config", config, capable)

    required: dict[str, str] = {
        "local": "path", "rclone": "remote|path",
        "s3": "endpoint|bucket|accessKeyId|secretAccessKey",
        "r2": "endpoint|bucket|accessKeyId|secretAccessKey",
        "gcs": "bucket|projectId|credentialsJson",
        "azure": "container|accountName|accountKey",
        "rest": "url",
        "sftp": "host|user|path|privateKey",
    }[backend]
    for field in required.split("|"):
        _non_empty_str(rep, f"{where}.config.{field}", config.get(field))
    if backend == "sftp":
        _opt_int_port(rep, f"{where}.config.port", config.get("port"))
    for opt in ("isExistingRepository", "insecureTls"):
        _opt_bool(rep, f"{where}.config.{opt}", config.get(opt))
    for opt in ("customPassword", "cacert"):
        value = config.get(opt)
        if value is not None and not isinstance(value, str):
            _fail(rep, f"{where}.config.{opt}", "must be a string or a secret reference")
    for opt in ("uploadLimit", "downloadLimit"):
        _check_bandwidth_limit(rep, f"{where}.config.{opt}", config.get(opt))


def _check_repo_entry(rep: Report, index: int, entry: object) -> None:
    where = f"repositories[{index}]"
    entry = _want_object(rep, where, entry)
    if not entry:
        return
    unknown = sorted(set(entry) - REPO_ENTRY_KEYS)
    if unknown:
        _fail(rep, where, f"unknown field(s) {unknown} (upstream would drop them silently)")
    for field in ("id", "organizationId", "name"):
        _non_empty_str(rep, f"{where}.{field}", entry.get(field))
    backend = entry.get("backend")
    if not isinstance(backend, str) or backend not in REPO_BACKENDS:
        _fail(rep, f"{where}.backend", f"must be one of {sorted(REPO_BACKENDS)}")
        return
    compression = entry.get("compressionMode")
    if compression is not None and (not isinstance(compression, str) or compression not in COMPRESSION_MODES):
        _fail(rep, f"{where}.compressionMode", f"must be one of {sorted(COMPRESSION_MODES)}")
    _opt_bool(rep, f"{where}.autoCheckEnabled", entry.get("autoCheckEnabled"))
    _opt_bool(rep, f"{where}.delete", entry.get("delete"))
    _check_repo_config(rep, where, entry)
    if entry.get("delete") is True:
        rep.warn(where, "delete: true removes this provisioned repository on the next startup")
    if not entry.get("delete") and not entry.get("config", {}).get("isExistingRepository"):
        rep.warn(
            where,
            "isExistingRepository is not true: if this id is not already provisioned "
            "in the live instance, startup runs restic init against it (renaming an "
            "existing id also creates a new repository + init)",
        )


def _check_volume_config(rep: Report, where: str, backend: object, config: dict) -> None:
    unknown = sorted(set(config) - VOLUME_CONFIG_KEYS)
    if unknown:
        _fail(rep, f"{where}.config", f"unknown field(s) {unknown} (upstream would drop them silently)")
    config_backend = config.get("backend")
    if config_backend != backend:
        _fail(
            rep, f"{where}.config.backend",
            "must equal the entry backend (zod discriminator)",
        )
        return

    capable = VOLUME_SECRET_FIELDS_PER_BACKEND.get(backend, set())
    _check_string_fields_secret_refs(rep, f"{where}.config", config, capable)

    if backend == "nfs":
        for field in ("server", "exportPath"):
            _non_empty_str(rep, f"{where}.config.{field}", config.get(field))
        version = config.get("version")
        if not isinstance(version, str) or version not in NFS_VERSIONS:
            _fail(rep, f"{where}.config.version", f"must be one of {sorted(NFS_VERSIONS)}")
        _opt_int_port(rep, f"{where}.config.port", config.get("port"))
        _opt_bool(rep, f"{where}.config.readOnly", config.get("readOnly"))
    elif backend == "smb":
        for field in ("server", "share"):
            _non_empty_str(rep, f"{where}.config.{field}", config.get(field))
        vers = config.get("vers")
        if vers is not None and (not isinstance(vers, str) or vers not in SMB_VERS):
            _fail(rep, f"{where}.config.vers", f"must be one of {sorted(SMB_VERS)}")
        _opt_int_port(rep, f"{where}.config.port", config.get("port"))
        for opt in ("readOnly", "guest", "mapToContainerUidGid"):
            _opt_bool(rep, f"{where}.config.{opt}", config.get(opt))
        for opt in ("username", "password", "domain"):
            value = config.get(opt)
            if value is not None and not isinstance(value, str):
                _fail(rep, f"{where}.config.{opt}", "must be a string or a secret reference")
    elif backend == "directory":
        _non_empty_str(rep, f"{where}.config.path", config.get("path"))
        if config.get("readOnly") is True:
            _fail(
                rep, f"{where}.config.readOnly",
                "directory volumes must not set readOnly: true (read-only comes "
                "from the compose :ro mount)",
            )
    elif backend == "webdav":
        for field in ("server", "path"):
            _non_empty_str(rep, f"{where}.config.{field}", config.get(field))
        _opt_int_port(rep, f"{where}.config.port", config.get("port"))
        for opt in ("readOnly", "ssl"):
            _opt_bool(rep, f"{where}.config.{opt}", config.get(opt))
        for opt in ("username", "password"):
            value = config.get(opt)
            if value is not None and not isinstance(value, str):
                _fail(rep, f"{where}.config.{opt}", "must be a string or a secret reference")
    elif backend == "rclone":
        for field in ("remote", "path"):
            _non_empty_str(rep, f"{where}.config.{field}", config.get(field))
        _opt_bool(rep, f"{where}.config.readOnly", config.get("readOnly"))
    elif backend == "sftp":
        for field in ("host", "username", "path"):
            _non_empty_str(rep, f"{where}.config.{field}", config.get(field))
        _opt_int_port(rep, f"{where}.config.port", config.get("port"))
        for opt in ("password", "privateKey", "knownHosts"):
            value = config.get(opt)
            if value is not None and not isinstance(value, str):
                _fail(rep, f"{where}.config.{opt}", "must be a string or a secret reference")
        for opt in ("readOnly", "skipHostKeyCheck", "allowLegacySshRsa", "allowUnsafeSymlinkTargets"):
            _opt_bool(rep, f"{where}.config.{opt}", config.get(opt))
        if config.get("allowUnsafeSymlinkTargets") is True:
            skip = config.get("skipHostKeyCheck", False)
            known_hosts = config.get("knownHosts")
            if skip or not (isinstance(known_hosts, str) and known_hosts.strip()):
                _fail(
                    rep, f"{where}.config.allowUnsafeSymlinkTargets",
                    "requires host key verification with known hosts "
                    "(skipHostKeyCheck false and a non-empty knownHosts)",
                )


def _check_volume_entry(rep: Report, index: int, entry: object) -> None:
    where = f"volumes[{index}]"
    entry = _want_object(rep, where, entry)
    if not entry:
        return
    source_kind = entry.get("sourceKind")
    for field in ("id", "organizationId", "name"):
        _non_empty_str(rep, f"{where}.{field}", entry.get(field))
    _opt_bool(rep, f"{where}.delete", entry.get("delete"))
    if entry.get("delete") is True:
        rep.warn(where, "delete: true removes this provisioned volume on the next startup")

    if source_kind == "filesystem":
        unknown = sorted(set(entry) - FILESYSTEM_VOLUME_ENTRY_KEYS)
        if unknown:
            _fail(rep, where, f"unknown field(s) {unknown} for a filesystem (trusted) volume")
        _non_empty_str(rep, f"{where}.agentId", entry.get("agentId"))
        root_id = entry.get("trustedRootId")
        if not isinstance(root_id, str) or not (1 <= len(root_id) <= 64) or not TRUSTED_ROOT_ID_RE.match(root_id):
            _fail(rep, f"{where}.trustedRootId",
                  "must be [a-zA-Z0-9][a-zA-Z0-9._-]* with length 1..64")
        relative = entry.get("relativePath")
        if relative is not None:
            if not isinstance(relative, str):
                _fail(rep, f"{where}.relativePath", "must be a string")
            elif "\0" in relative:
                _fail(rep, f"{where}.relativePath", "must not contain a null byte")
            elif "\\" in relative:
                _fail(rep, f"{where}.relativePath", "must use '/' separators")
            elif relative.startswith("/") or re.match(r"^[a-zA-Z]:", relative):
                _fail(rep, f"{where}.relativePath", "must be relative to the trusted root")
            elif any(seg == ".." for seg in relative.split("/")):
                _fail(rep, f"{where}.relativePath", "must not traverse outside its root")
        return

    if source_kind not in (None, "managed"):
        _fail(rep, f"{where}.sourceKind", "must be 'managed' or 'filesystem'")
        return
    unknown = sorted(set(entry) - MANAGED_VOLUME_ENTRY_KEYS)
    if unknown:
        _fail(rep, where, f"unknown field(s) {unknown} (upstream would drop them silently)")
    backend = entry.get("backend")
    if not isinstance(backend, str) or backend not in VOLUME_BACKENDS:
        _fail(rep, f"{where}.backend", f"must be one of {sorted(VOLUME_BACKENDS)}")
        return
    _opt_bool(rep, f"{where}.autoRemount", entry.get("autoRemount"))
    config = _want_object(rep, f"{where}.config", entry.get("config"))
    if config:
        _check_volume_config(rep, where, backend, config)


def _parse_json(text: str) -> object:
    duplicates: list[str] = []

    def pairs_hook(pairs: list[tuple[str, object]]) -> dict:
        seen: set[str] = set()
        out: dict = {}
        for key, value in pairs:
            if key in seen:
                duplicates.append(key)
            seen.add(key)
            out[key] = value
        return out

    def no_constant(constant: str) -> object:
        raise ValueError(f"invalid JSON constant {constant}")

    return json.loads(text, object_pairs_hook=pairs_hook, parse_constant=no_constant), duplicates


def read_provisioning(path: Path) -> tuple[object, list[str]]:
    text = path.read_text(encoding="utf-8-sig")
    obj, duplicates = _parse_json(text)
    return obj, duplicates


def extract_pinned_version(compose_text: str) -> str | None:
    versions = sorted(set(re.findall(
        rf"^\s*image:\s*{re.escape(ZERBYTE_IMAGE)}(\S+)", compose_text, flags=re.MULTILINE)))
    if not versions:
        return None
    if len(versions) > 1:
        return ",".join(versions)
    return versions[0]


def validate(document: object, duplicate_keys: list[str], pinned_version: str | None,
             rep: Report, compose_provided: bool = False) -> tuple[int, int]:
    if duplicate_keys:
        _fail(rep, "$", "duplicate JSON object keys (upstream JSON.parse would keep the last)")
    root = _want_object(rep, "$", document)
    if not root:
        return 0, 0
    unknown = sorted(set(root) - {"version", "repositories", "volumes"})
    if unknown:
        _fail(
            rep, "$",
            f"unknown top-level key(s) {unknown}: schema v1 provisions repositories "
            "and volumes ONLY — backup jobs, schedules, retention and notifications "
            "are not file-provisioned and would be silently dropped upstream",
        )
    version = root.get("version", 1)
    if isinstance(version, bool) or not isinstance(version, int) or version != 1:
        _fail(rep, "$.version", "must be the integer 1")

    repositories = root.get("repositories", [])
    volumes = root.get("volumes", [])
    if not isinstance(repositories, list):
        _fail(rep, "$.repositories", "must be an array")
        repositories = []
    if not isinstance(volumes, list):
        _fail(rep, "$.volumes", "must be an array")
        volumes = []

    seen_repo: set[tuple[str, str]] = set()
    for index, entry in enumerate(repositories):
        _check_repo_entry(rep, index, entry)
        entry = entry if isinstance(entry, dict) else {}
        key = (str(entry.get("organizationId")), str(entry.get("id")))
        if key in seen_repo:
            _fail(rep, f"repositories[{index}]",
                  "duplicate (organizationId, id) pair (upstream superRefine rejects it)")
        seen_repo.add(key)

    seen_volume: set[tuple[str, str]] = set()
    for index, entry in enumerate(volumes):
        _check_volume_entry(rep, index, entry)
        entry = entry if isinstance(entry, dict) else {}
        key = (str(entry.get("organizationId")), str(entry.get("id")))
        if key in seen_volume:
            _fail(rep, f"volumes[{index}]",
                  "duplicate (organizationId, id) pair (upstream superRefine rejects it)")
        seen_volume.add(key)

    if not compose_provided:
        pinned_version = None
    if pinned_version is None and compose_provided:
        _fail(rep, "compose", f"no `{ZERBYTE_IMAGE}<tag>` image found — cannot tie validation to the pinned version")
    elif pinned_version is not None and pinned_version not in SUPPORTED_ZEROBYTE_VERSIONS:
        _fail(
            rep, "compose",
            f"pinned zerobyte version {pinned_version} is not covered by this validator "
            f"(covers {sorted(SUPPORTED_ZEROBYTE_VERSIONS)}); update the validator against "
            "the new upstream provisioning schema before deploying",
        )
    return len(repositories), len(volumes)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--file", required=True, help="path to provisioning.json")
    parser.add_argument("--compose", help="path to the stack compose.yaml (ties validation to the pinned image)")
    args = parser.parse_args(argv)

    rep = Report()
    file_path = Path(args.file)
    try:
        document, duplicates = read_provisioning(file_path)
    except (OSError, ValueError) as exc:
        print(f"FAIL {file_path}: not valid JSON ({type(exc).__name__}: {exc})")
        return 1

    pinned_version = None
    if args.compose:
        try:
            pinned_version = extract_pinned_version(Path(args.compose).read_text(encoding="utf-8"))
        except OSError as exc:
            print(f"FAIL compose: cannot read {args.compose} ({exc})")
            return 1

    repos, volumes = validate(document, duplicates, pinned_version, rep, compose_provided=bool(args.compose))
    for message in rep.errors:
        print(f"FAIL {message}")
    for message in rep.warnings:
        print(f"WARN {message}")
    if rep.errors:
        print(f"validation failed: {len(rep.errors)} error(s), {len(rep.warnings)} warning(s)")
        return 1
    version_note = f" (pinned zerobyte {pinned_version})" if pinned_version else ""
    print(f"OK{version_note}: {repos} repositor{'y' if repos == 1 else 'ies'}, "
          f"{volumes} volume{'' if volumes == 1 else 's'}; "
          f"{len(rep.warnings)} warning(s); no secret values read or printed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
