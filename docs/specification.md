# Docker Kit — host and deployment standard

MUST, SHOULD, and MAY have their usual normative meanings. See the [host guide](host.md#acceptance) for tested installer behavior and the utility contracts for open decisions.

## 1. Scope and philosophy

Docker has two distinct uses:

1. Repository-specific builds: direct Docker/Dockerfiles as part of Makefiles, CI or other build tooling, to provide repeatable build dependencies. These are outside the infrastructure deployment standard; temporary Docker volumes, caches and ordinary build networking are allowed.
2. Persistent infrastructure: native Docker Compose stacks that describe repeatable application installations. Docker Kit standardizes these, but never owns their lifecycle or becomes a required intermediary.

Host owns networking, storage and administration; Compose describes and manages the application; Docker supplies the runtime. Favor simplicity, declarative configuration, portability, transparency, minimal host dependencies, host sovereignty, predictable names, recoverability and human/LLM readability. No mandatory web UI, orchestration engine, centralized management, automatic app updates, persistent management daemon or custom DSL.

## 2. Host standard

- HOST-001: Debian 13 (Trixie) is the primary supported OS. Support compatible Debian 13 derivatives such as LMDE and PVE after validation. Resolve underlying Debian release, not just derivative codename. Older releases, Ubuntu, Docker Desktop and other OSes are not initial targets.
- HOST-002: Rootful Docker Engine; servers normally have one interactive administrative user (root), and are dedicated to one or a few related stacks. Rootless Docker is out of scope. Root administration does not require overriding an upstream image's intended UID/GID; document ownership where non-root images require it. Owner generally runs containers as root; do not force `user: 0:0` when it breaks upstream assumptions.
- HOST-003: The installer MUST be idempotent. Toolkit uninstall MUST leave the Docker Engine and its configuration in place. Engine removal requires the explicit Engine uninstall operation. See the host contract for install, doctor, and repair.
- HOST-004: Two profiles: regular and networkless. When no profile is specified, managed hosts reuse their recorded profile. New installations default to networkless on detected Proxmox VE hosts, prompt on graphical desktops, and default to regular on console-only Debian. Both profiles run prebuilt images, pull updates, support Compose and bind mounts. Regular provides normal Docker networking and a shared `docker-internal` bridge. Networkless is deliberately for using containers like AppImage/Flatpak on hosts such as PVE and desktops, without Docker taking over host networking. General-purpose builds are not a networkless requirement.
- HOST-005: Networkless MUST NOT create Docker bridges, Docker firewall/NAT rules or alter host forwarding. Host networking is the normal mode; disconnected `none` is acceptable. No Docker DNS aliases, published port translation or custom bridge networks. Docker binaries include networking code; disable its automatic infrastructure rather than pretending it is a separately removable package. Verify real behavior on supported hosts; never remove unrelated bridges, firewall rules or routes.
- HOST-006: Bounded `json-file` logs; approved future default 20m × 5 files per container, existing installer 10m × 3 pending G. Docker/containerd may use vendor systemd units; no per-stack systemd service by default.

## 3–4. Deployment conventions

Use the [portable Compose standard](../standards/compose.md) for stack layout, networking, identity and source rules. The canonical installation root defaults to /opt and can be set through /etc/docker-kit.yaml.

## 5. Lifecycle and documentation

- LIFE-001: Native `docker compose up -d` manages lifecycle. Persistent app/database/worker services SHOULD use `restart: unless-stopped`; one-shot jobs use `restart: "no"`. Meaningful healthchecks and health-based dependencies where appropriate. No unnecessary privileged mode, capabilities or Docker socket; document genuine exceptions.
- LIFE-002: Typical workflow: `cd /opt/<stack>`; `docker compose config --quiet`; `docker compose pull`; `docker compose up -d`; verify; optionally `docker-cleanup`. Custom builds use native build commands. Stop/down use Compose; no `down -v` in tooling. No automatic Watchtower-style updates or scheduled indiscriminate pruning.
- LIFE-003: Prefer straightforward explicit config, documented prerequisites, graceful shutdown and appropriate resource settings. No arbitrary limits or IPv6 policy imposed globally. Document host/container timezone where useful.
- LIFE-004: Optional `x-setup` extension may hold idempotent host-side setup commands relative to stack root (mkdir/install, permissions, symlinks, prerequisite checks). Never overwrite existing data or modify unrelated host configuration. README is equally acceptable. Only execute reviewed trusted commands explicitly; no auto-execution of untrusted Compose metadata. Future `x-upgrade` is optional and deferred.

## 6. Toolkit boundaries

Commands: docker-kit, docker-cleanup, docker-backup, docker-restore, docker-monitor, eventually docker-upgrade. Monitor observes and reports, upgrade modifies deployments, cleanup reclaims unused resources, and backup and restore protect data. Docker Kit manages the host and provides [read-only Compose validation](lint.md). A failed check identifies a required assumption. Warnings report recommendations or deployment-specific dependencies. Utilities are native host scripts and use ordinary Docker/Compose CLI, tar, curl, cron, flock, and jq/yq as justified. Native Docker and Compose remain sufficient to run stacks. See individual contracts.

## 7. Compose source conventions

See the [canonical portable standard](../standards/compose.md).
