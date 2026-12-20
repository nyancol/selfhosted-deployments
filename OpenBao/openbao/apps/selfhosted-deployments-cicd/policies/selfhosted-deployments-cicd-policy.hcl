# APP: selfhosted-deployments (CI/CD) — zerobyte provisioning deploy job.
# Grants the OIDC-federated GitHub Actions deploy run read access to exactly
# one secret: the Arcane API key used to sync the Backup gitops sync and
# redeploy the backup project. No other paths.
path "secret/data/arcane" {
  capabilities = ["read"]
}
