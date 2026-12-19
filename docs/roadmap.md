# Incremental roadmap

## Current sequence · 2026-12-19

The first suite below is development history. No production host has adopted Docker Kit yet. Retain useful behavior and native Docker compatibility. Do not maintain development-only commands, JSON versions or migration machinery without a concrete consumer. Each increment needs separate approval. The December audit is retained outside the checkout pending documentation integration.

| Milestone | Delivery and gate |
|---|---|
| A | Guard cold backup recovery. Verify mounts, binds, project membership and original running IDs before any start. Exercise interruption and loss in a disposable VM. |
| B | Bound archive traversal **before estimating**. Classify nested mounts including same-device binds, links, overlaps and host resources. Refuse unknown boundaries. Add a configurable included-data size safeguard. |
| C | Read-only source lint in the checkout, with deterministic fixtures, stable rule IDs, Option G checks, and source positions. Approved contract and checkout delivery in [lint](lint.md). No metadata dependency. |
| D | [Installed lint, shared prerequisites, native and host inspection](milestone-d.md), plus verified distribution and maintenance. |
| Show | Separately authorize a read-only interpolated preview after D. Defer the settings view until metadata evaluation exists. |
| E | Dedicated metadata design review before implementing a schema, override precedence or precise waivers. Keep operational predicates independent. |
| F | Runtime evidence and protection of local builds, storage and cleanup candidates. |
| G | Host defaults and safe adoption, then persistent bridge allocation and drift checks. |
| H | Explicit archive coverage and safe restoration, JSON integrity manifest and receiver verification. Retain existing recovery capabilities where useful. |
| I | Extend notification-only monitoring with one-shot evidence, version classes and proven build dependencies. No schedule change. |
| J | Explicit one-time setup, reviewed reconciliation, local values and actual-state doctor. |
| K | Optional bounded sanitized export and narrowly authorized waiver edits with snippet fallback. No general writer, embedded AI or unattended upgrades. |

### B · archive boundaries and size

A is accepted. B uses the existing archive walk for logical bytes, hardlink accounting and largest contributors. The [backup contract](backup-restore.md#size-and-capacity) defines the 5 GiB default, bounded CLI and cron settings, interactive approval and cold recheck. Mount and capacity checks always apply. Keep the checksum pair. Defer selective policies and manifest changes to E and H.

### C · checkout lint and show investigation

- C1 covers source evidence, bounded diagnostics, JSON, presentation controls, explicit identity and image references.
- C2 adds Option G group and property ordering, indentation, spacing and source layout.
- C3 adds environment mapping and quoting, explicit transport checks and reviewed [fixtures](../tests/fixtures/lint).
- C4 refines source diagnostics, disclosure, rules and policy consistency. Preserve the [catalog](../standards/rules.json) and test complete canonical documentation examples under strict mode. Revisit module boundaries when packaging. Future AGENTS.md guidance should use `docker-kit lint --strict --json`, review a small behavior-preserving diff, then recheck. Review redaction before sending reports externally.
- After D, follow the [approved show design](show-design.md). No preview becomes a deployment input.
- Treat active and inactive Compose profiles deliberately in setup, monitoring, backup, doctor and show. Experiment with native pre_start initialization containers on disposable bind mounts before relying on their availability or semantics.

### D · Installed inspection

The [lint contract](lint.md) defines selector precedence, source, native and runtime layers, operational summaries and exit policy. The [crosswalk](checks.md) records the removal of both previous validators. Host settings, receipt, update and recovery are documented in [host management](host.md).

### Metadata design constraints for E

Highest precedence first, explicit CLI arguments → stack-local `.docker-kit.yaml` → tracked Compose `x-docker-kit` → host-wide `/etc/docker-kit.yaml` → built-in defaults. Keep `.env` for Compose variables. The optional local YAML stays out of Git by default. Include it and `.env` in ordinary stack backups.

Preserve provenance through inheritance, explicit overrides, removal of inherited entries, resets to built-in defaults, clearing collections and withdrawal of individual inherited waivers. Recipe waivers live in the extension. Deployment waivers live in local YAML. Automated acknowledgement should default to local scope unless the operator explicitly selects recipe scope. Waivers never bypass operational prerequisites. A dedicated workshop must settle syntax, schema, selectors and combination behavior before implementation.

### Decisions across later milestones

- Retain Bash for orchestration, packaged Debian dependencies when justified, and native Compose operation after removal. No mandatory platform, renderer, formatter, general refactorer or upgrade wizard.
- Ordinary new hosts default to regular. Preserve recorded profiles. Recommend networkless on detected PVE and require deliberate confirmation for regular there. Adopt suitable networks. Prefer 172.23.10.0/24 with conflict-aware /24 fallback within 172.16.0.0/12 only, MTU 1500 and managed IPv6 off. Plan bounded json-file 20m × 5. No unexpected restarts, readdressing or recreation.
- Keep operator-managed cron defaults of one minute for health and six hours for discovery with twelve-hour cache freshness. Plan configurable drift checks every 15 minutes with a 30-minute grace period, one notification per persistent condition, a reset on meaningful intended changes and recovery notices. Keep credentials private. Manual lint reports observed drift immediately. Keep the intervals independent. Kuma owns maintenance. Operators control upgrades.
- Review versioned extensions, setup and scripts, credentials, interpolation, mount selectors, links, backup policies, waivers and editing, monitor settings, precedence and overrides together before final syntax. The clone-and-setup recipe is aspirational. Keep architecture, constants and sensible defaults readable inline. Externalize genuinely local values without redundant templates. Hand-authored stacks remain legitimate.
- Keep the [manifesto](../MANIFESTO.md) and the [portable standards](../standards/README.md) aligned with tested behavior.

## Original development milestones

Each milestone has its own tests and documentation. Stop after the authorized milestone. Use completed tools directly from `main` and track their changes by script revision and Git history.

| Milestone | Deliverable | Gate |
|---|---|---|
| 0 | Review spec, inspect existing gist, record conflicts/open decisions, initialize repo docs | Owner accepts implementation scope; no production changes |
| 1 | Bash bootstrap and docker-kit regular/networkless install, automatic detection and takeover of official or Debian Docker packages, doctor/repair/uninstall | Disposable Debian 13 tests for fresh install, both takeover paths, repeat runs, workload preservation, and networkless isolation; derivative claims only after tests |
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
