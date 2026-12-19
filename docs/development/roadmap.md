# Development roadmap

Each step needs separate authorization. The command examples and policy sketches here describe future interfaces. For current behavior see the [operator guides](../../README.md) and [architecture](architecture.md).

## Read-only preview

Plan `docker-kit show [--plain] [--redact | --unredacted]` as an interpolated view of the authored recipe. Keep comments, order, whitespace, relative paths, quote style and compact syntax wherever practical. Send only YAML to stdout. Highlight substitutions and unresolved values on interactive terminals unless plain output is selected. Default to unredacted on every destination and warn on stderr before printing it.

```text
docker-kit: Unredacted output may contain credentials.
Use --redact to conceal them.
```

Apply [lint disclosure controls](../lint.md#presentation-and-disclosure), including masking sensitive unresolved defaults on request and always escaping terminal controls. Preserve uncertain expressions, explain omissions on stderr and return 3 for incomplete evidence, 1 for invalid input or 2 for invocation or inspection failure. Withhold the preview if uncertainty cannot be localized. Leave the merged model to `docker compose config`. Never deploy generated output.

Reuse the trusted input selection, profile handling, isolation and limits used by Resolved inspection. Start with a unique scalar at a stable semantic path. Map proven native values to original byte spans, preserve untouched ranges, quote safely and compare typed values and native JSON again in private with identical inputs. Reject ambiguous provenance, normalization or unstable input. Neither keys nor comments should be interpolated. Keep service environment file references intact. Never source files or implement interpolation with shell substitution.

Earlier Compose v5.8.1 experiments found that even reduced normalization expanded short binds and ports and lost source layout. Single-quoted Compose scalars interpolated, dollars could remain doubled, and environment reports disclosed secrets. Recheck this behavior against the target plugin. Equivalent JSON alone cannot prove source fidelity or container process values.

After E, `docker-kit show --settings [--verbose]` should annotate effective settings with their winning source and optionally show inheritance, resets and withdrawals.

## E · Metadata and waivers

Hold a design workshop before implementing schema or merge behavior. In descending precedence use explicit CLI arguments, stack-local `.docker-kit.yaml`, tracked Compose `x-docker-kit`, host `/etc/docker-kit.yaml` and built-in defaults. Keep `.env` for Compose. Keep local YAML out of Git by default and include both local files in ordinary stack backups.

Track provenance through overrides, deletion of inherited entries, resets to defaults, collection clearing and withdrawal of individual waivers. Keep recipe waivers in the extension and deployment waivers local. Default automated acknowledgement to local scope. Target exceptions precisely, including justified health check exceptions. Waivers must never bypass operational checks. Review versioning, selectors, interpolation, secrets, setup, scripts, storage, monitoring and editing together before settling syntax.

## F · Runtime evidence

Expand inspection and drift coverage for active and manually deployed profiles. Protect local builds, storage and cleanup candidates. Keep missing evidence distinct from observed deviations and retain immediate reporting in manual lint.

## G · Engine and network lifecycle

Extend managed Engine provisioning, adoption, repair and removal while preserving independently managed installations and separating bridge ownership. Review existing managed package removal before broadening its scope. Preserve workload data. Reuse recorded profiles, default ordinary hosts to regular and recommend networkless on Proxmox VE with deliberate confirmation for regular. Avoid surprise restarts, network recreation or readdressing.

Plan persistent shared bridge allocation with drift checks. Reuse suitable networks, including Netkeeper deployments. Prefer `172.23.10.0/24`, with conflict-aware /24 fallback only within `172.16.0.0/12`, MTU 1500 and managed IPv6 off. Plan bounded `json-file` logging at 20m × 5 for new containers. Check [current Engine behavior](../engine.md) before planning migrations. Profile transitions, broader package migrations and derivative coverage need separate evidence.

## H · Backup and restoration

Implement after metadata review. Preserve [current safety checks](../backup-restore.md) while replacing global storage choices with deliberate per-path policy.

### Stack policy

```yaml
backup:
  mode: cold
```

Allow `hot` as the other stack-wide mode. Plan explicit per-run overrides.

```sh
docker-backup nextcloud --cold
docker-backup caddy --hot
```

Cold remains the default. Stop and resume only the originally running containers by ID. Hot performs no container lifecycle operations. Require opt-in and warn about concurrent writes and inconsistent application data. Retain inventory, storage, size, capacity and archive integrity checks in both modes. Never switch automatically or mix modes within a stack.

### Optional setup

Plan `docker-backup setup` and `docker-backup setup nextcloud`. Discover deployments and storage, show existing choices and recommend a mode. Ask about inclusion, external dependencies, destinations and size limits. Offer to save decisions in local `.docker-kit.yaml` while preserving existing settings. On rerun reconcile new or changed storage. Keep simple self-contained stacks usable without setup.

| Storage | Intended decision |
|---|---|
| Ordinary stack files and directories | Include |
| Internal symlinks | Preserve |
| External application-data symlink | Explicitly preserve or dereference each target |
| Nested filesystem or bind mount | Explicitly include or exclude each boundary, even within an included mount |
| Direct external Compose bind | Exclude and require acknowledgement |
| Missing required mount | Block the operation |
| Materially changed approved target | Reevaluate approval |

Interactive backups may ask and offer to persist choices. Unattended runs must refuse unresolved mandatory decisions. Group incidental application links to avoid unnecessary prompts without implicitly following external targets.

### Portable recovery

Keep tar.gz archives manually recoverable without Docker Kit. Add a JSON manifest with SHA-256 integrity evidence, mode, storage decisions, original link and mount relationships, exclusions and acknowledged drift. Verify transfers at the receiver. Store dereferenced targets and included mounts as ordinary data so a basic restore can place them in regular stack-local directories.

Offer verified recovery to local, original external or alternative external locations and recreation of approved links. Plan extraction so large external datasets need no full local staging copy. Require excluded dependencies before startup and guard against empty fallback directories. Never blindly write through links, overwrite external datasets, create filesystems, partition disks or change fstab. Retention, replacement restore and exact image recovery need separate design.

## Monitoring and upgrades

**I** extends notification-only monitoring with one-shot evidence, version classes and proven build dependencies. Keep independent operator cron schedules for minute health checks and six-hour discovery with twelve-hour cache freshness. Plan configurable drift checks every 15 minutes with a 30-minute grace period, one alert per persistent condition, reset on meaningful intended changes and recovery notices. Keep credentials private and leave maintenance windows to Kuma.

Any subsequent upgrade tool needs separate approval. Start with mutable-tag pulls, then review pinned edits, custom builds and versioned Dockerfiles. Preserve variants and verify platforms, supported migration paths and actual application inputs. For Nextcloud, copy the versioned Dockerfile, update the new base and corresponding Compose references, preserve all previous files and refuse collisions. Require a reviewed diff, fresh inputs, cold backup and application verification. Retain the original image identity and prove recovery even after a tag moves. Rehearse recovery after data migrations. Reverting an image alone can corrupt migrated data. Keep cleanup separate and avoid automatic rollback or unattended upgrades.

## Setup and reconciliation

**J** introduces explicit initial setup, local values, reviewed reconciliation and checks against actual stack state. Keep hand-authored stacks valid. Test native initialization behavior on disposable mounts before relying on it. Never automatically run unreviewed extension commands.

**K** may add bounded sanitized export and narrowly authorized waiver edits with a snippet fallback. Avoid a general configuration writer or embedded AI dependency.
