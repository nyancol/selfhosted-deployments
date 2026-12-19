#!/usr/bin/env bash
# Per-app provisioning: cross-cutting automation identities (Orca bots, …).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/../../lib.sh"

echo "==> app: tooling"
apply_policies       "$SCRIPT_DIR/policies"  tooling-policies
apply_approle_roles  "$SCRIPT_DIR/roles"     tooling-roles
