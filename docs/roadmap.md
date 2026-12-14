# Incremental roadmap

This is a sequence of small deliverables, not a request to implement them all. Each milestone has its own tests, docs and release gate; stop after the authorized milestone. No empty future stubs or premature shared library. A usable release may be cut after any working milestone; v0.1.0 need not wait for all utilities.

| Milestone | Deliverable | Gate |
|---|---|---|
| 0 | Review spec, inspect existing gist, record conflicts/open decisions, initialize repo docs | Owner accepts implementation scope; no production changes |
| 1 | Bash bootstrap and docker-host regular/networkless install, automatic detection and takeover of official or Debian Docker packages, doctor/repair/uninstall | Disposable Debian 13 tests for fresh install, both takeover paths, repeat runs, workload preservation, and networkless isolation; derivative claims only after tests |
| 2 | docker-cleanup | Protected resources survive; safe preview and manual confirmation |
| 3a | docker-backup + docker-restore local MVP | Cold portable tar.gz, preserve/include, actual restore round trip, restart and extraction failure cases |
| 3b | Remote archive over rsync/SSH. Per-path policies and retention are separate increments. | Receiver verification before publication, retry without stack downtime, tested restore. Failure-safe pruning for the retention increment. |
| 4 | docker-monitor health | Minute cron and Kuma pushes, expected-state and failure behavior |
| 5a | docker-monitor updates/outdated | Same-tag registry checks, simple cache, independent health schedule |
| 5b | SMTP and optional pinned-version discovery | Dedup, errors, TLS, version/variant tests |
| 6 | Reevaluate after real use | Consolidate only actual duplication; assess language/dependencies; first-pass utility suite usable without wizard |
| 7+ | Deferred docker-upgrade | Simple registry pull first, then pinned edits, builds, versioned Dockerfiles, optional x-upgrade/hooks; Nextcloud acceptance |

Milestone 1 implementation and [VM validation](host.md#acceptance) are complete. Milestone 2 implementation and [cleanup VM validation](cleanup.md#disposable-vm-smoke-test) are complete. Milestone 3a implementation and [local backup and restore VM validation](backup-restore.md#disposable-vm-acceptance) are complete. Milestone 3b's [remote archive increment](backup-restore.md#remote-transfer-acceptance) is complete. Milestone 4 implementation and [health VM validation](monitor.md#disposable-vm-acceptance) are complete. Milestone 5a implementation and [registry VM validation](monitor.md#registry-vm-acceptance) are complete. Milestone 5b implementation and [SMTP and release VM validation](monitor.md#smtp-and-version-vm-acceptance) are complete. The Milestone 6 [release review and smoke validation](release-readiness.md) are complete.

Tests may use disposable VMs, shell fixtures and mocked endpoints. No live host operations without explicit permission. Test capabilities rather than claim support from static analysis. Document manual recovery. Use native commands in docs so toolkit is never required. Do not create a lib/ until justified.
