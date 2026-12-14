# Milestone 6 toolkit review

Manual testing starts from `main` on the validated Debian 13 amd64 configuration. The five commands remain separately usable, and stacks continue to run through native Compose. A checkout can install every command with `sudo ./install.sh --tools-only` before running the Docker host installer.

## Command boundaries

Keep `docker-restore` as a separate command. Backup takes a live stack name, stops and resumes its containers, and produces a local archive that can be uploaded. Restore takes an archive path, validates and extracts it into staging, and publishes it at a new stack directory. The restore executable can travel to a recovery host on its own. Existing scripts and runbooks can continue to invoke either command directly. [Backup and restore guide](backup-restore.md)

The toolkit installer now uses one command list and one installation path for a checkout or a streamed archive. Within the monitor, the deployed Docker image, OCI index, and registry image config use the same platform normalization. Its update cache, health expectations, and SMTP delivery records use one atomic write routine that publishes after the writer succeeds.

Bash and native system tools remain sufficient for lifecycle orchestration. Keep Python where backup needs filesystem traversal and restore needs strict archive validation and extraction. Release discovery and SMTP carry opt-in Skopeo and msmtp dependencies. Evaluate a source-preserving editor against the actual Compose and Dockerfile inputs before choosing dependencies for the upgrade command.

## Before an upgrade command changes a stack

| Priority | Finding | Acceptance to establish |
| --- | --- | --- |
| Required for rollback | A backup contains stack files and data. Restoring uses the image references in Compose and the images available locally. A mutable tag can have moved, and a local build may exist only on the original host. | Record the pre-upgrade deployed project, local image IDs, platform manifests or digests, and backup location. Retain the exact rollback image and prove the restored service uses it after the tag moves. Keep cleanup outside the upgrade transaction. [Restore behavior](backup-restore.md#restore-into-a-new-stack-directory) · [Cleanup protection](cleanup.md#what-survives-cleanup) |
| Required for rollback | Restore publishes into a fresh destination. Recovery over an existing stack needs an explicit swap or a separate recovery host. Backup and restore already share a filesystem lock. | Rehearse a failed deployment after a data migration. Preserve the live tree, backup and original image, and verify recovery without assuming a tag change can reverse the migration. Plan lock ownership before invoking backup or restore from the upgrader. [Backup recovery](backup-restore.md#recover-from-a-failed-backup) |
| Required before Nextcloud source edits | The repository contains illustrative Nextcloud examples. The actual Compose files, versioned Dockerfiles, and external mount layout have yet to be reviewed. | Obtain the real inputs and test a dry-run diff that preserves formatting, comments, and every previous Dockerfile. Verify the supported version sequence and capture the paths that must be backed up. [Nextcloud acceptance case](upgrade.md#nextcloud-acceptance-use-case) |
| Installed command updates | Rerunning the bootstrap refreshes known copies and preserves local edits and conflicts. It also updates the managed `docker-host` checksum. | Refresh on a disposable Debian 13 VM replaced commands from the previous bootstrap and recovered from a simulated interruption between executable replacement and checksum update. Docker's service invocation, configuration, package versions, and the running probe container stayed the same. [Installer behavior](host.md#install-on-debian-13) |

The Debian 13 amd64 regular profile is the smoke-test baseline. The earlier Proxmox VE, X11, Wayland, and takeover results apply to the configurations in the [host acceptance notes](host.md#acceptance). Retention, replacement restore, and wider architecture and derivative coverage remain open.

## Verification

Milestone 6 passed on a disposable Debian 13 amd64 VM with Docker Engine 29.10.2, Compose 5.8.1, and Buildx 0.39.1. The VM covered the checkout and streamed bootstrap, a fresh regular host install and doctor, cleanup protection, local backup and restore, real Kuma and cron, registry cache and platform selection, and TLS SMTP with version suggestions.

The bootstrap suite starts from a clean VM and uses a local archive for the streamed route. It verifies that both routes install the same commands before Docker is configured, reuse installed copies, and reject a conflicting command. Local fixtures checked that a failed state writer preserves the previous file and that platform matching treats baseline amd64 and arm64 variants consistently. Bash syntax, ShellCheck, and changed documentation links passed. The earlier [two-VM SSH backup results](backup-restore.md#remote-transfer-acceptance) cover remote transfer.
