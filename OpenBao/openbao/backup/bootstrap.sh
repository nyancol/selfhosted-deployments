#!/usr/bin/env bash
# Platform provisioning: OpenBao backup (snapshot-runner AppRole).
# Owner-run only — never executed as part of the implementation PR. Idempotent
# via lib.sh (same shape as the platform/app bootstrap scripts).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/../lib.sh"

echo "==> platform: backup"
apply_policies      "$SCRIPT_DIR/policies" backup-policies
apply_approle_roles "$SCRIPT_DIR/roles"   backup-roles
