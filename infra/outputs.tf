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
  value = "https://${azurerm_container_app.backend.ingress[0].fqdn}"
}

output "static_web_app_name" {
  value = azurerm_static_web_app.web.name
}

output "static_web_app_url" {
  value = "https://${azurerm_static_web_app.web.default_host_name}"
}
