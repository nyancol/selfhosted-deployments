#!/usr/bin/env bash
# One-time setup for the selfhosted-deployments CI/CD (zerobyte provisioning
# deploy workflow). This kit is NOT applied automatically and was NOT applied
# when the CI/CD was built — the owner runs it deliberately:
#
#   BAO_TOKEN="$(python3 -c 'import json;print(json.load(open("openbao/init-keys.json"))["root_token"])')" \
#     bash openbao/apps/selfhosted-deployments-cicd/bootstrap.sh
#
# What it creates (idempotent):
#   - policy selfhosted-deployments-cicd-policy: read on secret/data/arcane only
#   - JWT role selfhosted-deployments-deploy on auth/github, bound to
#     repository nyancol/selfhosted-deployments, GitHub environment
#     `production`, and the deploy workflow file path (see jwt-roles/)
#
# Note: the platform openbao/bootstrap.sh loop applies every apps/*/ kit, so
# committing this kit makes it part of that standard runbook.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/../../lib.sh"

echo "==> app: selfhosted-deployments-cicd"
apply_policies  "$SCRIPT_DIR/policies"  selfhosted-deployments-cicd-policies
apply_jwt_roles "$SCRIPT_DIR/jwt-roles" github selfhosted-deployments-jwt-roles
