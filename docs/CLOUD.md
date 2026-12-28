# Run ProofLead in AWS or Azure

This guide uses Terraform for the cloud services and one Helm chart for the application. Use it if one server is not sufficient. For one server, read `docs/DEPLOY.md`.

These files did not run in a real cloud. The checks examined only their format and their output. Do the first installation in a test account.

**`terraform apply` makes resources that cost money each hour.** Read the plan and calculate the cost first.

## 1. What the files make

| Part | AWS | Azure |
|---|---|---|
| Cluster | EKS | AKS |
| Database | RDS for PostgreSQL 16 | Database for PostgreSQL 16 |
| Search | OpenSearch Service | OpenSearch operator in the cluster |
| Cache | ElastiCache for Valkey | Managed Redis |
| Files | S3 | Blob Storage |
| Key service | KMS | Key Vault |
| Restore to a time | 14 days | 14 days |

The database, the search, the cache and the files have no public address.

## 2. Prepare the cloud

You need Terraform 1.9 or later, Helm, `kubectl`, `psql`, Docker and an account with administrator rights.

1. Make a private, encrypted bucket or container for the state of Terraform. The state contains secrets.
2. Open `deploy/terraform/aws` or `deploy/terraform/azure`.
3. Write the name of the state bucket in `backend.hcl`.
4. Write `admin_cidrs`, `alarm_email` and `region` in `terraform.tfvars`. Azure also needs `subscription_id`.
5. For production, set `small = false`. Then the loss of one machine does not stop the site.
6. Set the sizes from `docs/SCALE.md`.
7. Run `terraform init -backend-config=backend.hcl`, and then `terraform plan -out plan`.
8. Examine the plan and its cost.
9. Run `terraform apply plan`.

Git ignores `backend.hcl`, `terraform.tfvars` and the plan.

## 3. Prepare the cluster

1. Install an ingress controller. The chart expects `ingress-nginx` in the namespace `ingress-nginx`.
2. Install a certificate for your domain as the secret `prooflead-tls`. The tool `cert-manager` can do this.
3. Install a metrics server if the cluster has none. The automatic scaling needs it.
4. In Azure, install the OpenSearch operator and make a cluster. Turn on its TLS and its login.
5. Make sure that the ingress controller keeps the real address of a visitor.

If you use a different ingress controller, set `ingress.className` and `ingress.namespace`.

## 4. Prepare the database

Run the two scripts with the address from `terraform output -raw database_admin_url`. The database has no public address, so run them from a pod or through a private connection.

1. Run `services/core/db/roles.sh`. It makes the roles `pl_owner` and `pl_app`.
2. Run `apps/web/db/role.sh`. It makes the role `pl_web`.

## 5. Make the secrets

Make the Kubernetes secret `prooflead` in the namespace of the release. Use the secret store of the cloud, and do not write the values to a file.

| Key | Value |
|---|---|
| `PL_DATABASE_URL` | `postgresql+asyncpg://pl_app:PASSWORD@HOST:5432/prooflead?ssl=require` |
| `PL_MIGRATION_DATABASE_URL` | The same address with `pl_owner` |
| `DATABASE_URL` | `postgresql://pl_web:PASSWORD@HOST:5432/prooflead?sslmode=require` |
| `PL_OPENSEARCH_URL` | `terraform output -raw opensearch_url`, or the address in the cluster |
| `PL_REDIS_URL` | `terraform output -raw redis_url` |
| `PL_TOKEN_PUBLIC_KEY`, `PL_TOKEN_PRIVATE_KEY` | An Ed25519 key pair |
| `PL_DATA_KEYS` | `1:` and a sealed key |
| `PL_HASH_KEY` | A second sealed key |
| `NEXTAUTH_SECRET`, `PL_TOTP_KEY` | The script `scripts/production-secrets.sh` shows how to make them |
| `SMTP_USER`, `SMTP_PASSWORD` | The login of the mail service |

These keys are optional: `PL_STRIPE_SECRET_KEY`, `PL_STRIPE_WEBHOOK_SECRET`, `PL_RAZORPAY_KEY_ID`, `PL_RAZORPAY_KEY_SECRET`, `PL_RAZORPAY_WEBHOOK_SECRET`, `PL_MODEL_KEY` and `PL_REACHER_KEY`.

To make a sealed key, set `PL_KEY_SERVICE` and `PL_KEY_ID`. Then run this command two times with your own cloud login:

```sh
python -m prooflead.keyring new
```

The application can open a sealed key, but it cannot make one.

Keep a copy of the two sealed keys. If you lose them or the key in the key service, nobody can read the contact values.

## 6. Build the images

1. Build the core image with the libraries of your cloud:

   ```sh
   docker build --build-arg EXTRAS="--extra aws" -t REGISTRY/prooflead-core:VERSION services/core
   docker build -t REGISTRY/prooflead-web:VERSION apps/web
   ```

2. For Azure, write `--extra azure`.
3. Send the images to your private registry.

## 7. Install the application

1. Copy `values-aws.yaml` or `values-azure.yaml`, and replace each `EXAMPLE` with the output of `terraform output values`.
2. Set `domain`, `image.registry`, `image.tag`, `web.smtp` and `web.trustedProxies`.
3. Run this command:

   ```sh
   helm upgrade --install prooflead deploy/helm/prooflead -n prooflead --create-namespace -f VALUES --wait
   ```

4. Open `https://YOUR_DOMAIN/api/health`.
5. Make the first superadmin as section 3 of `docs/DEPLOY.md` shows. Use `kubectl exec` in place of `scripts/prod.sh exec`.

The release name must be `prooflead`, because the cloud identity names this service account.

The migrations run before the new pods start. If a migration fails, the old pods continue.

## 8. The two groups of workers

- `files` reads the files of the customers. It can connect only to the private addresses, so a bad file cannot send data to the internet.
- `rest` does all other work.

To import more files at one time, do not add workers. Imports write one after the other, so that two files cannot make the same person two times.

## 9. Test a restore

Do this test before the public opening and then every three months.

1. Restore the database to a new instance, to a time that you select.
2. Add the suppression entries and the market gates that are newer than the restore time. The old database has them. `scripts/suppression-export.sql` reads them, and `scripts/suppression-replay.sql` writes them.
3. Start the chart in a different namespace with the address of the new database.
4. Make sure that a person who opted out after the restore time does not appear in the search.
5. Write down the time that the restore needed.
6. Remove the test installation.
