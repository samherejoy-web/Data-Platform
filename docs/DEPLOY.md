# Deploy ProofLead on one server

This guide installs ProofLead on one Linux server. The server can be an AWS EC2 instance or an Azure virtual machine.

One server is sufficient for a test and for a small launch. For a Kubernetes cluster in AWS or Azure, read `docs/CLOUD.md`. For the size of each part, read `docs/SCALE.md`. Before a public launch, go through `docs/LAUNCH.md`.

## 1. Prepare the server

You need these items:

- A server with 2 or more CPU cores, 8 GB of memory and 40 GB of disk. These values are an estimate, and no load test supports them.
- An encrypted disk. Turn on the disk encryption of AWS or Azure.
- Docker Engine with Compose 2.24.4 or later, Git, Make and OpenSSL.
- A domain with a DNS record that points to the server.
- A mail server that accepts SMTP with TLS.

Open only these ports in the firewall: 80 and 443 for all addresses, and 22 for your own address.

## 2. Install

1. Get the repository on the server, and open its folder.
2. Run `make prod-secrets`. This makes `.env.production` with new secrets.
3. Set `SITE_DOMAIN`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` and `SMTP_FROM` in `.env.production`.
4. If a value contains `$` or `#`, put the value between single quotation marks.
5. Copy `.env.production` to a password manager. If you lose `PL_TOTP_KEY`, all staff need a reset of the second factor.
   If you lose `PL_DATA_KEYS`, nobody can read the emails and phone numbers. If you lose `PL_HASH_KEY`, an import cannot find duplicates.
   To change the data key, read section 8.
6. Run `make prod-up`. This builds the images, runs the migrations and starts the app.
7. Open `https://YOUR_DOMAIN/api/health`. The answer shows the version of the app.

The proxy gets a TLS certificate at the first start. This fails if the DNS record is not correct or if the firewall stops port 80.

The optional values are for payments, email checks and the search in plain language. Set them in `.env.production`, and run `make prod-up` again. `.env.example` has the webhook addresses of Stripe and Razorpay.

The public API is at `https://YOUR_DOMAIN/api/v1`, and the MCP server is at `https://YOUR_DOMAIN/mcp`. The public API takes only the keys that a customer makes in the settings of a team. The MCP server takes these keys, and it also takes a sign-in with OAuth.

The page **API Keys** of a team shows the MCP address and examples for an assistant. The address comes from `APP_URL`. To test the server, make a key with the right to search, and run this command:

```sh
claude mcp add --transport http contacts https://YOUR_DOMAIN/mcp --header "Authorization: Bearer YOUR_API_KEY"
claude mcp list
```

The answer must show `Connected`.

To test the sign-in with OAuth, run this command. Then start `claude`, write `/mcp`, and select `contacts` to sign in:

```sh
claude mcp add --transport http contacts-oauth https://YOUR_DOMAIN/mcp
```

The browser opens the page **Connect an assistant**. Only an owner or an admin of a team can allow the connection. The page **API Keys** shows the connection, and you can remove it there.

These conditions apply to the sign-in with OAuth:

- The app must have an `https` address. Without `https`, the sign-in is off, except on `localhost`.
- The proxy must send `/oauth/*` and the two `/.well-known/oauth-…` addresses to the core service. `deploy/Caddyfile` and the Helm chart do this. If you use a different proxy, copy the addresses from there.
- The limits for new assistants and for open sign-ins use the last address in `X-Forwarded-For`. If a load balancer is before the proxy, all visitors can have one address there, and then they share the limits.
- The alert for a new address of an API key uses the same value. With one address for all visitors, it gives no alert.
- An assistant must use an `https` return address, or `http` with `localhost`. An assistant with its own address type, such as `cursor://`, must use a key.
- If the core service does not answer, you cannot remove an owner or an admin, or delete a team. The app shows an error, and the person can try again. So no assistant keeps its access without a sign of it.

## 3. Make the first superadmin

1. Sign up on the site with a password, and confirm the email.
2. Run this command on the server:

   ```sh
   sh scripts/prod.sh exec -e STAFF_NAME=YOUR_NAME web node scripts/staff-grant.mts YOUR_EMAIL superadmin
   ```

3. Sign in again, and open `/admin/security`.
4. Set up the second factor, and keep the recovery codes in a safe place.

## 4. Make backups

`make prod-backup` writes the database and the uploaded files to `backups/`. Uploads stop for some seconds during the copy.

1. Add a daily job. This example runs at 02:00:

   ```
   0 2 * * * cd /opt/prooflead && make prod-backup >> /var/log/prooflead-backup.log 2>&1
   ```

2. Add an hourly job for the suppression lists. They have the persons who opted out, and the market gates:

   ```
   15 * * * * cd /opt/prooflead && sh scripts/suppression-export.sh >> /var/log/prooflead-backup.log 2>&1
   ```

3. Copy each backup and `backups/suppression.jsonl` to encrypted storage that is not on this server.
4. Delete old backups, because the script does not delete them.

A folder name that ends with `.part` is an incomplete backup.

To replace all data with a backup, run this command. The app is down during this time.

```sh
sh scripts/restore.sh backups/FOLDER replace-all-data
```

The restore needs the `.env.production` file from the time of the backup.

The restore also adds the suppression entries and the market gates that are newer than the backup. It reads them from the database that it replaces. If that database is lost, give the newest file:

```sh
sh scripts/restore.sh backups/FOLDER replace-all-data backups/suppression.jsonl
```

If the lists cannot come back, the app stays down. Only if no newer list exists, write `no-newer-list` in place of the file. Then all markets close, and customers get no persons. Open the correct markets again in the admin area, on the page Markets.

## 5. Install a new version

1. Run `make prod-backup`.
2. Get the new version with Git.
3. Run `make prod-up`. The app can be down for a short time.

To go back, get the old version with Git, and restore the backup. Do not start old code on a newer database.

## 6. Examine the system

- State of all services: `sh scripts/prod.sh ps`
- Logs: `sh scripts/prod.sh logs --tail 100 web core worker`
- Monitor `https://YOUR_DOMAIN/api/health` from a different computer. It answers 200 only when the web app can use its database.

`make check-production` tests the images, the backup and the restore on a computer that is not the production server. It uses ports 80 and 443.

Keep the disk less than 85 percent full, and set an alarm for it. Above 90 percent, OpenSearch refuses a new index, so a restore or a rebuild of the search fails.

## 7. Import files

1. Sign in as `superadmin` or `operations`, and open `/admin/imports`.
2. Upload a CSV, Excel or Parquet file. For Access and SQL Server, use the connector first. Its guide is `tools/connector/README.md`.
3. Select a field for each column, and do a dry run.
4. Start the import. To delete its values later, use "Undo the import".

The `worker` service reads the files. It needs free disk space for one copy of the file.
The uploaded files stay in the storage, because a later step can read them again. They hold personal data.

## 8. Change the data key

The data key protects the emails and the phone numbers in the database. The service continues during the change.

1. Run `make prod-backup`.
2. Make a new key:

   ```sh
   sh scripts/prod.sh exec core /app/.venv/bin/python -m prooflead.keyring new
   ```

3. Add the key to `PL_DATA_KEYS` in `.env.production` with the next number. Keep the old key: `1:OLD,2:NEW`.
4. Copy the new `.env.production` to the password manager.
5. Run `make prod-up`. New values use the new key at once, and the worker changes the old values.
6. Look at the number of values for each key:

   ```sh
   sh scripts/prod.sh exec core /app/.venv/bin/python -m prooflead.keyring status
   ```

7. When only the new key has values, you can delete the old key from `PL_DATA_KEYS`.

The backups from before the change need the old key. Keep it in the password manager until you delete these backups.

Do not change `PL_HASH_KEY`. After a change, an import cannot find duplicates, and the suppression lists cannot find persons.

## Known limits

- One server is one point of failure. If it stops, the app stops.
- `/api/health` does not examine the core service. Use `sh scripts/prod.sh ps` for that.
- The file storage runs on the same server.
- Single sign-on and directory sync are off. No test used a real identity provider. Do a test with yours before you turn them on.
