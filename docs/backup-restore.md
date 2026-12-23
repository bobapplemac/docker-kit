# Backup and restore

**Keep your existing backup routine until you have recovered real data and checked it with the application.** Start with a trusted stack, dedicated storage and an independent recovery host. Docker Kit makes ordinary gzip-compressed tar archives. A [versioned sidecar](../standards/backup.md#portable-repository) describes the files, storage decisions and deployed images. No Docker Kit service, backup database or original host is needed to read the archive.

## First backup

Use root on Debian 13 with a local Engine. Check the [r19 upgrade notes](host.md#migrate-earlier-installations) first. Install GNU tar, pigz and acl through the standard installer. Use Linux 6.8 or later for unique mount identity. Run commands on the intended host in the normal host namespaces. Keep independent writers, deployments, mount changes and toolkit maintenance idle.

```bash
sudo docker-kit doctor --check
sudo docker-backup setup --host
sudo docker-backup setup ledger
sudo docker-kit show ledger --config
sudo docker-backup ledger --dry-run
sudo docker-backup ledger --protect --note 'First restore drill'
sudo docker-backup status ledger
sudo docker-backup list ledger
```

1. In **SYSTEM**, choose a local directory or SSH destination. Review the exact path, filesystem, mount requirement, free-space reserve and default selection. Confirm initialization. You can add another independent destination.
2. In **STACK**, review effective settings, significant storage and estimated scope. First enrollment preselects enabled. Save records the reviewed choices in `.docker-kit/config.yaml`. A simple stack needs no other customization. Calculate is explicit and uses the same read-only size estimator as backup preflight. The summary otherwise uses the last successful size when available.
3. Verify which external datasets are covered. Run the dry run, inspect the real result on each destination and prove recovery before [scheduling](#scheduling). Neither Save nor enrollment runs a backup or schedules one.

`docker-backup setup` chooses the current stack when recognized. Use `setup .`, `setup STACK` or `setup --host` for explicit scope. A broken stack must be repaired before using its wizard. You can switch scopes. Missing host defaults do not prevent a self-contained stack. Use Enter for the displayed default, arrow keys for menus and Tab or Shift+Tab in forms. Review the path and proposed changes before saving. Preserve manual settings when a safe sparse edit cannot be established. The wizard never rewrites Compose. [Stack setup](setup.md) prepares application resources separately.

**Sensitive data travels with the archive.** This includes credentials in `.env`, Git history, private setup state, configuration, database files, application data, logs and potentially private image layers. Protect the destination, staging, recovery host and all copies. Restrict reads as well as writes. Use appropriate storage encryption and independent off-host or immutable protection. SSH protects transit. SHA-256 detects a mismatch with the manifest. Authenticate the source separately. Someone able to replace both files could change both. Keep secrets out of paths, tags, aliases, image references and notes. Review diagnostic output before sharing it.

## Destinations

Use a dedicated directory for each owning host. The path is literal, even on shared storage. Docker Kit never appends a hostname. See [settings and examples](../standards/backup.md). An ordinary local filesystem, an administrator-mounted network filesystem or a remote Linux directory via OpenSSH can be used if it supports the required operations.

- Keep path components real, administrator-controlled and protected against group or other writes. Use private directories and files. The receiver needs permission to create, hardlink, rename, sync, read back and unlink files. Test the actual filesystem. Never assume a network share enforces Unix permissions or provides durable writes.
- For a separate disk or share always specify the required mount. Use `require_mount: true` for the destination itself or the exact containing mount path. A directory on the root filesystem can remain visible when its intended mount is missing. Verify the actual server, export and mount options independently.
- For SSH, configure a trusted OpenSSH alias for the invoking root account, with pinned host keys and noninteractive authentication. Check `sudo ssh -oBatchMode=yes -oStrictHostKeyChecking=yes vault /usr/bin/python3 --version`. Use a dedicated remote account, Linux, procfs and system Python 3 (tested on Debian 13). The same small Python receiver runs over SSH from the toolkit. The remote host needs no Docker Kit, Docker or rsync. Configure ports and keys in SSH configuration. Do not enable arbitrary remote startup programs or output.
- The first setup proposes initialization for a missing or empty directory. For an unrelated or recognizable existing directory prefer a new location. Adoption requires deliberate consent. An existing owner must match both the hostname and a host-local UUID record. The marker `.docker-kit.json` and `/var/lib/docker-kit/backup-owners/` are durable ownership evidence. Protect both. A normal capture or maintenance run never initializes a missing destination.
- If the marker or owner record is lost, stop **all** potential writers. Check mount identity, backups and host ownership independently. Preserve the old evidence. Only after confirming a deliberate handover, retire the previous marker manually and review adoption in setup. Never bypass a mismatch to silence a storage warning. Recovery and read-only inventory can read trusted pairs without adopting the repository.

Use a single writer per repository. Local locks cannot coordinate other hosts, aliases to the same remote filesystem, other mount namespaces or manual edits. Avoid multiple routes to one directory. Identical configured addresses are grouped. Reserve space for other clients of shared storage.

## Capture

```bash
cd /opt/ledger
sudo docker-backup
sudo docker-backup . --cold --max-size 50G
sudo docker-backup ./status --target primary
sudo docker-backup --tag critical --tag daily --target default --target offsite
sudo docker-backup --all --cold --protect --note 'Before host upgrade'
```

The first two examples run inside the stack. A bare name selects a stack under `stack_root`. A directory path selects it directly. Prefix names colliding with subcommands with `./` when selecting a local directory. With no arguments the current stack must be enrolled. Outside a recognized stack the command prints help. An explicit selection permits a one-off capture even without enrollment. `--all` selects enrolled, discovered stacks. Repeated tags form a union, processed once each in alphabetical order. Trusted `ignore` excludes automatic selections. An empty all selection succeeds. An entirely unmatched tag selection errors, and unmatched tags are reported.

One or more `--target` arguments replace the normal selection. `default` expands to all marked defaults and can be combined with names. `all` stands alone. Non-default destinations participate in ordinary maintenance and listing. Names are evaluated in each stack's effective settings. A policy override can point the same name at a different address. Review the printed locations. An unknown or empty selection cannot authorize downtime.

### Scope and safety

The archive root is the single stack directory, including hidden files, caches and `.git`. Docker Kit inventories paths explicitly with no automatic tar recursion. It recognizes same-device binds, file mounts and nested boundaries. No general exclusion patterns apply.

| Item | Default | Deliberate alternative |
|---|---|---|
| Ordinary files and directories | Include contents, preserve hardlinks | None |
| Symlink, including a link to a mount | Keep the original link | Materialize the whole selected external target with `backup: contents` |
| Direct mount below the stack | Empty directory or file placeholder | Materialize contents at that boundary |
| Direct bind outside the stack | Warn and omit external data | Arrange independent coverage or deliberately redesign the bind |
| Named, inherited or anonymous volume | Refuse unsupported persistent storage | Review and migrate separately |

Never fabricate a canary. A placeholder that would stand in for a known canary is omitted. A retained link can point outside the archive or be broken on the new host. Including a link authorizes its entire target even when only one descendant is bound. Further links and mounts keep their own policies. Incompatible types, overlapping roots, undiscoverable boundaries or missing required resources prevent capture. The command never prepares missing application paths. An excluded source can still be essential for safe startup.

**Cold** is the default for the entire stack. Docker Kit compares saved Compose inputs with the current deployment. Pre-existing ordinary drift warns and proceeds, including under cron. Inspect `docker-kit lint STACK -v` for details. Missing mandatory evidence, changed bind sources or access, unrecognized containers, unsupported storage and ambiguous project identity block the operation. Allow one-off and auto-remove tasks to finish first. No waiver or prior setup record authorizes recovery.

Before downtime Docker Kit checks target ownership, write access, capacity, mount evidence, deployment inputs and the included size. It saves missing deployed image IDs to each viable destination. If none remain viable the stack stays up. Cold capture stops only the original running container IDs. It checks membership and storage again after stop and immediately before **each** start. Only stopped originals are eligible. Recovery runs after errors and handled interruptions too. It runs before final archive verification and distribution. Never use `compose down` as a substitute for this sequence.

If recovery is withheld, check `docker compose ps --all`, original IDs, bind destinations, `findmnt -T` for each required source, link targets, nested mounts and canaries. Establish why identities changed and restore the intended storage first. Check the original error even when recovery succeeded. If the process was killed or the host lost power, inspect actual state before doing anything else. Only resume services after a fresh manual review. There is no unattended restart fallback.

**Hot** requires `backup.mode: hot` in effective settings. It never stops containers. Expect concurrent writes, missing newly created files and potentially inconsistent application or database state. Only narrow tar change indications are tolerated. Read errors and missing inventory members can still fail a run. Choose `--cold` to force a cold run. Docker Kit never switches modes automatically. Neither mode quiesces external writers or guarantees database recovery. Use application-specific dumps or snapshots independently when needed.

### Size and capacity

The default 5 GiB per-stack authorization counts estimated uncompressed included file data, counting hardlinks once. Review the largest contributors on excess. A terminal can authorize the estimate plus 5% shutdown headroom with explicit consent. Otherwise set an adequate bounded `--max-size` or change the policy. An explicit CLI bound is a ceiling. Normal database checkpoint changes within authorization are allowed. Exceeding the limit after stopping triggers guarded recovery. This is **an estimate and capture check, never a live disk quota**.

Image archives use separate capacity estimates. Staging defaults to a private invocation directory under `/var/tmp/docker-backup`. One missing image is staged at a time. Plan for the larger of that image or the stack, metadata, destination copies and reserves. Staging and each destination default to 2 GiB free after writes. On shared filesystems the strictest applicable reserve applies. Explicitly shared local staging and destination roots require ownership checks. Avoid other overlaps. Check quotas, free inodes, simultaneous clients and actual free space. Docker Kit never prunes automatically for space.

`--dry-run` inspects without creating directories, probing writes, exporting images, transferring archive contents or changing containers and status. It cannot prove a later write, compression ratio, checkpoint size or recovery. Unexpected changes can still cause a refusal. Actual publication uses a private file, checks length and SHA-256, refuses collisions and commits the JSON last. Successful destinations keep their independently usable copies. A retry creates a fresh point. Review interrupted or unrecognized artifacts manually. If staging cleanup cannot prove ownership, inspect the recorded directory and receipt before retrying.

## Images and history

Capture uses the immutable image ID of every observed stack container, including stopped containers, jobs and replicas. Transient Compose run containers provide no image history. Nothing is pulled or built. Multiple replicas can require different images. Each destination keeps one tag-free, load-compatible archive per ID. Existing pairs receive structural and verification-state checks. Use `verify` for a new full checksum. No currently required image may be omitted from a successful backup.

If the Engine confirms an empty deployment, the command warns and saves files. It looks for a [monitor observation](monitor.md#backup-health) and then a confirmed image-bearing point. Repeated filesystem captures do not make old evidence current. Exact local images and usable prior copies can supplement missing libraries. Missing historical bytes warn. Unavailable Engine inventory is a different condition and prevents capture.

## Status, inventory and maintenance

```bash
sudo docker-backup status --json
sudo docker-backup list --images --target offsite --json
sudo docker-restore list ledger
sudo docker-backup verify ledger --dry-run
sudo docker-backup verify --older-than 30d
sudo docker-backup prune --dry-run --gc
sudo docker-backup prune --gc
sudo docker-backup gc --target primary --dry-run
```

- `status` reads the latest **local** attempts, warnings, times, previous successes and sizes under `/var/lib/docker-kit/backup/`. A dead process or changed boot distinguishes an interrupted run from an active one. Losing this state loses observations. It cannot transfer ownership or change retention. The command's exit status describes the query. Inspect individual results.
- `list` reads actual configured repositories. It prints notes, protection and copyable restore commands. `--images` derives historical references and point counts from retained manifests. `docker-restore list` is the same operation. Use `--json` for exact bytes and machine-readable fields. Neither report locks out writers. Recheck after concurrent work.
- `verify` reads selected archives and referenced images and recalculates SHA-256. A repository-wide run includes unreferenced images. Age applies independently to each file. Unverified, failed and interrupted checks remain due. Initial verified publication counts. A dry verification reads data without recording a result. Interrupted verification preserves prior successes and known failures. Check damage and recover from a trusted copy before reverifying. Ordinary listing, prune and GC do no full content rehash.
- `prune` uses the [current retention policy](../standards/backup.md#retention) of each eligible stack on each destination. **This deletes expired stack pairs.** Review the preview first. To protect a point, use `--protect` during backup or, with writers idle, set `protected` to JSON `true` in that destination's stack manifest. You can change `note` independently. Preserve the file's owner, private permissions and all other fields. Do not edit evidence to make a failed check pass.
- Missing, disabled, ignored, reconfigured, unreadable and invalid stacks keep their data. Review orphan counts and space. A failed pair freezes the affected series, including every stack referencing a failed image. There is no automatic retirement of orphans.
- `gc` immediately deletes positively identified, unreferenced image pairs. **No grace period.** Even a scoped `prune ledger --gc` runs repository-wide GC on selected targets. Protected and orphaned points still count. Combined preview considers projected removals. A real run rereads inventory under the same lock. Ambiguous, incomplete or unsupported inventory blocks GC there. Preserve unknown files and interrupted pairs for manual inspection. Do not run cleanup commands against a repository.

Only one backup and one verification can run at a time. Those two can overlap. Setup, restore, prune and GC require exclusive access. Collision returns promptly. Review the active command and arrange a later run. No worker, automatic retry or distributed lock is involved.

## Scheduling

Run `sudo docker-backup setup --cron` to review `/etc/cron.d/docker-kit-backup`. The wizard offers Debian cron installation if needed. Enable jobs independently, customize local times, generate commented examples only or skip. The following example enables all three jobs.

```cron
SHELL=/bin/bash
PATH=/usr/local/bin:/usr/local/sbin:/usr/bin:/usr/sbin:/bin

0 2 * * * root docker-backup --all
0 6 * * * root docker-backup prune --gc
0 9 * * 0 root docker-backup verify --older-than 30d
```

Existing schedules default to Keep. Replacement requires a reviewed diff and saves the old file separately under `/var/backups/docker-kit/`. There is no automatic merge. Space jobs for your slowest measured run and review cron logs. Monitor freshness thresholds are independent of the schedule. The [monitor](monitor.md#backup-health) owns notifications. Plan maintenance windows in Kuma. Review and disable scheduled jobs before toolkit removal.

## Restore one recovery point

Choose a trusted **stack JSON manifest**. Keep its named tarball beside it. The image library belongs at the repository root, or in a sibling `images/` directory beside a portable pair. For SSH use an absolute remote path. There is no requirement to configure or own the source as a backup destination.

```bash
point=/mnt/backups/host/stacks/ledger/ledger-20261223-070000Z.json
sudo docker-restore "$point" /opt/ledger-test --dry-run
sudo docker-restore "$point" /opt/ledger-test --dry-run --verify --offline
sudo docker-restore "$point" /opt/ledger-test --offline
sudo docker-restore vault:/srv/backups/host/stacks/ledger/ledger-20261223-070000Z.json --dry-run
```

1. Inspect paths, origin, date, capture mode, notes, storage needs, evidence and available space. With no destination argument the original path must match the configured stack root and stack identity. Otherwise supply a new directory with a trusted existing parent. **Any existing stack destination, even an empty directory or dangling symlink, is refused.** Use dedicated paths. Protected host trees and hidden components are refused.
2. Make a decision for every materialized link or nested mount. `--local` restores contents as ordinary stack-local data. Use repeatable `--map ./data=/mnt/new/ledger` for selected datasets and `--local` for any remainder. Redirected storage must be new or an independently verified empty dedicated directory mount. A mapped link is recreated. A mapped direct mount needs manual mounting afterward. No mounts are provisioned. Overlapping targets and cross-mount hardlinks are refused. Link-only and placeholder records need their original data separately.
3. Lightweight preview checks structure and feasibility. `--dry-run --verify` additionally streams and validates archive contents where available. Neither mode loads, pulls or retags images. Allow sufficient space for filesystem overhead, a compressed image under `/var/tmp`, Engine layers and any separate containerd storage. A size estimate cannot prove that the destination supports every attribute.
4. Review the image plan. Confirm `Proceed with restoration? [y/N]`. Unattended recovery requires `-y` or `--yes`. This accepts the plan without bypassing checks. Docker Kit validates the stack archive before writes and rechecks it during streaming extraction. The two reads also apply to SSH. No local expanded copy is needed for a mapped dataset.
5. Verify data, credentials, ownership, external dependencies, image choices, profiles and project identity after restoration. The read-only postcheck is advisory. Run `docker-kit setup --check` in the restored directory before considering reconciliation. Prior preparation state and private inputs are preserved. **No containers are launched.** A relocated copy can still refer to the original Docker project, ports and external paths. Use a separate host for drills.

### Image recovery and tags

By default restore prefers the exact local ID, a verified tag-free library archive, then an explicitly recorded registry digest. Any pull must match platform and ID. Review the printed network plan. Private registry access may require separately preparing the exact image. `--offline` disables registry access. `--no-images` requests files only without Engine operations. A damaged library pair is reported even if an alternative succeeds. Restore never repairs the repository.

Review both running and stopped consumers when a recorded tag already names a different image. Missing unambiguous tags are restored. Matching tags are retained. Isolation keeps conflicting tags where they are. The interactive choices include replacement and cancellation. `--yes` defaults to isolation. **Only authorize `--replace-tags` when future deployments may safely change.** Each displaced image is saved under a unique local rescue tag first. No tag change restarts an existing container. Keep other image writers idle until verification finishes.

When necessary, `.docker-kit/restore.yaml` pins recovered images separately. Keep all original files in order and append this file last. An existing recovery file is never overwritten. When the recovery report allows it, run the reviewed native command yourself. An example for a stack with both an original override and a generated pin file follows.

```bash
docker compose -f compose.yaml -f compose.override.yaml -f .docker-kit/restore.yaml config --quiet
docker compose -f compose.yaml -f compose.override.yaml -f .docker-kit/restore.yaml up -d --pull never --no-build
```

Use only the files that apply. Later ordinary deployments can select different images. Reconcile mixed-version replicas of one service manually. Every recorded artifact is considered, with no majority selection or service splitting. Historical evidence, drift and never-deployed services cannot establish exact service reproducibility.

### Failed or interrupted restore

Check `.docker-kit/restore-incomplete.json`, withheld `.incomplete` inputs, all external targets and the reported images, rescue tags and paths. The marker identifies the manifest and deployment filenames. Originals are published after image recovery, overrides before the primary, marker last to be removed. Setup and backup refuse an unfinished restore. Lint and monitor report it even without a visible Compose file. These safeguards cannot stop an independent Docker operator.

**Do not deploy or simply delete the marker.** Preserve the partial data. Check storage identity, integrity, free space, capabilities and the intended image and tag plan. Inspect actual state after interruption, including after the primary became visible. Resolve the cause and use fresh authorized destinations for a new recovery. No automatic rollback, deletion, overwrite or resume occurs.

Missing content, invalid members and failed links stop recovery. Numeric UID/GID, modes and POSIX access and default ACLs are required where applicable. Use `--allow-metadata-loss` only after accepting the risk of genuine unsupported capabilities. It cannot waive I/O or structural failures. Inspect warnings about modification times and `user.*` attributes. Do not rely on portable replay of capabilities, other privileged attributes, security labels or platform-specific metadata.

## Manual and legacy recovery

r19 starts a new format. Preserve any older `.tar.gz` and `.sha256` together, separately from managed destinations. Docker Kit never automatically migrates, prunes or repairs legacy files. For a legacy checksum review the sidecar and filenames first, then run `sha256sum --check ARCHIVE.tar.gz.sha256` from the appropriate directory when it contains a conventional checksum line. Compare the digest manually if its format differs. Check old archive layouts and any external datasets independently. Do not assume old archives contain images, ACLs or all required application data.

For a **trusted** v1 pair, compare the byte count and SHA-256 with `archive.size` and `archive.sha256`. Review unexpected links, types, owners and names before extraction. Work on an isolated recovery system with no existing files, mounts or workloads under the destination. Never point tar directly at an operating installation. For example, after verifying origin and selecting the correct archive by hand, run the following as root.

```bash
set -eu
umask 077
archive=ledger-20261223-070000Z.tar.gz
manifest=ledger-20261223-070000Z.json
test "$(stat -c %s -- "$archive")" = "$(jq -er .archive.size "$manifest")"
test "$(sha256sum < "$archive" | cut -d' ' -f1)" = "$(jq -er .archive.sha256 "$manifest")"
tar --numeric-owner -tvzf "$archive"
```

After review, GNU tar can extract a trusted archive into a new private directory. For legacy archives only metadata recorded at creation can be recovered.

```bash
destination=$(mktemp -d /var/tmp/ledger-recovery.XXXXXXXX)
tar --extract --gzip --file="$archive" --directory="$destination" \
    --numeric-owner --same-owner --same-permissions --acls --xattrs --xattrs-include='user.*'
printf '%s\n' "$destination"
```

Verify numeric identities, ACLs, links, mounts and application data before placing anything into service. Selected external contents appear under their logical stack paths. Manually rebuild the intended storage layout. For an independently trusted and verified image pair, `docker image load --input FILE.tar.gz` on an isolated recovery Engine accepts gzip. Check the full image ID and platform and reconcile original tags using the stack manifest. Never load unknown images onto a shared host.

## Exit status

| Code | Meaning |
|---|---|
| 0 | Success, possibly with advisory warnings |
| 1 | Operational error |
| 2 | Invalid invocation or configuration |
| 3 | Partial success across items or destinations |
| 4 | Conflicting operation in progress |
| 5 | Safety or prerequisite refusal |
| 129, 130, 143 | Hangup, interrupt, termination |

A handled interrupt or lock failure takes precedence. A mixture of successful and failed operations or an existing partial result reports 3. Among other all-failed results the priority is 5, 2, then 1. Inspect individual outcomes and recovery messages, including failures omitted from a subsequent target selection.
