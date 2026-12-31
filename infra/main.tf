# Hosting layer: identity, registry, Postgres, Redis, Key Vault, Application Insights, Container
# Apps, Static Web App.
# Azure OpenAI, AI Search and Blob must already exist and are passed in as variables.

data "azurerm_client_config" "current" {}

data "azurerm_resource_group" "this" {
  name = var.resource_group_name
}

locals {
  rg       = data.azurerm_resource_group.this.name
  location = data.azurerm_resource_group.this.location
  # Stable per resource group, for names that must be globally unique.
  suffix = substr(sha1(data.azurerm_resource_group.this.id), 0, 8)

  # Key Vault secret name => value. The apps read these through their managed identity.
  secrets = {
    "database-url"                    = "postgresql+asyncpg://${var.postgres_admin_login}:${urlencode(var.postgres_admin_password)}@${azurerm_postgresql_flexible_server.this.fqdn}:5432/${var.database_name}"
    "redis-url"                       = "rediss://:${azurerm_managed_redis.this.default_database[0].primary_access_key}@${azurerm_managed_redis.this.hostname}:${azurerm_managed_redis.this.default_database[0].port}"
    "azure-openai-api-key"            = var.azure_openai_api_key
    "azure-search-api-key"            = var.azure_search_api_key
    "azure-storage-connection-string" = var.azure_storage_connection_string
    "appinsights-connection-string"   = azurerm_application_insights.this.connection_string
  }
}

# One identity for both apps: pulls images and reads secrets.
resource "azurerm_user_assigned_identity" "app" {
  name                = "${var.name_prefix}-id"
  resource_group_name = local.rg
  location            = local.location
}

resource "azurerm_log_analytics_workspace" "this" {
  name                = "${var.name_prefix}-law-${local.suffix}"
  resource_group_name = local.rg
  location            = local.location
  retention_in_days   = 30
}

# Requests, logs and errors from the backend and the worker.
resource "azurerm_application_insights" "this" {
  name                = "${var.name_prefix}-ai-${local.suffix}"
  resource_group_name = local.rg
  location            = local.location
  application_type    = "web"
  workspace_id        = azurerm_log_analytics_workspace.this.id
}

# ── Container registry ──

resource "azurerm_container_registry" "this" {
  name                = "${var.name_prefix}acr${local.suffix}"
  resource_group_name = local.rg
  location            = local.location
  sku                 = "Basic"
}

resource "azurerm_role_assignment" "acr_pull" {
  scope                = azurerm_container_registry.this.id
  role_definition_name = "AcrPull"
  principal_id         = azurerm_user_assigned_identity.app.principal_id
  principal_type       = "ServicePrincipal"
}

# ── Postgres ──

resource "azurerm_postgresql_flexible_server" "this" {
  name                   = "${var.name_prefix}-pg-${local.suffix}"
  resource_group_name    = local.rg
  location               = local.location
  version                = "16"
  sku_name               = "B_Standard_B1ms"
  storage_mb             = 32768
  backup_retention_days  = 7
  administrator_login    = var.postgres_admin_login
  administrator_password = var.postgres_admin_password

  lifecycle {
    # Azure picks the zone when none is given.
    ignore_changes = [zone]
  }
}

resource "azurerm_postgresql_flexible_server_database" "this" {
  name      = var.database_name
  server_id = azurerm_postgresql_flexible_server.this.id
}

# shortcut: 0.0.0.0 lets any Azure resource in any subscription reach the server; switch to VNet
# integration with a private endpoint before storing real data.
resource "azurerm_postgresql_flexible_server_firewall_rule" "azure_services" {
  name             = "AllowAllAzureServices"
  server_id        = azurerm_postgresql_flexible_server.this.id
  start_ip_address = "0.0.0.0"
  end_ip_address   = "0.0.0.0"
}

# ── Redis: search cache and the ingestion queue ──

resource "azurerm_managed_redis" "this" {
  name                = "${var.name_prefix}-redis-${local.suffix}"
  resource_group_name = local.rg
  location            = local.location
  sku_name            = "Balanced_B0"

  default_database {
    # The app connects with a plain (non-cluster) client and a key in REDIS_URL.
    clustering_policy                  = "NoCluster"
    access_keys_authentication_enabled = true
  }
}

# ── Key Vault ──

resource "azurerm_key_vault" "this" {
  name                       = "${var.name_prefix}kv${local.suffix}"
  resource_group_name        = local.rg
  location                   = local.location
  tenant_id                  = data.azurerm_client_config.current.tenant_id
  sku_name                   = "standard"
  rbac_authorization_enabled = true
  soft_delete_retention_days = 7
}

resource "azurerm_role_assignment" "app_reads_secrets" {
  scope                = azurerm_key_vault.this.id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = azurerm_user_assigned_identity.app.principal_id
  principal_type       = "ServicePrincipal"
}

# Terraform writes secrets through the vault's data plane, so whoever runs it needs this role.
resource "azurerm_role_assignment" "deployer_writes_secrets" {
  scope                = azurerm_key_vault.this.id
  role_definition_name = "Key Vault Secrets Officer"
  principal_id         = data.azurerm_client_config.current.object_id
}

resource "azurerm_key_vault_secret" "app" {
  for_each = toset(keys(local.secrets))

  name         = each.key
  value        = local.secrets[each.key]
  key_vault_id = azurerm_key_vault.this.id

  depends_on = [azurerm_role_assignment.deployer_writes_secrets]
}

# ── Frontend ──

resource "azurerm_static_web_app" "web" {
  name                = "${var.name_prefix}-web-${local.suffix}"
  resource_group_name = local.rg
  location            = var.static_web_app_location
}
