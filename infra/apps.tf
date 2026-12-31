# The backend API and the ingestion worker: one image, one identity, the same settings.

locals {
  web_default_url = "https://${azurerm_static_web_app.web.default_host_name}"
  web_url         = var.app_domain == "" ? local.web_default_url : "https://${var.app_domain}"

  env = {
    DB_SSL_REQUIRE                    = "true"
    AZURE_OPENAI_ENDPOINT             = var.azure_openai_endpoint
    AZURE_OPENAI_API_VERSION          = var.azure_openai_api_version
    AZURE_OPENAI_CHAT_DEPLOYMENT      = var.azure_openai_chat_deployment
    AZURE_OPENAI_EMBEDDING_DEPLOYMENT = var.azure_openai_embedding_deployment
    AZURE_SEARCH_ENDPOINT             = var.azure_search_endpoint
    AZURE_SEARCH_INDEX_NAME           = var.azure_search_index_name
    AZURE_STORAGE_CONTAINER           = var.azure_storage_container
    CORS_ORIGINS                      = join(",", distinct([local.web_default_url, local.web_url]))
    GOOGLE_CLIENT_ID                  = var.google_client_id
    ALLOWED_EMAILS                    = var.allowed_emails
    COOKIE_SECURE                     = "true"
    # The default Azure hostnames are two different sites, and "lax" cookies are not sent between sites.
    COOKIE_SAMESITE = var.app_domain == "" ? "none" : "lax"
    LOG_LEVEL       = "INFO"
  }

  # Environment variable => Key Vault secret name.
  secret_env = {
    DATABASE_URL                          = "database-url"
    REDIS_URL                             = "redis-url"
    AZURE_OPENAI_API_KEY                  = "azure-openai-api-key"
    AZURE_SEARCH_API_KEY                  = "azure-search-api-key"
    AZURE_STORAGE_CONNECTION_STRING       = "azure-storage-connection-string"
    APPLICATIONINSIGHTS_CONNECTION_STRING = "appinsights-connection-string"
    SESSION_SECRET                        = "session-secret"
  }
}

resource "azurerm_container_app_environment" "this" {
  name                       = "${var.name_prefix}-env"
  resource_group_name        = local.rg
  location                   = local.location
  logs_destination           = "log-analytics"
  log_analytics_workspace_id = azurerm_log_analytics_workspace.this.id
  # Still reachable from the internet through its own ingress; the subnet is for reaching Postgres.
  infrastructure_subnet_id = azurerm_subnet.apps.id
}

resource "azurerm_container_app" "backend" {
  name                         = "${var.name_prefix}-backend"
  resource_group_name          = local.rg
  container_app_environment_id = azurerm_container_app_environment.this.id
  revision_mode                = "Single"

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.app.id]
  }

  registry {
    server   = azurerm_container_registry.this.login_server
    identity = azurerm_user_assigned_identity.app.id
  }

  dynamic "secret" {
    for_each = azurerm_key_vault_secret.app
    content {
      name                = secret.key
      key_vault_secret_id = secret.value.versionless_id
      identity            = azurerm_user_assigned_identity.app.id
    }
  }

  ingress {
    external_enabled = true
    target_port      = 8000

    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }

  template {
    min_replicas = 1
    max_replicas = 3

    http_scale_rule {
      name                = "http-scale"
      concurrent_requests = "20"
    }

    container {
      name   = "backend"
      image  = var.backend_image
      cpu    = 0.5
      memory = "1Gi"

      dynamic "env" {
        for_each = local.env
        content {
          name  = env.key
          value = env.value
        }
      }

      dynamic "env" {
        for_each = local.secret_env
        content {
          name        = env.key
          secret_name = env.value
        }
      }

      # Migrations run before the server listens, so give the first start up to 150 s.
      startup_probe {
        transport               = "HTTP"
        port                    = 8000
        path                    = "/api/health"
        interval_seconds        = 5
        failure_count_threshold = 30
      }

      liveness_probe {
        transport = "HTTP"
        port      = 8000
        path      = "/api/health"
      }

      # Returns 503 while Postgres is unreachable, which takes the replica out of rotation.
      readiness_probe {
        transport = "HTTP"
        port      = 8000
        path      = "/api/ready"
      }
    }
  }

  lifecycle {
    # The deploy workflow rolls out new images; without this, `terraform apply` would undo it.
    ignore_changes = [template[0].container[0].image]
  }

  depends_on = [
    azurerm_role_assignment.acr_pull,
    azurerm_role_assignment.app_reads_secrets,
  ]
}

resource "azurerm_container_app_custom_domain" "backend" {
  count = var.api_domain == "" ? 0 : 1

  name             = var.api_domain
  container_app_id = azurerm_container_app.backend.id

  lifecycle {
    # azurerm cannot bind a managed certificate: that is one `az` command, see README.md section 4.
    ignore_changes = [certificate_binding_type, container_app_environment_certificate_id]
  }
}

resource "azurerm_container_app" "worker" {
  name                         = "${var.name_prefix}-worker"
  resource_group_name          = local.rg
  container_app_environment_id = azurerm_container_app_environment.this.id
  revision_mode                = "Single"

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.app.id]
  }

  registry {
    server   = azurerm_container_registry.this.login_server
    identity = azurerm_user_assigned_identity.app.id
  }

  dynamic "secret" {
    for_each = azurerm_key_vault_secret.app
    content {
      name                = secret.key
      key_vault_secret_id = secret.value.versionless_id
      identity            = azurerm_user_assigned_identity.app.id
    }
  }

  template {
    # Never zero: the worker also runs clean-up jobs. More are safe: each job is leased (app/worker.py).
    min_replicas = 1
    max_replicas = 3 # a worker uses one database connection at a time, see "Connections" in README.md
    # On scale-in or a deploy the worker finishes the file it is indexing; 10 minutes is the most Azure allows.
    termination_grace_period_seconds = 600

    # Azure takes the larger of the two counts, not their sum: a second replica starts once two
    # files wait. Running jobs count too, or an empty queue would remove busy workers.
    dynamic "custom_scale_rule" {
      for_each = {
        queued  = "ingestion:queue"
        running = "ingestion:processing"
      }
      content {
        name             = "${custom_scale_rule.key}-jobs"
        custom_rule_type = "redis"
        metadata = {
          address    = "${azurerm_managed_redis.this.hostname}:${azurerm_managed_redis.this.default_database[0].port}"
          enableTLS  = "true"
          listName   = custom_scale_rule.value
          listLength = "1"
        }
        authentication {
          secret_name       = "redis-key"
          trigger_parameter = "password"
        }
      }
    }

    container {
      name    = "worker"
      image   = var.backend_image
      command = ["python", "-m", "app.worker"]
      cpu     = 0.5
      memory  = "1Gi"

      dynamic "env" {
        for_each = local.env
        content {
          name  = env.key
          value = env.value
        }
      }

      dynamic "env" {
        for_each = local.secret_env
        content {
          name        = env.key
          secret_name = env.value
        }
      }
    }
  }

  lifecycle {
    ignore_changes = [template[0].container[0].image]
  }

  depends_on = [
    azurerm_role_assignment.acr_pull,
    azurerm_role_assignment.app_reads_secrets,
  ]
}
