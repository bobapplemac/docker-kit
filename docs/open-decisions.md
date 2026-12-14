# Proposed defaults and unresolved decisions

These are not blockers to documenting the project. Resolve only the decisions relevant to the milestone being implemented; do not use them to expand scope.

- License, exact release numbering, packaging/bootstrap distribution method and toolkit update mechanism: owner choice; no license assumed.
- The [Milestone 0 review](milestone-0.md) records the gist revision and documented Docker behavior. The [VM results](host.md#acceptance) show the host configurations validated so far. Other architectures, other derivative releases, and Docker’s native nftables backend still need validation.
- Milestone 1 automatically detects and adopts official Docker packages or replaces Debian Docker packages when installing the regular profile. Package replacement requires downtime approval. Uninstall removes Docker packages after either path and preserves workload data. Optional data-root/version pinning, broader package-family migration, and profile migrations are open.
- Suggested host paths and 10m x 3 log limits; daemon default vs repeat in Compose; explicit project name and hostname variable vs literal host name; container_name generally omitted. Host-resource mount exceptions are proposed.
- Backup default stop/start recommended vs owner's initial down/up sketch; preserve previous running state either way. Default symlink preserve, include dereferences to ordinary restored files/directories; exclude/per-path handling can follow. Default backup path, compression, metadata/checksum format, remote transport, retention, replacement restore and exact image restoration are incremental decisions. No maintenance suppression is settled.
- Cleanup protected image discovery and optional rollback retention; start conservative, no default deletion of containers/networks/volumes. No blanket prune.
- Monitor subcommand spelling and config format, suggested health/registry intervals, grace period, expected-state model, SMTP/registry dependencies and notifications; health and registry execution independent. Unified monitor naming and separate upgrade naming are settled.
- Upgrade language, parsing approach, x-upgrade schema, version rules, hooks, rollback and actual Nextcloud files: deferred. No mandatory Python/shared framework now.
- YAML configs are a proposed convenience, not a requirement to invent a config framework. Use the simplest safe data representation for the current utility.
