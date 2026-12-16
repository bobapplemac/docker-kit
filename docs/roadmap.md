# Incremental roadmap

## Current sequence · 2026-12-16

The first suite below is development history. No production host has adopted Docker Kit yet. Retain useful behavior and native Docker compatibility. Do not maintain development-only commands, JSON versions or migration machinery without a concrete consumer. Each increment needs separate approval. The December audit is retained outside the checkout pending documentation integration.

| Milestone | Delivery and gate |
|---|---|
| A | Guard cold backup recovery. Verify mounts, binds, project membership and original running IDs before any start. Exercise interruption and loss in a disposable VM. |
| B | Bound archive traversal **before estimating**. Classify nested mounts including same-device binds, links, overlaps and host resources. Refuse unknown boundaries. Add a configurable included-data size safeguard. |
| C | First useful read-only source lint in the checkout, with deterministic fixtures, stable rule IDs, Option G checks, and source positions. Ratify the diagnostic contract first. No metadata dependency. |
| D | Integrate native resolution and installed lint, replace public validate once useful checks transfer. Verify packaging, update, repair and uninstall. |
| E | Dedicated metadata design review before implementing a schema, override precedence or precise waivers. Keep operational predicates independent. |
| F | Runtime evidence and protection of local builds, storage and cleanup candidates. |
| G | Host defaults and safe adoption, then persistent bridge allocation and drift checks. |
| H | Explicit archive coverage and safe restoration, JSON integrity manifest and receiver verification. Retain existing recovery capabilities where useful. |
| I | Extend notification-only monitoring with one-shot evidence, version classes and proven build dependencies. No schedule change. |
| J | Explicit one-time setup, reviewed reconciliation, local values and actual-state doctor. |
| K | Optional bounded sanitized export and narrowly authorized waiver edits with snippet fallback. No general writer, embedded AI or unattended upgrades. |

### B planning constraints

Reuse `docker-backup`'s Python `archive_size` walk and independent `check_capacity`. Account for included logical file bytes separately from archive overhead, reserve and compressed size. Count hardlinks consistently with the archive and report the largest contributing directories where practical. Start with a proposed **5 GiB** threshold including ordinary local data. Show the estimate on dry-run. Above the limit require interactive confirmation before downtime, or refuse unattended runs without explicit authorization. Provide a configurable threshold and a per-run override. If the cold estimate grows beyond authorization, abort and recover safely. Size approval can never override mount identity, traversal or capacity checks. Review units, growth policy and interface in B. Do not require a metadata schema for this.

### Before C · validation architecture review

| Boundary today | Input, consumer and result | Disposition |
|---|---|---|
| `docker-kit validate` | Operators and `check_host_stacks` in doctor/repair. `validate_stacks` discovers an explicit file or canonical host projects, renders all profiles offline, optionally inspects containers, compares paths, aliases and host profile, then emits text or aggregated JSON v1 PASS/WARN/FAIL. A failed render currently conflates missing inputs, tool failure and invalid source. | Replace with one public `docker-kit lint` entry point. Keep explicit selection, inventory and drift checks. Update README, host guide, error hints, doctor and tests together. No permanent alias or v1 adapter needed. |
| `docker-kit validate-model` | Private command. Reads caller-selected JSON without discovery or re-render. `storage` for backup checks project, storage types and input files. `runtime` compares the same model to captured container labels and binds. `staged-storage` for restore maps final paths to staging and defers existence checks. `monitor` validates active project identity and service definitions without rejecting volume conventions. Emits individual JSON findings and nonzero on policy failure. | Keep this narrow process boundary for Bash callers initially. They already render different views and use a sibling executable. Preserve the useful predicates, not necessarily the command spelling. Avoid invoking the public linter in these operations. |
| Proposed lint | Authors and operators need source bytes and locations, optional native semantics and explicitly requested runtime facts. Emit deterministic text/JSON with domain, rule/subcheck, stable target, evidence, expected/observed safe facts, action and applicability. Separate native or inspection errors, unavailable evidence, warnings and acknowledged deviations. | Python 3 with packaged source-aware parser is appropriate. Source-only must work without Docker. Apply waiver matching only to eligible standards findings after evaluation. Never rewrite ordinary inputs or infer readiness from a clean report. |

**Share observations, separate authority.** Both current paths use `model_findings`, `input_paths`, `check_paths` and `validate_runtime`. They mix data collection, legacy severity and policy. Extract the repeated facts at the point the second implementation would need them. For example, report the normalized bind target, resolved host path, existence and observed type. Lint may warn about layout. Backup independently requires current data coverage and safe recovery. Restore validates projected paths, then actual startup readiness. Monitor requires reliable active service identity and counts. Keep the backup mount snapshot, archive checks and recovery state private to backup.

Use native Compose for selection and interpolation. Centralize the controlled environment and selection inputs when consolidating renders. Preserve intentional differences between all-profile inventory, active services and staged trees. Doctor can present lint findings separately from host checks. Repair must plan from fresh ownership, configuration, endpoint and approval evidence. Setup, cleanup and monitoring likewise own their prerequisites. No utility may use filtered lint, its aggregate exit status or a setup marker as permission.

A sourced Bash library would add packaging and shell-state coupling without solving source inspection. Moving every caller to Python would add churn. When D packages Python, compare the cost of keeping jq predicates with moving genuinely shared structured checks to a small private module invoked directly by lint and through a thin private CLI by Bash. Prefer the module if it eliminates duplicate predicates without introducing a YAML dependency for model-only checks. Avoid maintaining parallel rule engines. Verify identical operational decisions with and without waivers, wrong scope, failed inspection and benign style changes. Compare behavior across the existing VM suites, not legacy report bytes.

### Decisions across later milestones

- Retain Bash for orchestration, packaged Debian dependencies when justified, and native Compose operation after removal. No mandatory platform, renderer, formatter, general refactorer or upgrade wizard.
- Ordinary new hosts default to regular. Preserve recorded profiles. Recommend networkless on detected PVE and require deliberate confirmation for regular there. Adopt suitable networks. Prefer 172.23.10.0/24 with conflict-aware /24 fallback within 172.16.0.0/12 only, MTU 1500 and managed IPv6 off. Plan bounded json-file 20m × 5. No unexpected restarts, readdressing or recreation.
- Keep operator-managed cron defaults of one minute for health and six hours for discovery with twelve-hour cache freshness. All three remain independently configurable. Kuma owns maintenance. Operators control upgrades.
- Review versioned extensions, setup and scripts, credentials, interpolation, mount selectors, links, backup policies, waivers and editing, monitor settings, precedence and overrides together before final syntax. The clone-and-setup recipe is aspirational. Keep architecture, constants and sensible defaults readable inline. Externalize genuinely local values without redundant templates. Hand-authored stacks remain legitimate.
- At documentation integration use a single Git standard, stable catalog, fixture-backed examples, compatibility record, utility guides and concise agent guidance. Adopt the supplied manifesto with light edits to keep automation selective and upgrades operator-controlled. Preserve this closing exactly:

> The specification defines it. You or your agent author it.
> The linter verifies it. Docker runs it.
>
> Andrew can finally stop rearranging YAML.
>
> **Made with care. Deployed by machines.**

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

The [Compose validator](host.md#validate-compose-stacks) consolidates host operations under `docker-kit` and shares project and storage checks with backup, restore, and monitoring. The deferred upgrade milestone remains separate.
