# Ledger

PostgreSQL 17 with a stack-local database, a loopback-only listener and an in-container readiness check. Start from an empty database directory on a regular Docker host with Compose. Reserve port 5432 or set PG_PORT. Use `docker-kit setup` and verify with `docker-kit setup --check` in a fresh checkout, or prepare the local files manually with OpenSSL as root.

The database stays on the project network so unrelated services on `docker-internal` cannot connect over that bridge. It needs no host gateway entry. In a larger stack, connect the application to the database's private network and omit the host port unless a local client needs it.

```bash
umask 077
test ! -e .env && printf 'POSTGRES_PASSWORD=%s\n' "$(openssl rand -hex 24)" > .env
mkdir -m 700 database
chown 70 database
```

Deploy with native Compose after either preparation method.

```bash
docker compose config --quiet
docker compose up -d --wait
docker compose exec ledger psql -U postgres -d ledger -c 'select 1'
```

The image entry point prepares the bind directory for its postgres account. Check ownership and filesystem support if startup fails. Never make the directory world writable. Keep .env private and back it up with the database. Changing the variable after initialization does not rotate an existing database password.

`pg_isready` checks whether the server accepts connections. The SQL command separately verifies the database. `docker compose down` preserves the bind directory. Stop writes for an ordinary cold backup. Plan data migration and review image mount paths before changing the major version.
