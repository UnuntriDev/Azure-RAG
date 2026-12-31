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

  # It goes into DATABASE_URL unescaped, and Alembic rejects a raw `%` there.
  validation {
    condition     = can(regex("^[A-Za-z0-9]{16,}$", var.postgres_admin_password))
    error_message = "Use at least 16 letters and digits, with no other characters."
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

variable "cookie_samesite" {
  description = "Use \"none\" while the frontend and the API are on different sites (the default Azure hostnames). Use \"lax\" once both are under one custom domain."
  type        = string
  default     = "none"

  validation {
    condition     = contains(["none", "lax", "strict"], var.cookie_samesite)
    error_message = "Use none, lax or strict."
  }
}

variable "cors_origins" {
  description = "Comma-separated origins allowed to call the API. Empty means the Static Web App's default URL. Set it when the frontend gets a custom domain."
  type        = string
  default     = ""
}
