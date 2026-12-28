# ProofLead in Azure: network, cluster, database, cache, storage and keys. Azure has no OpenSearch
# service, so the OpenSearch operator runs it in the cluster.
# Read docs/CLOUD.md first. "terraform apply" makes resources that cost money each hour.

terraform {
  required_version = ">= 1.9"
  required_providers {
    azurerm = { source = "hashicorp/azurerm", version = "~> 4.0" }
    random  = { source = "hashicorp/random", version = "~> 3.6" }
  }
  # The state has some secrets. The storage account encrypts it:
  # terraform init -backend-config=backend.hcl
  backend "azurerm" { use_azuread_auth = true }
}

provider "azurerm" {
  subscription_id     = var.subscription_id
  storage_use_azuread = true
  features {
    key_vault { purge_soft_delete_on_destroy = false }
  }
}

data "azurerm_client_config" "me" {}

resource "random_id" "unique" { byte_length = 4 }

locals {
  # The names of a storage account and a vault are public, so they must be unique.
  unique = "${var.name}${random_id.unique.hex}"
}

resource "azurerm_resource_group" "main" {
  name     = var.name
  location = var.region
}

resource "azurerm_virtual_network" "main" {
  name                = var.name
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  address_space       = ["10.40.0.0/16"]
}

resource "azurerm_subnet" "nodes" {
  name                 = "nodes"
  resource_group_name  = azurerm_resource_group.main.name
  virtual_network_name = azurerm_virtual_network.main.name
  address_prefixes     = ["10.40.0.0/20"]
}

resource "azurerm_subnet" "private" {
  name                 = "private"
  resource_group_name  = azurerm_resource_group.main.name
  virtual_network_name = azurerm_virtual_network.main.name
  address_prefixes     = ["10.40.16.0/24"]
}

resource "azurerm_subnet" "database" {
  name                 = "database"
  resource_group_name  = azurerm_resource_group.main.name
  virtual_network_name = azurerm_virtual_network.main.name
  address_prefixes     = ["10.40.17.0/24"]
  delegation {
    name = "postgres"
    service_delegation {
      name    = "Microsoft.DBforPostgreSQL/flexibleServers"
      actions = ["Microsoft.Network/virtualNetworks/subnets/join/action"]
    }
  }
}

resource "azurerm_kubernetes_cluster" "main" {
  name                      = var.name
  location                  = azurerm_resource_group.main.location
  resource_group_name       = azurerm_resource_group.main.name
  dns_prefix                = var.name
  kubernetes_version        = var.kubernetes_version
  oidc_issuer_enabled       = true
  workload_identity_enabled = true
  automatic_upgrade_channel = "patch"
  sku_tier                  = var.small ? "Free" : "Standard"

  default_node_pool {
    name                        = "app"
    vm_size                     = var.node_type
    vnet_subnet_id              = azurerm_subnet.nodes.id
    auto_scaling_enabled        = true
    min_count                   = var.small ? 2 : 3
    max_count                   = 10
    zones                       = var.small ? null : ["1", "2", "3"]
    temporary_name_for_rotation = "apptemp"
  }
  identity { type = "SystemAssigned" }
  api_server_access_profile { authorized_ip_ranges = var.admin_cidrs }
  network_profile {
    network_plugin      = "azure"
    network_plugin_mode = "overlay"
    # The network policies of the chart need this setting.
    network_policy     = "cilium"
    network_data_plane = "cilium"
    pod_cidr           = "10.41.0.0/16"
    service_cidr       = "10.42.0.0/16"
    dns_service_ip     = "10.42.0.10"
  }
}

resource "random_password" "database" {
  length  = 40
  special = false
}

resource "azurerm_private_dns_zone" "all" {
  for_each = {
    database = "${var.name}.private.postgres.database.azure.com"
    files    = "privatelink.blob.core.windows.net"
    keys     = "privatelink.vaultcore.azure.net"
    cache    = "privatelink.redis.azure.net"
  }
  name                = each.value
  resource_group_name = azurerm_resource_group.main.name
}

resource "azurerm_private_dns_zone_virtual_network_link" "all" {
  for_each              = azurerm_private_dns_zone.all
  name                  = each.key
  resource_group_name   = azurerm_resource_group.main.name
  private_dns_zone_name = each.value.name
  virtual_network_id    = azurerm_virtual_network.main.id
}

resource "azurerm_postgresql_flexible_server" "main" {
  name                          = local.unique
  location                      = azurerm_resource_group.main.location
  resource_group_name           = azurerm_resource_group.main.name
  version                       = "16"
  sku_name                      = var.database_type
  storage_mb                    = var.database_gb * 1024
  auto_grow_enabled             = true
  administrator_login           = "prooflead"
  administrator_password        = random_password.database.result
  delegated_subnet_id           = azurerm_subnet.database.id
  private_dns_zone_id           = azurerm_private_dns_zone.all["database"].id
  public_network_access_enabled = false
  # Point-in-time recovery for 14 days.
  backup_retention_days = 14
  dynamic "high_availability" {
    for_each = var.small ? [] : [1]
    content { mode = "ZoneRedundant" }
  }
  lifecycle {
    prevent_destroy = true
    ignore_changes  = [zone, storage_mb]
  }
  depends_on = [azurerm_private_dns_zone_virtual_network_link.all]
}

resource "azurerm_postgresql_flexible_server_database" "main" {
  name      = "prooflead"
  server_id = azurerm_postgresql_flexible_server.main.id
}

resource "azurerm_managed_redis" "main" {
  name                      = local.unique
  location                  = azurerm_resource_group.main.location
  resource_group_name       = azurerm_resource_group.main.name
  sku_name                  = "Balanced_B0"
  high_availability_enabled = !var.small
  default_database { access_keys_authentication_enabled = true }
}

resource "azurerm_storage_account" "files" {
  name                            = local.unique
  location                        = azurerm_resource_group.main.location
  resource_group_name             = azurerm_resource_group.main.name
  account_tier                    = "Standard"
  account_replication_type        = var.small ? "LRS" : "ZRS"
  min_tls_version                 = "TLS1_2"
  allow_nested_items_to_be_public = false
  shared_access_key_enabled       = false
  public_network_access_enabled   = false
  blob_properties {
    versioning_enabled = true
    delete_retention_policy { days = 14 }
  }
}

resource "azurerm_storage_container" "files" {
  name               = "prooflead"
  storage_account_id = azurerm_storage_account.files.id
}

resource "azurerm_key_vault" "main" {
  name                          = substr(local.unique, 0, 24)
  location                      = azurerm_resource_group.main.location
  resource_group_name           = azurerm_resource_group.main.name
  tenant_id                     = data.azurerm_client_config.me.tenant_id
  sku_name                      = "standard"
  rbac_authorization_enabled    = true
  purge_protection_enabled      = true
  soft_delete_retention_days    = 90
  public_network_access_enabled = true
  # The pods use the private address. Only the persons in admin_cidrs use the public one.
  network_acls {
    bypass         = "None"
    default_action = "Deny"
    ip_rules       = var.admin_cidrs
  }
}

resource "azurerm_role_assignment" "me" {
  scope                = azurerm_key_vault.main.id
  role_definition_name = "Key Vault Crypto Officer"
  principal_id         = data.azurerm_client_config.me.object_id
}

resource "azurerm_key_vault_key" "data" {
  name         = "prooflead"
  key_vault_id = azurerm_key_vault.main.id
  key_type     = "RSA"
  key_size     = 3072
  key_opts     = ["wrapKey", "unwrapKey"]
  lifecycle { prevent_destroy = true }
  depends_on = [azurerm_role_assignment.me]
}

# Private connections. So the workers that read files need no way to the internet.
resource "azurerm_private_endpoint" "all" {
  for_each = {
    files = { id = azurerm_storage_account.files.id, part = "blob" }
    keys  = { id = azurerm_key_vault.main.id, part = "vault" }
    cache = { id = azurerm_managed_redis.main.id, part = "redisEnterprise" }
  }
  name                = "${var.name}-${each.key}"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  subnet_id           = azurerm_subnet.private.id
  private_service_connection {
    name                           = each.key
    private_connection_resource_id = each.value.id
    subresource_names              = [each.value.part]
    is_manual_connection           = false
  }
  private_dns_zone_group {
    name                 = each.key
    private_dns_zone_ids = [azurerm_private_dns_zone.all[each.key].id]
  }
}

# The identity of the core service and the workers.
resource "azurerm_user_assigned_identity" "app" {
  name                = "${var.name}-app"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
}

resource "azurerm_federated_identity_credential" "app" {
  name                = "app"
  resource_group_name = azurerm_resource_group.main.name
  parent_id           = azurerm_user_assigned_identity.app.id
  audience            = ["api://AzureADTokenExchange"]
  issuer              = azurerm_kubernetes_cluster.main.oidc_issuer_url
  subject             = "system:serviceaccount:${var.namespace}:${var.name}"
}

resource "azurerm_role_assignment" "files" {
  scope                = azurerm_storage_account.files.id
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = azurerm_user_assigned_identity.app.principal_id
}

resource "azurerm_role_assignment" "keys" {
  scope                = azurerm_key_vault_key.data.resource_versionless_id
  role_definition_name = "Key Vault Crypto Service Encryption User"
  principal_id         = azurerm_user_assigned_identity.app.principal_id
}

# Alarms

resource "azurerm_monitor_action_group" "main" {
  name                = "${var.name}-alarms"
  resource_group_name = azurerm_resource_group.main.name
  short_name          = "prooflead"
  email_receiver {
    name          = "staff"
    email_address = var.alarm_email
  }
}

resource "azurerm_monitor_metric_alert" "database" {
  for_each            = { cpu_percent = 85, storage_percent = 85, memory_percent = 90 }
  name                = "${var.name}-database-${each.key}"
  resource_group_name = azurerm_resource_group.main.name
  scopes              = [azurerm_postgresql_flexible_server.main.id]
  window_size         = "PT15M"
  criteria {
    metric_namespace = "Microsoft.DBforPostgreSQL/flexibleServers"
    metric_name      = each.key
    aggregation      = "Average"
    operator         = "GreaterThan"
    threshold        = each.value
  }
  action { action_group_id = azurerm_monitor_action_group.main.id }
}
