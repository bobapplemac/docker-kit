# Compose examples

Use the [tested reference recipes](../standards/README.md#tested-examples) for Miniflux with Caddy and PostgreSQL, Beacon and Ledger. Each recipe includes setup and operating instructions. See the [authoring guide](../standards/compose.md) for host networking, explicit protocols and storage conventions.

For a separate LiteLLM deployment, keep ordinary application configuration under the stack, verify the PostgreSQL image's actual data directory and ownership, and expose only the intended application endpoint to the proxy. See the [preview fixtures](../tests/fixtures/show) for small interpolation examples. Those inputs are synthetic and incomplete.

For external storage, verify mount identity before startup. Review [backup scope](../docs/backup-restore.md) before relying on a symlink target or mounted dataset. Docker Kit does not execute setup fragments from Compose.
