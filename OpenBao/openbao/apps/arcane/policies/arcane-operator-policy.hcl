# APP: arcane — bot identity for Arcane Operator (unattended).
# Read-only on the arcane KV subtree; nothing else.
path "secret/data/arcane" {
  capabilities = ["read"]
}
path "secret/data/arcane/*" {
  capabilities = ["read"]
}
path "secret/metadata/arcane" {
  capabilities = ["list", "read"]
}
path "secret/metadata/arcane/*" {
  capabilities = ["list", "read"]
}
