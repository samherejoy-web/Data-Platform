output "values" {
  description = "The values for deploy/helm/prooflead/values-azure.yaml"
  value = {
    PL_AZURE_ACCOUNT = azurerm_storage_account.files.name
    PL_KEY_ID        = azurerm_key_vault_key.data.id
    client_id        = azurerm_user_assigned_identity.app.client_id
    cidr             = one(azurerm_virtual_network.main.address_space)
  }
}

# Use these to make the Kubernetes secret. Read one with: terraform output -raw NAME
output "database_admin_url" {
  value     = "postgresql://prooflead:${random_password.database.result}@${azurerm_postgresql_flexible_server.main.fqdn}:5432/prooflead?sslmode=require"
  sensitive = true
}

output "redis_url" {
  value     = "rediss://:${azurerm_managed_redis.main.default_database[0].primary_access_key}@${azurerm_managed_redis.main.hostname}:${azurerm_managed_redis.main.default_database[0].port}/0"
  sensitive = true
}
