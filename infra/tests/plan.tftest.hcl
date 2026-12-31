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
