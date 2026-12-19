# APP: tooling / orca-bot — unattended Orca PR review & dependency bots ONLY.
# Interactive dev (santa-dev-policy) and its Stitch access live elsewhere;
# this identity never touches santa/* or tooling/stitch.
path "secret/data/tooling/orca-bots" {
  capabilities = ["read"]
}
path "secret/metadata/tooling/orca-bots" {
  capabilities = ["list", "read"]
}
