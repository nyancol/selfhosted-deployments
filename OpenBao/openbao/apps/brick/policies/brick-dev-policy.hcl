# APP: brick / env: dev (+ shared tooling/)
path "secret/data/brick/dev/*" {
  capabilities = ["read"]
}
path "secret/metadata/brick/dev" {
  capabilities = ["list", "read"]
}
path "secret/metadata/brick/dev/*" {
  capabilities = ["list", "read"]
}
path "secret/data/tooling/*" {
  capabilities = ["read"]
}
path "secret/metadata/tooling/*" {
  capabilities = ["list", "read"]
}
