# APP: places / env: dev (+ shared tooling/)
path "secret/data/places/dev/*" {
  capabilities = ["read"]
}
path "secret/metadata/places/dev" {
  capabilities = ["list", "read"]
}
path "secret/metadata/places/dev/*" {
  capabilities = ["list", "read"]
}
path "secret/data/tooling/*" {
  capabilities = ["read"]
}
path "secret/metadata/tooling/*" {
  capabilities = ["list", "read"]
}
