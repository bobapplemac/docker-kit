# Miniflux behind Caddy

This [feed reader](https://miniflux.app/docs/docker.html) keeps subscriptions and articles in PostgreSQL. Miniflux waits for the database, runs migrations and answers a local health probe. Caddy then proxies HTTP to the reader and checks the same endpoint through the proxy. All three services use native Compose.

## Before starting

Use a regular rootful Docker host with Compose, curl, OpenSSL for manual preparation and an existing trusted `docker-internal` bridge. Reserve loopback port 18080. On an isolated test host without that network you can create it with `docker network create docker-internal`. Check for name collisions on shared hosts.

Only Caddy joins the shared network. Its peers **can** reach plain HTTP at `http://miniflux.docker.internal` despite the loopback host binding. Caddy also demonstrates host-gateway resolution. The reader uses a project bridge for proxy access and outbound feed retrieval. PostgreSQL shares only an internal network with the reader. For sensitive deployments restrict peers and configure TLS before sending credentials.

## Start an empty deployment

Copy this directory to `/opt/miniflux`. Run as root there, with no conflicting shell variables. Set a short DNS-safe host identifier. The example uses hex passwords so they can appear safely in a database URL. Keep .env and backups private. Rendered Compose output and container inspection can reveal passwords.

For guided preparation, run the following in a fresh clone. Accept the hostname or supply a DNS-safe name. Keep the inherited HTTP port or choose another. Accept two independent generated passwords. Inspect `database/data` with UID 70 and mode 0700 for this PostgreSQL Alpine image. Its existing group is intentionally left alone. Review the plan before applying it. No service starts during preparation.

```bash
docker-kit setup
docker-kit setup --check
```

For manual preparation instead, use the following once. An administrator can run this recipe without Docker Kit.

```bash
(
  set -eC
  umask 077
  owner=$(openssl rand -hex 24)
  app=$(openssl rand -hex 24)
  printf 'DOCKER_HOSTNAME=reader\nPOSTGRES_PASSWORD=%s\nMINIFLUX_PASSWORD=%s\n' "$owner" "$app" > .env
  mkdir database/data caddy/data caddy/config
  chmod 0644 database/init.sql
  chown 70 database/data
  chmod 0700 database/data
)
```

Check that setup succeeded before continuing. Use [.env.example](.env.example) to review optional port selection. Caddy writes its own config and data directories as root. PostgreSQL assigns its data directory to the image's postgres account. The read-only SQL file must be readable by that account. On first initialization it creates a separate application login and database. Changing .env later does not rotate existing database passwords.

```bash
docker compose config --quiet
docker compose up -d --wait
docker compose ps
curl -fsS http://127.0.0.1:18080/healthcheck
docker compose exec miniflux-db psql -U postgres -d miniflux -c 'SELECT count(*) FROM users'
```

Expect three healthy services and a working application schema. On first use run `docker compose exec miniflux /usr/bin/miniflux -create-admin` and choose a unique password. Open http://127.0.0.1:18080/ on the host.

## Recovery and cleanup

If initialization fails, check the database logs and file permissions. An already populated data directory skips initialization scripts. Preserve existing data and investigate before retrying. Take a cold backup before changing versions because migrations may change the schema. Keep PostgreSQL major upgrades separate.

For a recovery drill, [initialize a dedicated destination](../../../docs/backup-restore.md#first-backup), then use `sudo docker-backup miniflux --dry-run` and `sudo docker-backup miniflux --cold --protect`. Inspect `sudo docker-restore list miniflux`. On a separate prepared host restore the manifest with `--offline` and the image library available. Check the database identity, application records and HTTP response using the same verification steps after manual startup. A working health check alone cannot prove that the application data survived.

`docker compose down` preserves the bind directories, .env and shared bridge. Run `docker compose up -d --wait` to resume. Retire data and any test-only bridge separately after verifying backups and other network users.
