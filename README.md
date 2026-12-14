# Docker Kit

Docker Kit installs and manages rootful Docker on Debian 13 with systemd and documents conventions for native Compose deployments. It supports regular and networkless installations.

Run `sudo ./install.sh --dry-run` to preview an install. The [host guide](docs/host.md) covers prerequisites, Docker adoption, doctor, repair, uninstall, and VM test results. Use [docker-cleanup](docs/cleanup.md) to review and remove unused images and build cache after an upgrade.

The [deployment specification](docs/specification.md) defines the host and Compose conventions. Native Docker and Compose remain sufficient to operate every stack. The [roadmap](docs/roadmap.md) tracks planned utilities for backups, monitoring, and upgrades.

The [Milestone 0 review](docs/milestone-0.md) records the original installer revision, host-standard gaps, and Milestone 1 test gates.
