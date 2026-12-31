variable "resource_group_name" {
  description = "Existing resource group to deploy into."
  type        = string
}

variable "name_prefix" {
  description = "Short prefix for resource names."
  type        = string
  default     = "azurerag"

  validation {
    condition     = can(regex("^[a-z0-9]{3,10}$", var.name_prefix))
    error_message = "Use 3 to 10 lowercase letters or digits."
  }
}

variable "static_web_app_location" {
  description = "Region for the Static Web App, which is offered in a limited set (e.g. westeurope, eastus2)."
  type        = string
  default     = "westeurope"
}

variable "backend_image" {
  description = "Image for the first revision of the backend and the worker, e.g. <registry>.azurecr.io/azure-rag-backend:<sha>. Later changes are ignored: the deploy workflow owns the image."
  type        = string
}

# ── Postgres ──

variable "postgres_admin_login" {
  type    = string
  default = "ragadmin"
}

variable "postgres_admin_password" {
  type      = string
  sensitive = true

  # urlencode() turns a space into "+", which the database URL parser does not turn back.
  validation {
    condition     = can(regex("^\\S{16,}$", var.postgres_admin_password))
    error_message = "Use at least 16 characters and no spaces."
  }
}

variable "database_name" {
  type    = string
  default = "rag"
}

# ── Existing services (from docs/azure-setup.md) ──

variable "azure_openai_endpoint" {
  type = string
}

variable "azure_openai_api_key" {
  type      = string
  sensitive = true
}

variable "azure_openai_api_version" {
  type    = string
  default = "2024-10-21"
}

variable "azure_openai_chat_deployment" {
  type    = string
  default = "gpt-4o-mini"
}

variable "azure_openai_embedding_deployment" {
  type    = string
  default = "text-embedding-3-small"
}

variable "azure_search_endpoint" {
  type = string
}

variable "azure_search_api_key" {
  type      = string
  sensitive = true
}

variable "azure_search_index_name" {
  type    = string
  default = "rag-chunks"
}

variable "azure_storage_connection_string" {
  type      = string
  sensitive = true
}

variable "azure_storage_container" {
  type    = string
  default = "documents"
}

# ── Sign-in ──

variable "google_client_id" {
  description = "Google OAuth client ID. Required: without it the API would be public."
  type        = string

  validation {
    condition     = length(var.google_client_id) > 0
    error_message = "Set a Google OAuth client ID (docs/azure-setup.md, section 4)."
  }
}

variable "allowed_emails" {
  description = "Who may sign in: comma-separated addresses, or \"@example.com\" for a whole domain. Empty lets any Google account in."
  type        = string
  default     = ""
}

# ── Custom domains (optional, README.md section 4) ──

variable "app_domain" {
  description = "Subdomain for the frontend, e.g. app.example.com. Create the records from the dns_records output before setting it."
  type        = string
  default     = ""

  validation {
    condition     = var.app_domain == "" || can(regex("^([a-z0-9-]+\\.){2,}[a-z]{2,}$", var.app_domain))
    error_message = "Use a lowercase subdomain without https://, e.g. app.example.com. A CNAME record cannot sit on the bare domain."
  }
}

variable "api_domain" {
  description = "Subdomain for the API, under the same domain as app_domain, e.g. api.example.com."
  type        = string
  default     = ""

  validation {
    condition     = var.api_domain == "" || can(regex("^([a-z0-9-]+\\.){2,}[a-z]{2,}$", var.api_domain))
    error_message = "Use a lowercase subdomain without https://, e.g. api.example.com. A CNAME record cannot sit on the bare domain."
  }

  # With SameSite=lax the browser drops the session cookie unless both are one site.
  validation {
    condition     = (var.app_domain == "") == (var.api_domain == "") && try(regex("[^.]+\\.[^.]+$", var.app_domain) == regex("[^.]+\\.[^.]+$", var.api_domain), true)
    error_message = "Set app_domain and api_domain together, under the same domain."
  }
}
