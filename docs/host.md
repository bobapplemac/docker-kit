# Installer and docker-host

## Starting point

Owner's existing Debian installer: https://gist.github.com/bobapplemac/ed4ec692bb8363fc32f658f181eeebac . Fetch and inspect the actual current script during implementation, record revision, and retain useful behavior. This starter does not bundle or independently verify the gist. Prior discussion identified official Docker packages/APT repo and Mike Farah yq for x-setup; verify rather than assume. Avoid blanket console logging changes, blind conflict removals and architecture-specific downloads without checks.

## Interface

`install.sh --profile regular|networkless` bootstrap; installed `docker-host install --profile ...`, `doctor`, `repair`, `uninstall`, optionally `status`. `--dry-run`, `--yes`, engine version and data-root options are proposed where useful. Toolkit upgrade and engine upgrade should be distinct explicit actions, not incidental to reinstall. No automatic profile switching on an existing host.

## Installation requirements

Use official Debian Docker packages (Engine, CLI, containerd, Compose plugin, Buildx as appropriate), modern deb822 source/keyring, correct architecture and underlying Debian release. Validate OS, conflicts, existing installation and config. Require root or elevate once. Idempotently install scripts and optional dependencies; install sample configs without overwriting local settings. Validate daemon config before restart; restart only when required and disclose impact. Never silently overwrite unrelated settings. Record selected profile and owned files/settings; doctor read-only; repair changes only owned/approved settings; uninstall preserves application data and Docker state by default. Explicit purge, if later implemented, requires clear authorization and must never delete /opt stacks. Handle partial installs and report errors.

Suggested paths: `/usr/local/sbin/docker-*`, `/etc/docker-kit/`, `/var/lib/docker-kit/` (only as needed), `/run/docker-kit/` (locks), `/etc/cron.d/` (configured jobs). `/usr/local/lib/docker-kit/` only if real reusable helpers emerge. Config secrets root-owned 0600. Preserve host-specific settings. `/opt` reserved for stacks.

Regular daemon baseline proposal:
```json
{"log-driver":"json-file","log-opts":{"max-size":"10m","max-file":"3"}}
```
Create external docker-internal bridge if absent; do not recreate incompatible existing network silently. Check existing subnet/route conflicts.

Networkless baseline candidate (must be tested against installed Engine/firewall backend):
```json
{"bridge":"none","iptables":false,"ip6tables":false,"ip-forward":false,"ip-masq":false,"userland-proxy":false,"log-driver":"json-file","log-opts":{"max-size":"10m","max-file":"3"}}
```
Prevent package installation from starting Docker with default bridge settings before config is applied. Preserve pre-existing service startup policy and host forwarding. Do not disable host networking, or delete arbitrary bridges/firewall rules. Networkless is a supported usage constraint, not a security sandbox preventing root from issuing conflicting Docker commands. Do not promise arbitrary builds; networkless prebuilt app runtime only.

## Acceptance

Disposable Debian 13 VM: clean install and repeat, existing config adoption/refusal, doctor drift, repair, uninstall preservation, Compose smoke test and pull. Networkless: capture before/after links/routes/forwarding/firewall/NAT; no Docker-created bridges/rules or forwarding changes; host-mode app works, no accidental default networks; confirm before declaring PVE/LMDE supported. Test Docker daemon down and package failures. Explicit profile migration may be deferred; refuse unsafe transitions. Doctor can later report toolkit config, cron, missing mounts, stack conventions, backup/update status without rewriting application files.
