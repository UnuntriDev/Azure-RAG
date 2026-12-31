# Deployment

Terraform for hosting the app on Azure. It creates the **hosting layer**: identity, container
registry, Postgres, Redis, Key Vault, Application Insights, the backend and worker Container Apps,
and a Static Web App.
Azure OpenAI, AI Search and Blob must already exist (see `docs/azure-setup.md`) and are passed in as
variables.

> This configuration passes `terraform validate` and `terraform test`, but has never been applied
> to a real subscription. Running the commands below costs money.
>
> **Not covered yet:** a custom domain, and private networking for Redis and Key Vault (both
> are reached over TLS with a key or the managed identity).

## What gets created

| Resource | File | Notes |
|---|---|---|
| User-assigned managed identity | `main.tf` | one identity for both apps: pulls images, reads secrets |
| Log Analytics workspace | `main.tf` | Container Apps logs |
| Application Insights | `main.tf` | requests, logs and errors from both apps |
| Container Registry (Basic) | `main.tf` | admin user off; `AcrPull` granted to the identity |
| Virtual network, 2 subnets, private DNS zone | `main.tf` | one subnet for the apps, one delegated to Postgres |
| Postgres Flexible Server 16 | `main.tf` | `B_Standard_B1ms` Burstable, private address only |
| Azure Managed Redis (`Balanced_B0`) | `main.tf` | search cache and the ingestion queue |
| Key Vault (RBAC) | `main.tf` | holds the 6 runtime secrets; `Secrets User` granted to the identity |
| Container Apps environment | `apps.tf` | wired to Log Analytics, runs in the apps' subnet |
| Backend Container App | `apps.tf` | 1-3 replicas, startup, liveness and readiness probes |
| Worker Container App | `apps.tf` | same image, runs `python -m app.worker`, 1 replica |
| Static Web App (Free) | `main.tf` | hosts the Next.js static export |

**Secret flow:** the apps read their secrets from Key Vault through the managed identity, so no
secret is stored in the Container App definition or the image. Terraform itself keeps every value
it manages, secrets included, in its **state file**: keep the state storage private.

**Sign-in is required.** `google_client_id` has no default and cannot be empty, because the API is
public without it.

## Prerequisites

- Terraform 1.17 or newer and the `az` CLI, logged in (`az login`).
- A resource group, and `Owner` (or `User Access Administrator` + `Contributor`) on it: Terraform
  creates role assignments.
- The values from `docs/azure-setup.md`: OpenAI endpoint, Search endpoint, the three secret keys,
  and a Google OAuth client ID.

## 1. Create the state storage (once)

Terraform's state lives in a blob container, not in git.

```bash
RG=<your-resource-group>
STATE_SA=ragtfstate$RANDOM

az storage account create -n $STATE_SA -g $RG --sku Standard_LRS --allow-blob-public-access false
az storage container create -n tfstate --account-name $STATE_SA --auth-mode login
az role assignment create --role "Storage Blob Data Contributor" \
  --assignee "$(az ad signed-in-user show --query id -o tsv)" \
  --scope "$(az storage account show -n $STATE_SA -g $RG --query id -o tsv)"

export ARM_SUBSCRIPTION_ID=$(az account show --query id -o tsv)
terraform -chdir=infra init \
  -backend-config="storage_account_name=$STATE_SA" \
  -backend-config="container_name=tfstate"
```

## 2. Deploy

Copy `terraform.tfvars.example` to `terraform.tfvars` and fill it in. Secrets come from your shell:

```bash
export TF_VAR_postgres_admin_password='<16+ characters, no spaces>'
export TF_VAR_azure_openai_api_key='...'
export TF_VAR_azure_search_api_key='...'
export TF_VAR_azure_storage_connection_string='...'
```

The Container Apps need an image that exists, so create the registry first and push one:

```bash
terraform -chdir=infra apply -target=azurerm_container_registry.this

ACR=$(az acr list -g $RG --query "[0].name" -o tsv)
az acr build --registry $ACR --image azure-rag-backend:latest ./backend
```

Set `backend_image = "<ACR>.azurecr.io/azure-rag-backend:latest"` in `terraform.tfvars`, then
create everything else:

```bash
terraform -chdir=infra apply
terraform -chdir=infra output
```

If the first `apply` fails with `403` while writing Key Vault secrets, run it again: the role that
lets Terraform write them can take a minute to take effect.

After this, `backend_image` is only used when an app is first created. The deploy workflow rolls
out new images, and `terraform apply` leaves the running image alone.

## 3. Wire up CI/CD (GitHub Actions)

Two workflows deploy after the `CI` workflow passes on `main`, and they deploy the commit CI
tested: `.github/workflows/backend.yml` (build the image in the registry, then roll the backend and
the worker) and `frontend.yml` (build the static export, upload it to the Static Web App). A push
that changes only documentation runs neither. To deploy again without a new commit, run the `CI`
workflow by hand on `main`.

**Backend: OIDC auth (no stored secret).** Create an app registration with a federated credential
for this repo, with the subject `repo:<owner>/<repo>:ref:refs/heads/main`. Do not reuse the apps' own identity, which should not be able to change the resource
group. Grant it `Contributor` + `AcrPush` on the resource group, then set:

- Secrets: `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`
- Variables: `AZURE_RESOURCE_GROUP`, `ACR_NAME` (= `registry_name`), `BACKEND_APP_NAME`
  (= `backend_app_name`), `WORKER_APP_NAME` (= `worker_app_name`)

**Frontend: Static Web App deploy token.**

```bash
az staticwebapp secrets list \
  --name <static_web_app_name> -g $RG \
  --query properties.apiKey -o tsv
```

- Secret: `AZURE_STATIC_WEB_APPS_API_TOKEN` (the token above)
- Variables: `BACKEND_URL` (= `backend_url`) and `GOOGLE_CLIENT_ID` (the same value as
  `google_client_id`), both baked into the bundle at build time

Add `static_web_app_url` to the *Authorized JavaScript origins* of the Google OAuth client.

## Notes

- **Sign-in across two domains:** the Static Web App and the backend get different default
  hostnames, so the session cookie is cross-site (`cookie_samesite = "none"`, the default here).
  Browsers that block third-party cookies (Safari) will not stay signed in. To fix that, put both
  under one custom domain (`app.example.com`, `api.example.com`), then set `cookie_samesite = "lax"`
  and `cors_origins` to the frontend's new URL.
- **CORS:** `cors_origins` defaults to the Static Web App's URL, so there is nothing to set after
  the first deploy.
- **Postgres network:** the server has no public address. Only the apps' subnet can reach it, so
  `psql` from your own machine will not connect: open a shell in the backend with
  `az containerapp exec`, or add a jump host to the network.
- **TLS to Postgres:** the apps set `DB_SSL_REQUIRE=true`, which makes them refuse a non-TLS
  connection. Migrations use asyncpg's default, which tries TLS first.
- **DB migrations:** the backend image runs `alembic upgrade head` on every start, under a
  database lock, so replicas starting together do not collide. The startup probe allows 150
  seconds for that.
- **Worker:** each running job holds a lease in Redis, so the overlap of two workers during a
  deploy does not redo it. The first deploy of this version can still redo one job, because the
  old worker holds no lease.
- **Connections:** each process keeps at most 4 database connections, so 3 replicas and the
  worker fit the B1ms limit even while a deploy doubles them.
- **Search language:** a new index uses the Polish analyzer. An index created by an older version
  keeps its own: to switch, set a new `azure_search_index_name` and upload the documents again.
- **Logs in Application Insights:** the message is one JSON string, so query it with
  `parse_json(message)`.
- **Check without deploying:** `terraform -chdir=infra init -backend=false`, then
  `terraform -chdir=infra validate` and `terraform -chdir=infra test`. The tests plan against a
  mocked provider, need no Azure account and cost nothing. CI runs the same commands.
