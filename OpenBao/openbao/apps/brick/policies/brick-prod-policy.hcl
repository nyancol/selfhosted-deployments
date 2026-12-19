# APP: brick / env: prod
path "secret/data/brick/prod/*" {
  capabilities = ["read"]
}
path "secret/metadata/brick/prod" {
  capabilities = ["list", "read"]
}
path "secret/metadata/brick/prod/*" {
  capabilities = ["list", "read"]
}
