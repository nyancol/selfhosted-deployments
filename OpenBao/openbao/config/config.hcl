# OpenBao platform config — Shamir seal, manual unseal.
# All mounts / policies / roles are provisioned AFTER unseal via bootstrap.sh,
# so adding a new app never requires touching this file.
ui = true
disable_mlock = true

api_addr     = "http://openbao:8200"
cluster_addr = "https://openbao:8201"

listener "tcp" {
  address     = "0.0.0.0:8200"
  tls_disable = true
}

storage "raft" {
  path    = "/openbao/data"
  node_id = "openbao"
}
