#!/usr/bin/env python3
"""Validate the ReverseProxy cloudflared ingress config (validate-only CI).

Checks ReverseProxy/cloudflared/config.yml (the locally-managed tunnel's
runtime ingress, see ReverseProxy/TUNNEL.md) against the Caddy site ports:

- exactly one `tunnel:` + one `credentials-file:` header pair, consistent
  with each other (credentials file basename == <tunnel>.json);
- ingress non-empty and the LAST rule is the http_status:404 catch-all;
- hostnames unique and under .patates.club;
- every hostname service is http://caddy:<port> where <port> appears as a
  site port in ReverseProxy/Caddyfile (parsed from site blocks);
- no secret-shaped strings anywhere in the file.

Read-only: no network, no secrets, no Cloudflare API, no deploy. The parser
is a strict line-based YAML subset on purpose: cloudflared would silently
drop duplicate top-level keys (real YAML "last one wins"), so duplicates are
rejected, and unknown keys are drift the validator refuses to guess about
(same philosophy as .github/ci/zerobyte/validate_provisioning.py).

Usage:
    python3 validate_config.py --config ReverseProxy/cloudflared/config.yml \
                               --caddyfile ReverseProxy/Caddyfile

Exit 0 = valid, 1 = invalid. Validator output names hostnames, ports and
line numbers only — never file values that look secret-shaped.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

DOMAIN_SUFFIX = ".patates.club"
CATCH_ALL_SERVICE = "http_status:404"
ALLOWED_HEADER_KEYS = ("tunnel", "credentials-file", "ingress")
ALLOWED_INGRESS_KEYS = ("hostname", "service")

TUNNEL_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
SERVICE_RE = re.compile(r"^http://caddy:(\d+)$")
CADDY_SITE_PORT_RE = re.compile(r"^\s*:\s*(\d+)\s*\{")

# Secret shapes: private keys, AWS key ids, JWTs, and long base64/hex blobs.
# Tunnel UUIDs contain dashes (no run of hex longer than 12 chars) and
# .patates.club hostnames are far shorter, so they cannot trip these.
SECRET_PATTERNS = [
    ("private key block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("aws-access-key-id", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
    ("base64-blob", re.compile(r"\b[A-Za-z0-9+/]{43,}={0,2}\b")),
    ("hex-blob", re.compile(r"\b[0-9a-fA-F]{32,}\b")),
    ("credential-keyword", re.compile(r"\b(password|passwd|api[_-]?key|secret|token)\b\s*[:=]", re.IGNORECASE)),
]


def strip_comment(line: str) -> str:
    """Drop a trailing # comment (values in this config never contain #)."""
    if line.lstrip().startswith("#"):
        return ""
    idx = line.find(" #")
    return line if idx == -1 else line[:idx]


def parse_caddyfile_ports(text: str) -> set[int]:
    """Site ports from a Caddyfile: every `:PORT {` site-address line."""
    ports: set[int] = set()
    for line in text.splitlines():
        stripped = strip_comment(line)
        if not stripped.strip():
            continue
        match = CADDY_SITE_PORT_RE.match(stripped)
        if match:
            ports.add(int(match.group(1)))
    return ports


def _add_key(entry: dict[str, str], key: str, value: str, lineno: int,
             errors: list[str]) -> None:
    if key not in ALLOWED_INGRESS_KEYS:
        errors.append(
            f"line {lineno}: unknown ingress key '{key}' (allowed: "
            f"{', '.join(ALLOWED_INGRESS_KEYS)}) — drift guard")
        return
    if key in entry:
        errors.append(
            f"line {lineno}: duplicate key '{key}' in one ingress entry "
            f"(cloudflared would silently use the last one)")
        return
    entry[key] = value


def parse_config(text: str) -> tuple[dict[str, str], list[dict[str, str]],
                                     list[str]]:
    """Parse the config.yml subset. Returns (header, ingress, errors).

    Unknown top-level keys and malformed lines are errors (drift guard).
    Duplicate keys are errors anywhere.
    """
    errors: list[str] = []
    header: dict[str, str] = {}
    ingress: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    in_ingress = False

    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = strip_comment(raw).rstrip()
        if not line.strip():
            continue
        stripped = line.strip()

        if stripped.startswith("- "):
            if not in_ingress:
                errors.append(
                    f"line {lineno}: list item outside 'ingress:'")
                continue
            current = {}
            ingress.append(current)
            rest = stripped[2:].strip()
            if rest:
                key, sep, value = rest.partition(":")
                if not sep:
                    errors.append(
                        f"line {lineno}: malformed list item (expected "
                        f"'key: value')")
                    continue
                _add_key(current, key.strip(), value.strip(), lineno, errors)
            continue

        if line[:1] in (" ", "\t"):
            # Continuation line inside the current ingress entry.
            if not in_ingress or current is None:
                errors.append(f"line {lineno}: unexpected indented line")
                continue
            key, sep, value = stripped.partition(":")
            if not sep:
                errors.append(
                    f"line {lineno}: malformed ingress line (expected "
                    f"'key: value')")
                continue
            _add_key(current, key.strip(), value.strip(), lineno, errors)
            continue

        # Top-level key.
        key, sep, value = stripped.partition(":")
        if not sep:
            errors.append(
                f"line {lineno}: malformed top-level line (expected "
                f"'key: value')")
            continue
        key = key.strip()
        value = value.strip()
        if key not in ALLOWED_HEADER_KEYS:
            errors.append(
                f"line {lineno}: unknown top-level key '{key}' (allowed: "
                f"{', '.join(ALLOWED_HEADER_KEYS)}) — drift guard")
            continue
        if key in header:
            errors.append(
                f"line {lineno}: duplicate top-level key '{key}' "
                f"(cloudflared would silently use the last one)")
            continue
        if key == "ingress":
            in_ingress = True
            if value:
                errors.append(
                    f"line {lineno}: 'ingress:' must be a list, not an "
                    f"inline value")
        header[key] = value

    return header, ingress, errors


def validate_config(header: dict[str, str], ingress: list[dict[str, str]],
                    caddy_ports: set[int], errors: list[str]) -> None:
    """Structural checks on the parsed config (appends to errors)."""
    tunnel = header.get("tunnel")
    if not tunnel:
        errors.append("missing 'tunnel:' header")
    elif not TUNNEL_RE.match(tunnel):
        errors.append("'tunnel:' is not a UUID")

    credentials = header.get("credentials-file")
    if not credentials:
        errors.append("missing 'credentials-file:' header")
    elif tunnel and not credentials.endswith(f"/{tunnel}.json"):
        errors.append(
            "credentials-file does not point at <tunnel>.json — compose "
            "mounts the credentials exactly at /etc/cloudflared/<tunnel>.json")

    if "ingress" not in header:
        errors.append("missing 'ingress:' section")
        return
    if not ingress:
        errors.append("ingress is empty — every route would fall to the "
                      "default 404 behavior")
        return

    last = ingress[-1]
    if "hostname" in last:
        errors.append(
            "last ingress rule has a hostname — the http_status:404 "
            "catch-all must be LAST (without a hostname)")
    if last.get("service") != CATCH_ALL_SERVICE:
        errors.append(
            f"last ingress rule must be the '{CATCH_ALL_SERVICE}' catch-all")

    seen: dict[str, int] = {}
    for idx, entry in enumerate(ingress[:-1], start=1):
        where = f"ingress rule {idx}"
        hostname = entry.get("hostname")
        if not hostname:
            errors.append(
                f"{where}: no hostname — only the final catch-all may "
                f"omit one")
            continue
        if not hostname.endswith(DOMAIN_SUFFIX) or hostname == DOMAIN_SUFFIX:
            errors.append(
                f"{where}: hostname does not end with '{DOMAIN_SUFFIX}'")
        if hostname in seen:
            errors.append(
                f"{where}: duplicate hostname (first seen in ingress rule "
                f"{seen[hostname]}) — the first match would win, shadowing "
                f"this rule")
        else:
            seen[hostname] = idx

        service = entry.get("service")
        if not service:
            errors.append(f"{where}: no service")
            continue
        if service.startswith("http_status"):
            errors.append(
                f"{where}: http_status service would shadow every rule "
                f"after it — only the final catch-all may use http_status")
            continue
        match = SERVICE_RE.match(service)
        if not match:
            errors.append(
                f"{where}: service must be http://caddy:<port> "
                f"(got a different shape)")
            continue
        port = int(match.group(1))
        if port not in caddy_ports:
            errors.append(
                f"{where}: caddy port {port} is not a site port in the "
                f"Caddyfile — no site is listening there")


def scan_secrets(text: str, errors: list[str]) -> None:
    for lineno, line in enumerate(text.splitlines(), start=1):
        for name, pattern in SECRET_PATTERNS:
            if pattern.search(line):
                errors.append(
                    f"line {lineno}: secret-shaped string detected "
                    f"({name}) — the tunnel config must never carry "
                    f"credential material")


def validate_file(config_path: Path, caddyfile_path: Path) -> int:
    errors: list[str] = []

    config_text = config_path.read_text()
    header, ingress, parse_errors = parse_config(config_text)
    errors.extend(parse_errors)

    caddy_text = caddyfile_path.read_text()
    caddy_ports = parse_caddyfile_ports(caddy_text)
    if not caddy_ports:
        errors.append("no site ports parsed from the Caddyfile — parser "
                      "out of sync with the Caddyfile shape")

    validate_config(header, ingress, caddy_ports, errors)
    scan_secrets(config_text, errors)

    if errors:
        for error in errors:
            print(f"FAIL: {error}")
        print(f"validation failed: {len(errors)} error(s) in "
              f"{config_path}")
        return 1

    routes = sum(1 for entry in ingress if "hostname" in entry)
    print(f"OK ({config_path}): tunnel header + credentials-file consistent, "
          f"{routes} hostname route(s) + http_status:404 catch-all last, "
          f"all services target Caddy site ports, no secret-shaped strings")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", required=True, type=Path,
                        help="path to cloudflared config.yml")
    parser.add_argument("--caddyfile", required=True, type=Path,
                        help="path to the Caddyfile providing the site ports")
    args = parser.parse_args(argv)

    try:
        return validate_file(args.config, args.caddyfile)
    except FileNotFoundError as exc:
        print(f"FAIL: file not found: {exc.filename}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
