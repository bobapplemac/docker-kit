# Docker Kit

Docker Kit installs and manages rootful Docker on Debian 13 with systemd and documents conventions for native Compose deployments. It supports regular and networkless installations.

Run `docker-kit lint` in a stack to see its conventions, configuration and operational prerequisites. Outside a stack it summarizes the host. Use `docker-kit lint --source .` for a checkout without Docker or credentials. Native Docker Compose remains sufficient to run your applications.

[Manifesto](MANIFESTO.md) · [Portable standards and examples](standards/README.md) · [Inspection guide](docs/lint.md)

## Quick Start

With Bash, curl, CA certificates and sudo (or a root shell), stream the installer from GitHub's `main` branch.

```bash
curl -fsSL https://raw.githubusercontent.com/bobapplemac/docker-kit/main/install.sh | bash
```

The bootstrap downloads one archive from GitHub over HTTPS without using Git. It installs the five Docker Kit commands and offers to install or adopt Docker Engine when a terminal is available. A fresh interactive host defaults to toolkit and Engine. A host with Docker defaults to toolkit only. An unattended run defaults to the toolkit only.

```bash
sudo docker-kit engine install --dry-run
sudo docker-kit engine install
```

For an unattended setup with Docker Engine, pass `--with-engine` to the bootstrap.

```bash
curl -fsSL https://raw.githubusercontent.com/bobapplemac/docker-kit/main/install.sh | bash -s -- --with-engine
```

Use `docker-kit update --check` to compare installed components with `main` and `sudo docker-kit update` to refresh them without restarting or reconfiguring Docker. APT handles Engine updates. Rerun the bootstrap to migrate the previous managed /usr/local/sbin installation. Review cron paths afterwards.

To inspect the scripts or test them from a local checkout, clone `main` and run the installer there.

```bash
git clone --branch main https://github.com/bobapplemac/docker-kit.git
cd docker-kit
sudo ./install.sh --tools-only
sudo docker-kit engine install --dry-run
sudo docker-kit engine install
```

To refresh from a checkout, run `git pull --ff-only` and `sudo ./install.sh --tools-only`.

`sudo docker-kit doctor --check` checks the toolkit and Engine. Use `sudo docker-kit doctor --repair` for a guided repair. `sudo docker-kit uninstall` removes the toolkit and leaves Docker running. [Repair and removal](docs/host.md#doctor-repair-and-uninstall)

## Inspect a Compose stack

```bash
docker-kit lint
docker-kit lint nextcloud --for backup
docker-kit lint --host --verbose --redact
docker-kit lint --source --strict --json ./compose.yaml
```

Use Debian python3 and python3-yaml to run `./bin/docker-kit lint --source standards/examples/beacon` from this repository. The installed command uses the same checks. Use `--resolved` only on trusted inputs. **Verbose text displays unredacted source even when redirected.** JSON defaults to best-effort credential masking. Review reports before sharing.

Host settings live in `/etc/docker-kit.yaml`. The default stack root is `/opt`. Changing it does not move data. [Shared prerequisites](docs/checks.md) explain why a standards warning may block one operation and leave another usable.

The [host guide](docs/host.md) covers prerequisites, profile selection, Docker adoption, doctor, repair, uninstall, and VM test results. Use [docker-cleanup](docs/cleanup.md) to review and remove unused images and build cache after an upgrade.

Use [docker-backup and docker-restore](docs/backup-restore.md) to archive a Compose stack, optionally send it over SSH, and restore it from a local copy.

Use [docker-monitor](docs/monitor.md) to check Compose health, push to Uptime Kuma, and report image updates with optional release suggestions and SMTP notifications.

The [deployment specification](docs/specification.md) defines the host and Compose conventions. Native Docker and Compose remain sufficient to operate every stack. The [roadmap](docs/roadmap.md) tracks remote backups, monitoring, and upgrades.

The [Milestone 0 review](docs/milestone-0.md) records the original installer revision, host-standard gaps, and Milestone 1 test gates.

The [Milestone 6 review](docs/release-readiness.md) records the tested configurations and the decisions to revisit if work on `docker-upgrade` resumes.

Docker Kit is available under the [0BSD license](LICENSE).

Get the latest scripts from `main`. Each script has its own `r#` revision in its header. The [changelog](CHANGELOG.md) and Git history track revision changes.
