# Shared helpers for openbao/bootstrap.sh and openbao/apps/*/bootstrap.sh.
# Source this file; do not execute it. Requires BAO_TOKEN in the environment.
: "${BAO_TOKEN:?export BAO_TOKEN with the root token first}"

bao() {
  docker exec -i -e BAO_TOKEN="$BAO_TOKEN" -e BAO_ADDR=http://127.0.0.1:8200 openbao bao "$@"
}

cpdir() { # cpdir <host-dir> <container-dir>: mirror contents, no nesting surprises
  docker exec openbao mkdir -p "$2" >/dev/null
  docker cp "$1/." "openbao:$2/" >/dev/null
}

apply_policies() { # apply_policies <policies-dir> [tmp-name]
  local dir="$1" tmp="${2:-policies}" f name
  [ -d "$dir" ] || return 0
  cpdir "$dir" "/tmp/$tmp"
  for f in "$dir"/*.hcl; do
    [ -e "$f" ] || continue
    name="$(basename "$f" .hcl)"
    bao policy write "$name" "/tmp/$tmp/$(basename "$f")" >/dev/null
    echo "  - policy $name"
  done
}

apply_approle_roles() { # apply_approle_roles <roles-dir> [tmp-name]
  local dir="$1" tmp="${2:-roles}" f name
  [ -d "$dir" ] || return 0
  cpdir "$dir" "/tmp/$tmp"
  for f in "$dir"/*.json; do
    [ -e "$f" ] || continue
    name="$(basename "$f" .json)"
    docker cp "$f" "openbao:/tmp/$tmp/$name.json" >/dev/null
    bao write "auth/approle/role/$name" @"/tmp/$tmp/$name.json" >/dev/null
    echo "  - approle $name"
  done
}

apply_jwt_roles() { # apply_jwt_roles <jwt-roles-dir> <auth-mount-path> [tmp-name]
  local dir="$1" mount="$2" tmp="${3:-jwt-roles}" f name
  [ -d "$dir" ] || return 0
  cpdir "$dir" "/tmp/$tmp"
  for f in "$dir"/*.json; do
    [ -e "$f" ] || continue
    name="$(basename "$f" .json)"
    docker cp "$f" "openbao:/tmp/$tmp/$name.json" >/dev/null
    bao write "auth/$mount/role/$name" @"/tmp/$tmp/$name.json" >/dev/null
    echo "  - $mount/$name"
  done
}
