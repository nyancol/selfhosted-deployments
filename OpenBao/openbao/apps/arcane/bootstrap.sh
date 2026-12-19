#!/usr/bin/env bash
# Per-app provisioning: arcane (Arcane Operator bot AppRole).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/../../lib.sh"

echo "==> app: arcane"
apply_policies       "$SCRIPT_DIR/policies"  arcane-policies
apply_approle_roles  "$SCRIPT_DIR/roles"     arcane-roles
