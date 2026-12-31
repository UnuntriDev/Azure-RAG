# Plans against a mocked provider: no Azure account, no cost. Run with `terraform test`.

mock_provider "azurerm" {
  # The provider validates the shape of these ids at plan time, so random mock strings fail.
  mock_data "azurerm_client_config" {
    defaults = {
      tenant_id = "00000000-0000-0000-0000-000000000000"
      object_id = "00000000-0000-0000-0000-000000000000"
    }
  }

  mock_data "azurerm_resource_group" {
    defaults = {
      id       = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-test"
      location = "westeurope"
    }
  }
}

variables {
  resource_group_name             = "rg-test"
  backend_image                   = "example.azurecr.io/azure-rag-backend:test"
  postgres_admin_password         = "p@ss/word:%-16chars"
  azure_openai_endpoint           = "https://example.openai.azure.com/"
  azure_openai_api_key            = "k"
  azure_search_endpoint           = "https://example.search.windows.net"
  azure_search_api_key            = "k"
  azure_storage_connection_string = "k"
  google_client_id                = "id.apps.googleusercontent.com"
}

run "plans_with_valid_input" {
  command = plan

  # Makes the server name known at plan time, so the URL below can be checked.
  override_resource {
    target          = azurerm_postgresql_flexible_server.this
    override_during = plan
    values = {
      id   = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-test/providers/Microsoft.DBforPostgreSQL/flexibleServers/pg"
      fqdn = "pg.example.com"
    }
  }

  assert {
    condition     = azurerm_postgresql_flexible_server.this.public_network_access_enabled == false
    error_message = "Postgres must not have a public address."
  }

  # A password with URL-reserved characters must not change where the URL points.
  assert {
    condition     = strcontains(local.secrets["database-url"], ":p%40ss%2Fword%3A%25-16chars@")
    error_message = "The Postgres password must be percent-encoded in DATABASE_URL."
  }
}

run "default_hostnames" {
  command = plan

  override_resource {
    target          = azurerm_static_web_app.web
    override_during = plan
    values = {
      id                = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-test/providers/Microsoft.Web/staticSites/web"
      default_host_name = "web.azurestaticapps.net"
    }
  }

  # Two different sites: with any other value the browser would not send the session cookie.
  assert {
    condition     = local.env["COOKIE_SAMESITE"] == "none" && local.env["CORS_ORIGINS"] == "https://web.azurestaticapps.net"
    error_message = "Without custom domains the cookie must be cross-site and only the default origin allowed."
  }

  assert {
    condition     = length(azurerm_static_web_app_custom_domain.web) + length(azurerm_container_app_custom_domain.backend) == 0
    error_message = "No domain may be bound unless one is set."
  }
}

run "custom_domains" {
  command = plan

  variables {
    app_domain = "app.example.com"
    api_domain = "api.example.com"
  }

  override_resource {
    target          = azurerm_static_web_app.web
    override_during = plan
    values = {
      id                = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-test/providers/Microsoft.Web/staticSites/web"
      default_host_name = "web.azurestaticapps.net"
    }
  }

  assert {
    condition     = local.env["COOKIE_SAMESITE"] == "lax"
    error_message = "Under one domain the session cookie must be first-party."
  }

  assert {
    condition     = contains(split(",", local.env["CORS_ORIGINS"]), "https://app.example.com")
    error_message = "The frontend's custom domain must be allowed to call the API."
  }

  assert {
    condition     = azurerm_static_web_app_custom_domain.web[0].domain_name == "app.example.com" && azurerm_container_app_custom_domain.backend[0].name == "api.example.com"
    error_message = "Each domain must go to its own app."
  }

  assert {
    condition     = output.backend_url == "https://api.example.com"
    error_message = "The frontend must be built against the API's custom domain, or the cookie is third-party again."
  }
}

run "refuses_one_domain_without_the_other" {
  command = plan

  variables {
    app_domain = "app.example.com"
  }

  expect_failures = [var.api_domain]
}

run "refuses_domains_on_two_sites" {
  command = plan

  variables {
    app_domain = "app.example.com"
    api_domain = "api.example.org"
  }

  expect_failures = [var.api_domain]
}

run "secrets_and_worker_scaling" {
  command = plan

  override_resource {
    target          = azurerm_managed_redis.this
    override_during = plan
    values = {
      id       = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-test/providers/Microsoft.Cache/redisEnterprise/redis"
      hostname = "redis.example.com"
    }
  }

  assert {
    condition = alltrue([
      for app in [azurerm_container_app.backend, azurerm_container_app.worker] :
      one([for e in app.template[0].container[0].env : e.secret_name if e.name == "SESSION_SECRET"]) == "session-secret"
    ])
    error_message = "SESSION_SECRET must come from a secret, not a plain variable."
  }

  # A name missing from the vault would only fail during the real deploy.
  assert {
    condition = alltrue([
      for name in concat(values(local.secret_env), flatten([for r in azurerm_container_app.worker.template[0].custom_scale_rule : r.authentication[*].secret_name])) :
      contains(keys(local.secrets), name)
    ])
    error_message = "Every secret an app refers to must exist in Key Vault."
  }

  assert {
    condition     = azurerm_container_app.worker.template[0].min_replicas == 1 && azurerm_container_app.worker.template[0].max_replicas > 1
    error_message = "The worker must scale out, and never to zero: it also runs the clean-up jobs."
  }

  # Must match QUEUE_KEY and PROCESSING_KEY in backend/app/worker.py, or the worker never scales.
  assert {
    condition = (
      toset([for r in azurerm_container_app.worker.template[0].custom_scale_rule : r.metadata.listName]) == toset([
        for key in ["QUEUE_KEY", "PROCESSING_KEY"] :
        regex("(?m)^${key} = \"([^\"]+)\"", file("../backend/app/worker.py"))[0]
      ])
    )
    error_message = "The scale rules must watch the lists the worker uses."
  }
}

run "refuses_to_deploy_without_sign_in" {
  command = plan

  variables {
    google_client_id = ""
  }

  expect_failures = [var.google_client_id]
}

run "refuses_a_password_that_breaks_the_database_url" {
  command = plan

  variables {
    postgres_admin_password = "sixteen chars with spaces"
  }

  expect_failures = [var.postgres_admin_password]
}
