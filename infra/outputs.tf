# Values the GitHub Actions workflows need, see README.md.

output "registry_name" {
  value = azurerm_container_registry.this.name
}

output "backend_app_name" {
  value = azurerm_container_app.backend.name
}

output "worker_app_name" {
  value = azurerm_container_app.worker.name
}

output "backend_url" {
  value = var.api_domain == "" ? "https://${azurerm_container_app.backend.ingress[0].fqdn}" : "https://${var.api_domain}"
}

output "static_web_app_name" {
  value = azurerm_static_web_app.web.name
}

output "static_web_app_url" {
  value = local.web_url
}

# Shown before the domains are set too: Azure checks the records when it adds a domain.
output "dns_records" {
  description = "Records to create at your DNS provider, in this order, before setting app_domain and api_domain (README.md section 4)."
  value = [
    {
      type = "TXT"
      name = "asuid.${coalesce(var.api_domain, "api.example.com")}"
      # Marked sensitive by the provider, but its purpose is to be published in DNS.
      value = nonsensitive(azurerm_container_app.backend.custom_domain_verification_id)
    },
    {
      type  = "CNAME"
      name  = coalesce(var.api_domain, "api.example.com")
      value = azurerm_container_app.backend.ingress[0].fqdn
    },
    {
      type  = "CNAME"
      name  = coalesce(var.app_domain, "app.example.com")
      value = azurerm_static_web_app.web.default_host_name
    },
  ]
}
