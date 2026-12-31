# Docker Kit

Docker Kit brings consistent Compose conventions, deployment checks, portable backups and monitoring to Debian servers. Your applications still run with ordinary Docker Compose. You can remove the toolkit and keep running them.

## Quick Start

On Debian 13 with Bash, curl, CA certificates and root or sudo access, review the [installer](install.sh) and the trusted main branch before running it.

```bash
curl -fsSL https://raw.githubusercontent.com/bobapplemac/docker-kit/main/install.sh | bash
```

A fresh host offers Docker Engine and Docker Kit together. With Docker already present, the default is toolkit only. Without an interactive terminal, Engine changes require explicit authorization. For an independent Engine choose Engine only. For a development checkout use `./bin/docker-kit lint --source .` with Debian python3 and python3-yaml.

For a managed host, use `sudo docker-kit doctor --check` after updates. Review [Engine settings and bridge ownership](docs/engine.md) separately. A toolkit update leaves Docker and its networks running with their current settings.

For infrastructure hosts, [networkless Docker](docs/networkless.md) enforces explicit `host` or `none` networking through the Engine. It requires a clean Docker installation. The small host-side authorization component stays with Docker when you remove the tools.

**Upgrading from r19?** Keep your v1 recovery points. Review the [migration steps](docs/host.md#migrate-earlier-installations) for Debian's `python3-croniter` and the retired backup age settings. The [monitor](docs/monitor.md#backup-health) now checks starts against the actual jobs in `/etc/cron.d/docker-kit-backup`. Existing cron files stay in place.

## Prepare a trusted recipe

```bash
cd /opt/miniflux
docker-kit setup
docker-kit setup --check
docker compose up -d --wait
```

Run the last command yourself once the checks pass. [Setup](docs/setup.md) saves accepted deployment values, prepares declared resources and suggests native commands. It never deploys an application. See the [worked example](standards/examples/miniflux/README.md) and [recipe guide](standards/setup.md).

## Everyday commands

| Utility | Common use |
|---|---|
| [docker-kit setup](docs/setup.md) | Inspect one stack with `docker-kit setup --check`. Run `docker-kit setup` to prepare it or review outstanding changes. |
| [docker-kit show](docs/show.md) | Run `docker-kit show` in a trusted stack to read the recipe with local values. Only declared secrets and recognized references are masked. Review before sharing. |
| [docker-kit lint](docs/lint.md) | Run `docker-kit lint` inside a stack or outside one for the host overview. Inspect toolkit and Engine with `sudo docker-kit doctor --check`. |
| [docker-backup](docs/backup-restore.md) | Initialize storage with `sudo docker-backup setup --host`, review `sudo docker-backup setup ledger` and preview `sudo docker-backup ledger --dry-run`. Cold by default. |
| [docker-restore](docs/backup-restore.md#restore-one-recovery-point) | Choose a point with `sudo docker-backup list ledger`. Inspect `sudo docker-restore MANIFEST.json --dry-run --verify`. Restore uses a new directory and never starts containers. |
| [docker-monitor](docs/monitor.md) | Check `sudo docker-monitor status` or review cached image updates with `sudo docker-monitor outdated`. |
| [docker-cleanup](docs/cleanup.md) | Preview protected and reclaimable resources with `sudo docker-cleanup --dry-run`. |

Check the latest local results with `sudo docker-backup status`. Browse points and shared images with [docker-backup list](docs/backup-restore.md#browse-and-manage-points). Protect backups like your credentials. Test a [full recovery](docs/backup-restore.md#restore-one-recovery-point) in parallel with your existing backups. Check [scope and retention](standards/backup.md) before [scheduling](docs/backup-restore.md#scheduling). Check image coverage separately from archive integrity. Exit 3 can mean that the stack was preserved but exact offline image recovery is incomplete.

```text
Docker Kit · Compose Linter

  ledger · compose.yaml · Source + Resolved + Runtime

  ✓ No findings
  ✓ 1 healthy container
  ✓ No configuration drift

  Operational readiness
    Setup                  ✓ Complete
    Backup                 ✓ Ready
    Restore prerequisites  ✓ Ready
    Monitoring             ✓ Ready
```

Use [stack preferences](standards/settings.md) to keep recipe choices separate from local ones. Inspect origins with `docker-kit show --config -v`. List exceptions with `docker-kit lint --waivers`, try a run with `--no-waivers` or manage local choices interactively with `--waive` and `--unwaive`.

Run `docker-kit lint --source --strict --json compose.yaml` for deterministic offline feedback. Use `docker-kit lint ledger --for backup` to investigate a particular operation. Each utility verifies fresh evidence when it runs. A green report cannot predict a future mount failure or guarantee destination capacity.

## Author and operate

- Read the [portable Compose guide](standards/compose.md) and try [Miniflux behind Caddy](standards/examples/miniflux/README.md) with PostgreSQL. For smaller examples see [Beacon](standards/examples/beacon/README.md) or [Ledger](standards/examples/ledger/README.md). Keep deployment values private and local.
- See [installation and host settings](docs/host.md) for revision reporting, updates, exact repair and removal. [Engine management](docs/engine.md) covers ownership, profiles and networking. A compatible unmanaged Engine is supported.
- Installed stacks normally live at `/opt/<stack>/compose.yaml`. Configure the root in `/etc/docker-kit.yaml`. Review [operational prerequisites](docs/checks.md) and protect external data separately.
- The tested target is rootful Docker on Debian 13 amd64 with systemd. Resolved inspection needs a compatible Compose plugin and local network namespace support. Runtime inspection requires authorized access to the local Docker socket. No automatic privilege escalation during lint. Only resolve trusted projects. `--show-secrets` discloses declared values in previews and relevant diagnostics. Unclassified credentials may always appear.

## Project

[Manifesto](MANIFESTO.md) · [Standards](standards/README.md) · [Architecture](docs/development/architecture.md) · [Engineering tests](docs/development/testing.md) · [Roadmap](docs/development/roadmap.md) · [Changelog](CHANGELOG.md) · [License](LICENSE)
