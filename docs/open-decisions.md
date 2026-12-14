# Proposed defaults and unresolved decisions

These are not blockers to documenting the project. Resolve only the decisions relevant to the milestone being implemented; do not use them to expand scope.

- Scripts are distributed from `main` and tracked by their header revisions, the changelog, and Git history. Rerun the [bootstrap](../README.md#quick-start) to refresh the installed commands.
- The [Milestone 0 review](milestone-0.md) records the gist revision and documented Docker behavior. The [VM results](host.md#acceptance) show the host configurations validated so far. Other architectures, other derivative releases, and Docker’s native nftables backend still need validation.
- Milestone 1 automatically detects and adopts official Docker packages or replaces Debian Docker packages when installing the regular profile. Package replacement requires downtime approval. Uninstall removes Docker packages after either path and preserves workload data. Optional data-root/version pinning, broader package-family migration, and profile migrations are open.
- Suggested host paths and 10m x 3 log limits; daemon default vs repeat in Compose; explicit project name and hostname variable vs literal host name; container_name generally omitted. Host-resource mount exceptions are proposed.
- Milestone 3a uses cold stop/start, a local tar.gz with a SHA-256 sidecar, and preserve/include symlink modes. Milestone 3b adds rsync over SSH with receiver verification. Other transports or an operator-managed post-backup command, retention, per-path handling, replacement restore, and exact image restoration remain open. See the [backup and restore guide](backup-restore.md).
- Cleanup protected image discovery and optional rollback retention; start conservative, no default deletion of containers/networks/volumes. No blanket prune.
- Milestone 4 uses `docker-monitor health` and `status`, Compose discovery, a 120-second startup grace default, and minute cron. Milestone 5a uses Buildx for same-tag registry checks and a root-only cache. Milestone 5b adds optional SMTP with on-change delivery by default and opt-in numeric release tags. Custom tag patterns and upstream checks for local builds remain deferred. See the [monitor guide](monitor.md).
- Upgrade language, parsing approach, x-upgrade schema, version rules, hooks, rollback and actual Nextcloud files: deferred. No mandatory Python/shared framework now.
- YAML configs are a proposed convenience, not a requirement to invent a config framework. Use the simplest safe data representation for the current utility.
