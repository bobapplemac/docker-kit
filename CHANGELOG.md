# Docker Kit changelog

[REVISION](REVISION) identifies the functional toolkit. Installation receipts record exactly which bytes were installed. Older entries below retain the historical per-script numbering.

## r25 · 2026-12-31

- Require explicit `host` or `none` networking on newly commissioned [networkless Engines](docs/networkless.md). Guard package installation, daemon startup and reload. Refuse historical state and preserve administrator bridges, forwarding and firewall policy.
- Keep authorization with Docker through release, uninstall and purge. Use `--repair-networkless` for host-side recovery. Only explicitly adopt previously commissioned installations with verified live enforcement.
- Add host-specific runtime and build guidance, inspect live authorization in doctor and report worker outages at host scope. Strengthen Proxmox detection and test the profile on Debian and virtualized Proxmox VE.

## r24 · 2026-12-31

- Separate [Engine and shared network management](docs/engine.md). Adopt and release either independently. Ordinary toolkit removal preserves management. [Purge](docs/host.md#doctor-repair-and-uninstall) releases it and requires acknowledgement before resetting a custom discovery root.
- Compare current defaults and administrator overrides with [doctor](docs/host.md#doctor-repair-and-uninstall). Introduce the `docker-kit.doctor/2` general assessment. Use `20m` × 5 for new managed logging. Require explicit restart or deferral on running Engines and preserve existing container settings.
- Allocate `docker-internal` using host and Docker evidence. Record the subnet in operator YAML, verify the network identity and require review of replacements. Document native Netkeeper retirement.

## r23 · 2026-12-31

- Check the running Engine, image store and [live storage](docs/checks.md#engine-maintenance) of every local workload before staging disruptive settings, restarting Docker or replacing packages. Preserve the first-start guards if storage changes during Debian package replacement.
- Require explicit [package authority](docs/engine.md#package-removal) and verify actual APT actions before dpkg. Updating an earlier toolkit grants no new removal rights.
- Check for a running local daemon before socket access. Keep offline inspection available and report an unavailable [monitoring](docs/monitor.md) inventory as a single host outage.

## r22 · 2026-12-30

- Check [live binds](docs/checks.md) against current host storage before cold or hot backup. Refuse mismatches and inconclusive evidence, including replaced files. Recheck the running set, honor shared namespace dependencies and recover only the original containers.
- Preserve verified [stack data](docs/backup-restore.md) when exact image preservation falls short. Reserve stack space first, reuse verified images across selected destinations and record incomplete offline coverage separately from corruption. Protect the last complete deployment during pruning. Continue to read existing v1 repositories.
- Compare [local and deployed images](docs/lint.md) by reference, immutable ID and applicable platform evidence. Explain potential deployment effects separately from drift. Retain active evidence on optional profile failures and refine probe, port, replica and namespace comparisons. Keep preview bounded and local.
- Recheck deployment inputs before cleanup publishes or removes candidates. Keep count labels together in narrow backup status headings.

## r21 · 2026-12-24

- Label the [oldest verification](docs/backup-restore.md#browse-and-manage-points) across a recovery point's required archives. A shared image can predate the point. Keep the individual check times in the verbose view.
- Group [backup status](docs/backup-restore.md#status-inventory-and-maintenance) by purpose. Distinguish the latest attempt from recorded destination health, identify individual image and recovery point checks and group repeated advice by affected destination.
- Describe simple host-local schedules in status, setup and missed-start notices. Keep the cron expression in verbose status and the operator's file authoritative. Report schemas, alert identities, verification and recovery policy are unchanged.

## r20 · 2026-12-24

- Browse points and images with [`docker-backup list`](docs/backup-restore.md#browse-and-manage-points). Report the combined integrity of each point and its required images. Protect, unprotect, annotate, verify or deliberately delete one point. Print restore commands without deploying. Use `--plain` for static output. Retire the restore list alias.
- Retain portable [v1 archives](standards/backup.md#portable-repository). Leave conflicting tags untouched, recover unambiguous missing tags and pin exact IDs in Compose only where needed. Preserve edited originals, review the diff and protect pending recovery images from cleanup. Keep startup manual.
- Share review controls across setup workflows. Separate host and stack editing, keep backup-only declarations minimal and estimate proposed settings on demand. Review schedule overlaps and diffs before saving.
- Read expected starts from [operator cron](docs/monitor.md#backup-health). Replace maximum-age alerts with a five-minute start grace period and independent operation outcomes. Expose enrolled stacks, destination health and latest starts in `status`. See [r19 migration](docs/host.md#migrate-earlier-installations) for retired keys and Debian `python3-croniter`.
- Preview verification without reading archive contents. Explain actual retention decisions, unmanaged series, separate pruning and collection scopes, estimated bytes and the impact of shared image failures. Update [report contracts](docs/backup-restore.md#status-inventory-and-maintenance) to `docker-kit.list/2` and `docker-kit.status/3`.

## r19 · 2026-12-23

- Share `accounts`, `directories` and `files` directly in each [configuration layer](standards/settings.md). Remove the setup wrapper from those declarations. Existing wizard history and permission review stay intact.

- Add [backup setup](docs/backup-restore.md), explicit enrollment, tagged selection, private staging and independent owned filesystem or SSH destinations. Choose cold or opt into hot capture. Recheck required storage and original container identities before recovery. Ordinary configuration drift warns and proceeds.
- Establish [portable v1 archives](standards/backup.md#portable-repository) with SHA-256 manifests, a shared library of exact deployed images, selective storage inclusion, protected points, sequential retention, verification, image GC and status. Keep scheduling in operator-managed cron and alert through [monitor](docs/monitor.md#backup-health).
- Restore a trusted manifest into new storage with explicit mapping, interruption evidence and offline image recovery. Preserve existing tags by default on conflict. Startup stays manual.
- Review [upgrade steps](docs/host.md#migrate-earlier-installations) for pigz and existing jobs. Previous CLI forms and tarball plus checksum recovery require manual review. No automatic migration or deletion of legacy data.

## r18 · 2026-12-20

- Correct the [setup plan](docs/setup.md) and permission prompts. Count only changed descendants as recursive work. Distinguish an explicit file inheriting a parent rule from changes beneath a directory. Keep the same default-No confirmations and expose both scopes in lint JSON.

## r17 · 2026-12-20

- Add [docker-kit setup](docs/setup.md) for guided or unattended preparation of one Compose stack. Inspect plans with `--check`, resume accepted answers, reconcile resources and leave application deployment to Compose.
- Define [recipe variables, system accounts and storage](standards/setup.md). Check declared links, mount identities and canaries independently during inspection, cold backup, recovery, restore and monitoring. Include the Miniflux and Ledger recipes.
- Move local settings to `.docker-kit/config.yaml`, store wizard progress separately in `.docker-kit/state.json` and inspect configuration with `docker-kit show --config`. No automatic migration.
- Mask declared secrets and their recognized references by default. Use `--show-secrets` for explicit disclosure. Name heuristics now only suggest lint classifications.
- Install Debian `python3-prompt-toolkit` for interactive setup. When using the r16 updater, [complete the dependency refresh](docs/host.md#migrate-earlier-installations).

## r16 · 2026-12-20

- Allow waivers for missing or disabled optional health checks. Count only active health warnings in the host indicator. Keep runtime failures, dependency requirements and operational evidence independent.

## r15 · 2026-12-20

- Resolve [stack preferences](standards/settings.md) from host defaults, Compose extensions and optional local YAML. Explain origins with `docker-kit show --settings -v`.
- Apply scoped lint waivers after prerequisite evaluation. List, bypass, create and withdraw exceptions. Report active and waived findings in lint and host JSON v2.
- Respect trusted discovery exclusions in host inspection and monitoring. Keep ignored containers visible and preserve explicit management, cleanup protection and backup checks.

## r14 · 2026-12-19

- Discover flat private Python modules during installation and update. Reconcile retired modules using protected evidence and authorize local replacements separately with `--replace-modified`. Refresh r13 once through the [bootstrap](docs/host.md#migrate-earlier-installations).
- Split preview rendering and project inspection into show.py and projects.py. Attribute repeated overrides to the winner, distinguish superseded substitutions and omit absent optional service files offline.
- Add a [tiered test runner](docs/development/testing.md) and exercise future inventories, interrupted retirement, refusal and exact repair in isolated guests.

## r13 · 2026-12-19

- Add `docker-kit show` for read-only source previews with deployment interpolation, limited override consolidation and optional service environment expansion.
- Keep credentials visible by default with a disclosure notice. Add best-effort redaction, terminal highlighting, input attribution and a bounded running-deployment drift warning.
- Cover native model equivalence, partial previews, installed execution and runtime separation with synthetic fixtures and disposable guest tests.

## r12 · 2026-12-19

- Compare removed execution and identity overrides with image defaults and generated Docker values. Preserve mandatory backup checks and require separate consent for confirmed material drift.
- Report limited supplementary comparisons separately from health and mandatory prerequisites. Group terminal findings, refine the host summary and link diagnostics to the portable standards.
- Clarify shared networking and excluded external storage. Add a tested Miniflux deployment with PostgreSQL and Caddy alongside Beacon and Ledger.

## r11 · 2026-12-19

- Replace per-file revisions with one global revision in all five commands, help, installation provenance and update checks.
- Separate exact repair from updating to main. Protect local changes and support removal through the bootstrap.
- Offer independent Engine installation with upstream or recommended settings. Distinguish ownership from compatibility and support explicit shared network provisioning.
- Select conventional overrides across inspection, backup, restore, monitoring and cleanup. Support DOCKER_HOSTNAME and isolate Docker control inputs.
- Account for replicas, intentional jobs, optional containers and effective health checks. Report deployment differences with DRIFT-01 and HEALTH-01.
- Exclude direct external application binds with warnings. Require deliberate consent for eligible drift and recheck storage, project inputs and restore prerequisites.
- Publish a standalone Compose guide, working Beacon and Ledger recipes, and consolidated operator and development guidance.

## Earlier script revisions

## 2026-12-19

| Script | Revision | Change |
| --- | --- | --- |
| [`bin/docker-backup`](bin/docker-backup) | `r7` | Use shared definition and deployment checks under the configured root. Preserve cold recovery guards. |
| [`bin/docker-cleanup`](bin/docker-cleanup) | `r2` | Discover protected projects under the validated stack root. |
| [`bin/docker-kit`](bin/docker-kit) | `r7` | Dispatch installed inspection, update, doctor and uninstall. Retire both legacy validators. |
| [`bin/docker-monitor`](bin/docker-monitor) | `r6` | Read host YAML and enforce the shared active-service predicates. |
| [`bin/docker-restore`](bin/docker-restore) | `r3` | Validate staged and published models with shared checks and repeat pre-start safeguards. |
| [`install.sh`](install.sh) | `r10` | Bootstrap one main snapshot and install private modules, standards data and public tools. |
| [`tests/bootstrap-vm.sh`](tests/bootstrap-vm.sh) | `r9` | Exercise streamed lifecycle, provenance, integrity, interrupted publication and recovery. |
| [`tests/cleanup-vm.sh`](tests/cleanup-vm.sh) | `r2` | Check protected paths relative to the selected root. |
| [`tests/host-vm.sh`](tests/host-vm.sh) | `r5` | Check installed tools and Engine management under the new layout. |
| [`tests/monitor-vm.sh`](tests/monitor-vm.sh) | `r3` | Use the consolidated settings and installed inspection paths. |
| [`tests/validate-vm.sh`](tests/validate-vm.sh) | `r2` | Exercise inspection and operational gates against real projects. |

## 2026-12-16

| Script | Revision | Change |
| --- | --- | --- |
| [`bin/docker-kit`](bin/docker-kit) | `r6` | Dispatch read-only checkout lint independently of host validation. C4 refines source checks, annotated locations, credential disclosure, short options and strict JSON reports. |

| Script | Revision | Change |
| --- | --- | --- |
| [`bin/docker-backup`](bin/docker-backup) | `r6` | Report IEC sizes and contributors, bound cold backup estimates, reject unclassified mounts and link targets, and verify the exact archive inventory. |
| [`tests/backup-recovery.sh`](tests/backup-recovery.sh) | `r2` | Exercise synthetic mount records and supply archive roots to the recovery checks. |
| [`tests/backup-vm.sh`](tests/backup-vm.sh) | `r4` | Approve the fixture's external target explicitly for include-mode round trips and refusals. |
| [`tests/backup-scope-vm.sh`](tests/backup-scope-vm.sh) | `r1` | Exercise IEC reporting, traversal, bounded authorization, capacity loss, cold changes and guarded recovery in a disposable VM. |

| Script | Revision | Change |
| --- | --- | --- |
| [`bin/docker-backup`](bin/docker-backup) | `r5` | Guard cold recovery with fresh storage, membership and state checks before each original container start. |
| [`tests/backup-recovery.sh`](tests/backup-recovery.sh) | `r1` | Simulate partial stops, identity changes, inspection and restart failures, and interrupted recovery. |
| [`tests/backup-vm.sh`](tests/backup-vm.sh) | `r3` | Count start attempts and check for fallback writes after mount loss, overmount and interruption in a disposable VM. |

## 2026-12-14

| Script | Revision | Change |
| --- | --- | --- |
| [`bin/docker-kit`](bin/docker-kit) | `r5` | Offer interactive Engine setup, separate toolkit and Engine removal, and add toolkit-wide doctor and repair. |
| [`install.sh`](install.sh) | `r9` | Launch the toolkit installer from a single HTTPS snapshot or a checkout and pass through terminal input. |
| [`tests/bootstrap-vm.sh`](tests/bootstrap-vm.sh) | `r8` | Verify the streamed setup prompt, unattended defaults, and toolkit repair. |
| [`tests/host-vm.sh`](tests/host-vm.sh) | `r4` | Verify setup and adoption prompts and independent toolkit and Engine removal. |

| Script | Revision | Change |
| --- | --- | --- |
| [`bin/docker-kit`](bin/docker-kit) | `r4` | Rename `docker-host` to `docker-kit` and add Compose validation for checkouts and Docker hosts. |
| [`bin/docker-backup`](bin/docker-backup) | `r4` | Share project, storage, and deployed mount checks with the Compose validator. |
| [`bin/docker-restore`](bin/docker-restore) | `r2` | Use the shared project and storage checks on staged Compose files. |
| [`bin/docker-monitor`](bin/docker-monitor) | `r5` | Share model validation and report standards warnings separately from health. |
| [`install.sh`](install.sh) | `r8` | Install docker-kit and retire recognized copies of docker-host without reconfiguring Docker. |
| [`tests/bootstrap-vm.sh`](tests/bootstrap-vm.sh) | `r7` | Exercise bootstrap and update through the renamed command. |
| [`tests/host-vm.sh`](tests/host-vm.sh) | `r3` | Test host management through the renamed command. |
| [`tests/monitor-vm.sh`](tests/monitor-vm.sh) | `r2` | Verify that validation warnings leave health and Kuma status independent. |
| [`tests/validate-vm.sh`](tests/validate-vm.sh) | `r1` | Exercise Compose validation, deployed inventory, mount drift, and backup preflight. |

| Script | Revision | Change |
| --- | --- | --- |
| [`install.sh`](install.sh) | `r7` | Report each installed or updated script with its revision and identify already-current runs. |
| [`tests/bootstrap-vm.sh`](tests/bootstrap-vm.sh) | `r6` | Verify update summaries for changed, missing, and already-current scripts. |

| Script | Revision | Change |
| --- | --- | --- |
| [`bin/docker-host`](https://github.com/bobapplemac/docker-kit/blob/eaea95c/bin/docker-host) | `r3` | Add a read-only update check and a command to refresh Docker Kit from one snapshot of main. |
| [`tests/bootstrap-vm.sh`](tests/bootstrap-vm.sh) | `r5` | Verify script comparison, one-archive self-update, and failed-update recovery. |

| Script | Revision | Change |
| --- | --- | --- |
| [`bin/docker-host`](https://github.com/bobapplemac/docker-kit/blob/f2c0e96/bin/docker-host) | `r2` | Ask whether to restart Docker during interactive installs with daemon settings ready to apply. |
| [`tests/host-vm.sh`](tests/host-vm.sh) | `r2` | Verify the restart prompt, deferred settings, and activation after approval on an adopted host. |
| [`tests/bootstrap-vm.sh`](tests/bootstrap-vm.sh) | `r4` | Test refreshing a command from its recorded revision as the toolkit gains new script revisions. |

| Script | Revision | Change |
| --- | --- | --- |
| [`install.sh`](install.sh) | `r6` | Refresh installed Docker Kit commands without reconfiguring Docker and preserve local changes. |
| [`tests/bootstrap-vm.sh`](tests/bootstrap-vm.sh) | `r3` | Verify changed command refresh, legacy recognition, and protection of locally edited commands. |

| Script | Revision | Change |
| --- | --- | --- |
| [`install.sh`](install.sh) | `r5` | Install missing core prerequisites before the Docker host handoff or a checkout install. |
| [`tests/bootstrap-vm.sh`](tests/bootstrap-vm.sh) | `r2` | Verify prerequisite setup, read-only preview, and safe reruns. |

| Script | Revision | Change |
| --- | --- | --- |
| [`install.sh`](install.sh) | `r4` | Share one toolkit installer for checkout and streamed bootstrap and add checkout `--tools-only`. |
| [`bin/docker-monitor`](bin/docker-monitor) | `r4` | Share platform matching and atomic state publication inside the monitor. |
| [`tests/bootstrap-vm.sh`](tests/bootstrap-vm.sh) | `r1` | Verify full toolkit installation, safe reruns, and conflict handling for both install routes. |

| Script | Revision | Change |
| --- | --- | --- |
| [`bin/docker-monitor`](bin/docker-monitor) | `r3` | Add opt-in numeric release suggestions and TLS SMTP notifications with delivery deduplication. |
| [`tests/monitor-notify-vm.sh`](tests/monitor-notify-vm.sh) | `r1` | Verify real SMTP delivery, retry, deduplication, and platform-aware release suggestions in a disposable VM. |

| Script | Revision | Change |
| --- | --- | --- |
| [`bin/docker-monitor`](bin/docker-monitor) | `r2` | Check same-tag platform updates with Buildx, report the cache offline, and optionally include cached counts in health pushes. |
| [`tests/monitor-updates-vm.sh`](tests/monitor-updates-vm.sh) | `r1` | Verify registry updates, platform selection, cache freshness, and health independence in a disposable VM. |

| Script | Revision | Change |
| --- | --- | --- |
| [`install.sh`](install.sh) | `r3` | Install `docker-monitor` through the streamed bootstrap. |
| [`bin/docker-monitor`](bin/docker-monitor) | `r1` | Check expected Compose services and independently push health to Kuma. |
| [`tests/monitor-vm.sh`](tests/monitor-vm.sh) | `r1` | Verify health, real Kuma heartbeat delivery, and minute cron in a disposable VM. |

| Script | Revision | Change |
| --- | --- | --- |
| [`bin/docker-backup`](bin/docker-backup) | `r3` | Default to `/var/backups/docker/<stack>/` and keep the hostname in the filename. |
| [`tests/backup-vm.sh`](tests/backup-vm.sh) | `r2` | Verify the new default path and that archives in the previous path stay intact. |

| Script | Revision | Change |
| --- | --- | --- |
| [`bin/docker-backup`](bin/docker-backup) | `r2` | Upload a completed archive with rsync over SSH, verify on the receiver, and retry without accessing Docker. |
| [`tests/backup-remote-vm.sh`](tests/backup-remote-vm.sh) | `r1` | Exercise interrupted transfer, receiver verification, retry, and restore between disposable VMs. |

| Script | Revision | Change |
| --- | --- | --- |
| [`install.sh`](install.sh) | `r2` | Install the local backup and restore commands in the streamed bootstrap. |
| [`bin/docker-backup`](bin/docker-backup) | `r1` | Create a cold local archive and resume the original running containers. |
| [`bin/docker-restore`](bin/docker-restore) | `r1` | Validate, stage, and restore a local stack archive. |
| [`tests/backup-vm.sh`](tests/backup-vm.sh) | `r1` | Exercise round trips and failure recovery in a disposable VM. |

Started revision tracking and added author, repository, and modification date to the script headers.

| Script | Revision |
| --- | --- |
| [`install.sh`](install.sh) | `r1` |
| [`bin/docker-host`](https://github.com/bobapplemac/docker-kit/blob/4531c9f/bin/docker-host) | `r1` |
| [`bin/docker-cleanup`](bin/docker-cleanup) | `r1` |
| [`tests/host-vm.sh`](tests/host-vm.sh) | `r1` |
| [`tests/cleanup-vm.sh`](tests/cleanup-vm.sh) | `r1` |
