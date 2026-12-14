# Docker Kit

Docker Kit installs and manages rootful Docker on Debian 13 with systemd and documents conventions for native Compose deployments. It supports regular and networkless installations.

## Quick Start

With Bash, curl, CA certificates and sudo (or a root shell), stream the installer from GitHub's `main` branch when the repository is publicly accessible.

```bash
curl -fsSL https://raw.githubusercontent.com/bobapplemac/docker-kit/main/install.sh | bash
```

This installs `docker-host`, `docker-cleanup`, `docker-backup`, `docker-restore`, and `docker-monitor` in `/usr/local/sbin`. The installer then prints the command to configure Docker. Install the host prerequisites and use `sudo docker-host install --dry-run` if you want to preview the changes first.

```bash
sudo docker-host install
```

While the repository is private, clone it with your GitHub credentials and run the installer from the checkout.

```bash
git clone git@github.com:bobapplemac/docker-kit.git
cd docker-kit
sudo ./install.sh --tools-only
sudo ./install.sh --dry-run
sudo ./install.sh
```

The [host guide](docs/host.md) covers prerequisites, profile selection, Docker adoption, doctor, repair, uninstall, and VM test results. Use [docker-cleanup](docs/cleanup.md) to review and remove unused images and build cache after an upgrade.

Use [docker-backup and docker-restore](docs/backup-restore.md) to archive a Compose stack, optionally send it over SSH, and restore it from a local copy.

Use [docker-monitor](docs/monitor.md) to check Compose health, push to Uptime Kuma, and report image updates with optional release suggestions and SMTP notifications.

The [deployment specification](docs/specification.md) defines the host and Compose conventions. Native Docker and Compose remain sufficient to operate every stack. The [roadmap](docs/roadmap.md) tracks remote backups, monitoring, and upgrades.

The [Milestone 0 review](docs/milestone-0.md) records the original installer revision, host-standard gaps, and Milestone 1 test gates.

The [release readiness review](docs/release-readiness.md) records the tested release scope and the decisions to resolve before implementing `docker-upgrade`.

Docker Kit is available under the [0BSD license](LICENSE).

Compare a script's header revision with its latest entry in the [changelog](CHANGELOG.md).
