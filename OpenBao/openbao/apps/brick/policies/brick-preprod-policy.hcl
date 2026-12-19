# APP: brick / env: preprod (GitHub Actions JWT federation)
path "secret/data/brick/preprod/*" {
  capabilities = ["read"]
}
path "secret/metadata/brick/preprod" {
  capabilities = ["list", "read"]
}
path "secret/metadata/brick/preprod/*" {
  capabilities = ["list", "read"]
}
