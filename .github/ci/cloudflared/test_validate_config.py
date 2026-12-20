#!/usr/bin/env python3
"""Tests for the cloudflared config validator.

Run: python3 .github/ci/cloudflared/test_validate_config.py

Fixture layout follows the zerobyte provisioning CI (PR #9): one valid
fixture, and one invalid fixture per failure class — each invalid fixture
must fail for its own reason, never accidentally. No network, no secrets,
no production call.
"""

from __future__ import annotations

import contextlib
import io
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import validate_config  # noqa: E402

REPO_ROOT = HERE.parents[2]
FIXTURES = HERE / "fixtures"
REAL_CONFIG = REPO_ROOT / "ReverseProxy" / "cloudflared" / "config.yml"
REAL_CADDYFILE = REPO_ROOT / "ReverseProxy" / "Caddyfile"


def run_validator(*argv: str) -> tuple[int, str]:
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = validate_config.main(list(argv))
    return code, buffer.getvalue()


def run_real_config(config: Path = REAL_CONFIG) -> tuple[int, str]:
    return run_validator("--config", str(config),
                         "--caddyfile", str(REAL_CADDYFILE))


class CaddyfileParserTests(unittest.TestCase):
    def test_real_caddyfile_ports(self) -> None:
        ports = validate_config.parse_caddyfile_ports(REAL_CADDYFILE.read_text())
        self.assertEqual(ports, {8080, 8081, 8082, 8084, 8085, 8086, 8087,
                                 8089, 8090, 8091, 8092, 8093, 8094, 8095})

    def test_comments_and_indentation_are_ignored(self) -> None:
        text = "# :9999 {\n\n:8080 {\n  reverse_proxy app:80\n}\n"
        self.assertEqual(validate_config.parse_caddyfile_ports(text), {8080})

    def test_site_ports_require_a_block(self) -> None:
        # A bare port mention inside a directive is not a site block.
        text = ":8080 {\n  respond \"port 8099 not a site\" 200\n}\n"
        self.assertEqual(validate_config.parse_caddyfile_ports(text), {8080})


class ValidatorTests(unittest.TestCase):
    def test_valid_fixture_passes(self) -> None:
        code, out = run_validator("--config",
                                  str(FIXTURES / "valid" / "routes.yml"),
                                  "--caddyfile", str(REAL_CADDYFILE))
        self.assertEqual(code, 0, out)
        self.assertIn("OK", out)
        self.assertIn("3 hostname route(s)", out)

    def test_real_config_passes(self) -> None:
        # The real config.yml must always be valid: header pair consistent,
        # catch-all last, hostnames unique under .patates.club, every service
        # a real Caddy site port, no secret-shaped strings.
        code, out = run_real_config()
        self.assertEqual(code, 0, out)

    def test_every_invalid_fixture_fails(self) -> None:
        for fixture in sorted((FIXTURES / "invalid").glob("*.yml")):
            with self.subTest(fixture=fixture.name):
                code, out = run_validator("--config", str(fixture),
                                          "--caddyfile", str(REAL_CADDYFILE))
                self.assertEqual(code, 1, f"{fixture.name} unexpectedly "
                                          f"passed:\n{out}")
                self.assertIn("FAIL", out)
                self.assertIn("validation failed", out)

    def test_each_invalid_fixture_fails_for_its_own_reason(self) -> None:
        expected = {
            "missing-tunnel.yml": "missing 'tunnel:'",
            "missing-credentials-file.yml": "missing 'credentials-file:'",
            "duplicate-top-level-keys.yml": "duplicate top-level key 'tunnel'",
            "credentials-file-mismatch.yml": "does not point at <tunnel>.json",
            "empty-ingress.yml": "ingress is empty",
            "missing-catch-all.yml": "catch-all must be LAST",
            "catch-all-not-last.yml": "catch-all must be LAST",
            "duplicate-hostname.yml": "duplicate hostname",
            "bad-hostname-suffix.yml": "does not end with '.patates.club'",
            "bad-service-target.yml": "http://caddy:<port>",
            "unknown-caddy-port.yml": "not a site port",
            "unknown-ingress-key.yml": "unknown ingress key 'originRequest'",
            "list-item-outside-ingress.yml": "outside 'ingress:'",
            "secret-shaped-string.yml": "secret-shaped string",
        }
        for name, needle in expected.items():
            with self.subTest(fixture=name):
                code, out = run_validator(
                    "--config", str(FIXTURES / "invalid" / name),
                    "--caddyfile", str(REAL_CADDYFILE))
                self.assertEqual(code, 1, out)
                self.assertIn(needle, out, f"{name}: expected '{needle}'")

    def test_no_secret_values_are_ever_printed(self) -> None:
        # The secret-shaped fixture carries a deliberately blob-looking
        # literal in a comment; the validator must report the shape and line
        # number, never the value.
        fixture = FIXTURES / "invalid" / "secret-shaped-string.yml"
        blob = "A" * 43 + "=="
        self.assertIn(blob, fixture.read_text())  # guard: fixture has it
        code, out = run_validator("--config", str(fixture),
                                  "--caddyfile", str(REAL_CADDYFILE))
        self.assertEqual(code, 1)
        self.assertNotIn(blob, out)
        self.assertIn("base64-blob", out)

    def test_header_pair_must_be_exactly_one_of_each(self) -> None:
        header, ingress, errors = validate_config.parse_config(
            (FIXTURES / "invalid" / "duplicate-top-level-keys.yml").read_text())
        self.assertIn("duplicate top-level key 'tunnel'", " ".join(errors))

    def test_parser_rejects_unknown_top_level_key(self) -> None:
        _, _, errors = validate_config.parse_config(
            "tunnel: 00000000-0000-0000-0000-000000000000\n"
            "warp-routing: true\n")
        self.assertTrue(any("unknown top-level key 'warp-routing'" in e
                            for e in errors))

    def test_ingress_entries_without_hostname_may_only_be_last(self) -> None:
        header, ingress, errors = validate_config.parse_config(
            "tunnel: 00000000-0000-0000-0000-000000000000\n"
            "credentials-file: "
            "/etc/cloudflared/00000000-0000-0000-0000-000000000000.json\n"
            "ingress:\n"
            "  - service: http_status:404\n"
            "  - hostname: photos.patates.club\n"
            "    service: http://caddy:8080\n")
        validate_config.validate_config(header, ingress, {8080}, errors)
        self.assertTrue(any("catch-all must be LAST" in e for e in errors))


if __name__ == "__main__":
    unittest.main(verbosity=2)
