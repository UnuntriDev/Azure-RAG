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
  postgres_admin_password         = "Abcdefgh12345678"
  azure_openai_endpoint           = "https://example.openai.azure.com/"
  azure_openai_api_key            = "k"
  azure_search_endpoint           = "https://example.search.windows.net"
  azure_search_api_key            = "k"
  azure_storage_connection_string = "k"
  google_client_id                = "id.apps.googleusercontent.com"
}

run "plans_with_valid_input" {
  command = plan

  assert {
    condition     = azurerm_container_app.worker.template[0].max_replicas == 1
    error_message = "The worker must stay at one replica: a second one takes over running jobs."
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
    postgres_admin_password = "with%percent-and-symbols"
  }

  expect_failures = [var.postgres_admin_password]
}
