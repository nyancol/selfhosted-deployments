#!/usr/bin/env bash
# Per-app provisioning: santa (dev/prod AppRoles, preprod GitHub federation).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/../../lib.sh"

echo "==> app: santa"
apply_policies       "$SCRIPT_DIR/policies"  santa-policies
apply_approle_roles  "$SCRIPT_DIR/roles"     santa-roles
apply_jwt_roles      "$SCRIPT_DIR/jwt-roles" github santa-jwt-roles
