# Development roadmap

Future steps need separate authorization. Keep them separate from the current foundation. For current behavior see the [operator guides](../../README.md) and [architecture](architecture.md).

## Current foundation

[Stack preferences](../../standards/settings.md), effective settings preview, discovery exclusions and local waiver management shipped in r15. Extend the shared schema only when its consumer is approved. Preserve provenance and typed inheritance across host defaults, recipe and `.docker-kit/config.yaml`. Optional health checks can be waived. Runtime failures and operational requirements cannot.

**J** shipped ahead of the other planned work in r17. [Setup](../setup.md) prepares local values, system identities, files and storage from the [recipe schema](../../standards/setup.md). Keep manual preparation valid. Mask classified inputs by default across consumers. Use native Compose for initialization and deployment. Neither prior setup nor storage availability determines what a backup includes.

## H · Backup and restoration

H shipped ahead of F and G in r19. The included portion of F covers actual image IDs and replicas, advisory drift, optional last-observed evidence and live storage rechecks for [backup and recovery](../backup-restore.md). Share accounts, directories and files across preparation, inspection and backup. Keep operational identity checks independent of advisory drift, completion history and lint preferences.

r20 consolidates recovery-point integrity and management in `docker-backup list`. Keep `docker-restore` a deliberate single-manifest operation. Preserve conflicting local tags and original source, validate exact images with native Compose and leave startup manual. Shared interactive reviews show proposed settings and on-demand estimates. Use the actual operator cron file as the sole source of start expectations, separately from outcomes and integrity evidence.

### Stack policy

Use explicit enrollment, cold by default, with persistent whole-stack hot opt-in and a per-run `--cold` override. Keep direct external binds outside the archive. Preserve links and empty mountpoints unless specifically materialized. Use private staging, owned filesystem or SSH destinations, portable tar.gz and versioned JSON pairs, exact deployed images, guarded restore, verification and sequential retention. Keep [manual recovery](../backup-restore.md#manual-and-legacy-recovery) possible without Docker Kit. Preserve [v1 formats](../../standards/backup.md#portable-repository) and unknown optional metadata. Extend incompatible formats under new schema identifiers only. Verify representative restores before retiring existing backup routines. Qualify production-scale timing, SMB and MooseFS on the intended storage. Leave bulk restore, exclusion patterns, alternate transports, retries, automatic repair and execution histories deferred.

## F · Runtime evidence

F shipped in r22. Compare locally available and deployed image identities, including rebuilt images, without pulling or building. Report deployment considerations separately from drift. Keep native dry-run for controlled experiments only. Preserve independent profile, replica, health, port and namespace evidence. Revalidate cleanup inputs at the point of use.

Require live bind agreement for cold and hot backups. Preserve exact original container recovery and protect mandatory stack capacity. Always attempt exact image preservation, report incomplete coverage separately and retain the last complete deployment. Validate remote storage on each intended installation. No persistent drift baseline or deployment wrapper is required.

## G · Engine and network lifecycle

r23 guards the whole Engine before interruption, verifies destructive package transactions, checks local listeners passively and consolidates host outages. Keep those checks independent of standards exceptions and package ownership separate from utility installation.

Extend managed Engine provisioning, adoption, repair and removal while preserving independently managed installations and separating bridge ownership. Review existing managed package removal before broadening its scope. Preserve workload data. Reuse recorded profiles, default ordinary hosts to regular and recommend networkless on Proxmox VE with deliberate confirmation for regular. Avoid surprise restarts, network recreation or readdressing.

Plan persistent shared bridge allocation with drift checks. Reuse suitable networks, including Netkeeper deployments. Prefer `172.23.10.0/24`, with conflict-aware /24 fallback only within `172.16.0.0/12`, MTU 1500 and managed IPv6 off. Plan bounded `json-file` logging at 20m × 5 for new containers. Check [current Engine behavior](../engine.md) before planning migrations. Profile transitions, broader package migrations and derivative coverage need separate evidence.

## Monitoring and upgrades

**I** extends notification-only monitoring with one-shot evidence, version classes and proven build dependencies. Keep independent operator cron schedules for minute health checks and six-hour discovery with twelve-hour cache freshness. Plan configurable drift checks every 15 minutes with a 30-minute grace period, one alert per persistent condition, reset on meaningful intended changes and recovery notices. Keep credentials private and leave maintenance windows to Kuma.

Any subsequent upgrade tool needs separate approval. Start with mutable-tag pulls, then review pinned edits, custom builds and versioned Dockerfiles. Preserve variants and verify platforms, supported migration paths and actual application inputs. For Nextcloud, copy the versioned Dockerfile, update the new base and corresponding Compose references, preserve all previous files and refuse collisions. Require a reviewed diff, fresh inputs, cold backup and application verification. Retain the original image identity and prove recovery even after a tag moves. Rehearse recovery after data migrations. Reverting an image alone can corrupt migrated data. Keep cleanup separate and avoid automatic rollback or unattended upgrades.

## Optional agent context

**K** may add bounded export with explicit scope and disclosure review. Avoid a general configuration writer or embedded AI dependency.
