# Backup and restore

**Keep your existing backup routine until you have recovered real data and checked it with the application.** Start with a trusted stack, dedicated storage and an independent recovery host. Docker Kit makes ordinary gzip-compressed tar archives. A [versioned sidecar](../standards/backup.md#portable-repository) describes the files, storage decisions and deployed images. No Docker Kit service, backup database or original host is needed to read the archive.

## First backup

Use root on Debian 13 with a local Engine. Check the [upgrade notes](host.md#migrate-earlier-installations) first. Install GNU tar, pigz, acl and python3-croniter through the standard installer. Use Linux 6.8 or later for unique mount identity. Run commands on the intended host in the normal host namespaces. Keep independent writers, deployments, mount changes and toolkit maintenance idle.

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

1. In **SYSTEM**, choose a local directory or SSH destination. Review the exact path, filesystem, mount requirement, free-space reserve and default selection. Confirm initialization of each destination. The wizard collects decisions before making changes. Recheck earlier destinations if a later initialization fails.
2. In **STACK**, review effective settings and significant storage. First enrollment is proposed automatically. For a simple stack with an initialized default destination, press Enter to save. The wizard records only reviewed differences in `.docker-kit/config.yaml`. Unenrollment keeps all recovery points. Explicit stack commands and cron jobs naming that stack still work.
3. Review links, nested mounts and excluded binds. Enrollment can propose `backup: symlink` or `backup: mountpoint` alone. **Contents** copies a dataset. It can also require a separate, explicit decision to declare shared setup properties. Verify the proposed target and mount against real storage. Decline if the source cannot be established.
4. Choose **Estimate size** for a read-only inventory using the proposed settings, including unsaved changes. Review file bytes, limits, staging, missing images, per-destination space and reserves. **V** shows the largest contributors. Estimates are reused until settings change or you recalculate. Missing evidence can leave a partial estimate. No archive, write probe, image export, container stop or settings write is needed. Actual backup checks everything again.
5. Inspect a dry run and real results for every destination, then prove recovery before [scheduling](#scheduling). Saving backup settings never launches a capture. Cron configuration is a separate, explicitly confirmed action.

`docker-backup setup` chooses the current stack when recognized. Use `setup .`, `setup STACK` or `setup --host` for explicit scope. Exit and reopen to switch between host and stack. A broken stack needs repair first. A self-contained stack can work without host defaults. Use Enter for the displayed default, arrows for menus and **V** for inherited settings, ordinary local binds and detailed evidence. Check the proposed changes separately. The wizard never rewrites Compose. Edit settings manually when a safe sparse edit cannot be established. [Stack setup](setup.md) prepares application resources separately.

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

Before downtime Docker Kit checks target ownership, write access, capacity, deployment inputs and included size. If no destination remains eligible the stack stays up. Every applicable running bind must pass [live identity checks](checks.md#live-bind-identity) against the host. Replacing a bound file with an editor's atomic save may leave the old file live. Reconcile this before backup, even for read-only and excluded data.

Cold capture stops only the original running IDs. It requires stable Linux containers with bounded stop grace (up to 240 seconds) and identifiable running owners for shared network, PID and IPC namespaces within the stack. It stops consumers first and resumes owners first. It checks membership and storage again after stop and immediately before **each** start. Only stopped originals are eligible. Recovery also runs after errors and handled interruptions, before final archive verification and distribution. Never use `compose down` as a substitute.

A container may still restart by its original ID when its image is no longer independently inspectable. Docker Kit relies on the existing Engine container and filesystem. A saved image cannot establish restart eligibility. There is no guarantee against later Engine, application or storage failures.

If recovery is withheld, check `docker compose ps --all`, original IDs, bind destinations, `findmnt -T` for each required source, link targets, nested mounts and canaries. Establish why identities changed and restore the intended storage first. Check the original error even when recovery succeeded. If the process was killed or the host lost power, inspect actual state before doing anything else. Only resume services after a fresh manual review. There is no unattended restart fallback.

**Hot** requires `backup.mode: hot` in effective settings. It never stops containers. Expect concurrent writes, missing newly created files and potentially inconsistent application or database state. Only narrow tar change indications are tolerated. Read errors and missing inventory members can still fail a run. Choose `--cold` to force a cold run. Docker Kit never switches modes automatically. Neither mode quiesces external writers or guarantees database recovery. Use application-specific dumps or snapshots independently when needed. Docker Kit checks live objects before and after the hot capture. A mismatch or missing mandatory evidence prevents publication.

### Size and capacity

The default 5 GiB per-stack authorization counts estimated uncompressed included file data, counting hardlinks once. Review the largest contributors on excess. A terminal can authorize the estimate plus 5% shutdown headroom with explicit consent. Otherwise set an adequate bounded `--max-size` or change the policy. An explicit CLI bound is a ceiling. Normal database checkpoint changes within authorization are allowed. Exceeding the limit after stopping triggers guarded recovery. This is **an estimate and capture check, never a live disk quota**.

Plan for the staged stack **plus** at most one staged image, destination copies, manifests and reserves. The stack has priority. Docker Kit reserves its space on each viable target before making optional image writes and bounds image compression by available staging headroom. Staging defaults to a private invocation directory under `/var/tmp/docker-backup`. Staging and each destination default to 2 GiB free after writes. The strictest applicable reserve applies on shared filesystems. Explicitly shared local staging and destination roots require ownership checks. Avoid other overlaps. Check quotas, free inodes, simultaneous clients and actual free space. Docker Kit never prunes automatically for space.

`--dry-run` inspects without creating directories, probing writes, exporting images, transferring archive contents or changing containers and status. It cannot prove a later write, compression ratio, checkpoint size or recovery. Unexpected changes can still cause a refusal. Actual publication uses a private file, checks length and SHA-256, refuses collisions and commits the JSON last. Successful destinations keep their independently usable copies. A retry creates a fresh point. Review interrupted or unrecognized artifacts manually. If staging cleanup cannot prove ownership, inspect the recorded directory and receipt before retrying.

## Images and history

**Save the files even if an image cannot be saved.** After safe capture and recovery, Docker Kit attempts to preserve the exact deployed images of all observed service containers, including stopped members, jobs, profiles and replicas. Transient Compose run containers provide no image history. Mixed IDs may require manual reconciliation. Capture never pulls, builds, loads or retags images.

Each destination keeps one tag-free archive per immutable ID. Existing pairs must pass structural, identity and verification-state checks. A compatible copy at another **selected** destination can supply missing bytes. Transfers check the full checksum, length, archive structure, identity and applicable platform evidence. Otherwise Docker Kit attempts local export by exact ID. Use `verify` to refresh retained checksum evidence.

| Result at one destination | What to do |
|---|---|
| Verified stack, complete image coverage | Test an offline restore and check application data. |
| Verified stack, incomplete deployed images (exit 3) | Keep the point. Inspect `docker-backup list STACK -v` for the affected IDs. Preserve any surviving copies, resolve capacity, availability or transfer issues and make a new backup. |
| Missing or damaged required artifact | Investigate the affected repository. Restore trusted bytes and verify them before relying on that point or pruning. |

An image with unavailable bytes remains identified when possible. An unidentifiable deployment is recorded separately. A verified stack with absent images is useful for file recovery. It cannot by itself promise an offline deployment. A later valid image can help restore an older point without rewriting what was present at capture.

If the Engine confirms an empty deployment, the command warns and saves files. It looks for a [monitor observation](monitor.md#backup-health) and then a confirmed image-bearing point. Repeated filesystem captures do not make old evidence current. Exact local images and usable prior copies can supplement missing libraries. Missing historical bytes warn. Unavailable Engine inventory is a different condition and prevents capture.

## Status, inventory and maintenance

Check `status` for the last attempt and `list` for what is currently available. In status JSON, destination attempts that preserved stack data include `data_preserved`, `last_data_success` and `image_coverage`. The stack attempt summarizes coverage by successful destination in `image_outcomes`. A partial run does not advance full success. Older results can lack these fields. Inventory exposes `image_coverage` and component evidence independently of aggregate integrity.

Use `sudo docker-backup status` for recent execution results. This is a fast local query. It does not enumerate remote archives. Use `sudo docker-backup list` to inspect actual repository contents.

| Command | Evidence |
|---|---|
| `status [STACK]` | Current enrollment plus recorded attempts, previous successes and sizes, schedules, warnings, maintenance results and destination health |
| `status -v` | Exact local timestamps with UTC offsets, invocation starts, cron expressions, grace periods and per-operation evidence |
| `status --json` | `docker-kit.status/3` with stacks, destinations, operations, invocations, schedules, discovery issues and alerts |
| `list --plain` | Static stack summaries and separate totals for archives and shared images |
| `list [STACK] --json` | `docker-kit.list/2` with destination inventory, aggregate integrity, components, limitations, provenance and exact byte counts |

Use `--target NAME` to narrow either query. Status reads local records under `/var/lib/docker-kit/backup/`. It needs no connection to a backup destination.

- **Status** describes the latest attempt. **Last success** and **Size** refer to the most recent successful file data, before compression. An interrupted or failed run can still show an earlier success. **No record** means there is no execution result in this view.
- **Targets** appears when a stack's recorded destination results differ from its latest attempt. For example, a partial backup can leave one copy successful and another failed. That mix is **Degraded**. A later successful run targeting just one destination can leave a failure elsewhere.
- **Attention required** identifies affected stacks, destinations and warnings. **Destination health** combines recorded backup and maintenance results at each location. An earlier issue can remain outstanding after a retry or skipped check. A successful query alone says nothing about recoverability.
- **Maintenance** groups the latest attempts by destination. A recovery point verification covers the selected stack archive and referenced images. An image verification checks one image. Check skipped counts and use `-v` for the selection, exact times and recorded work.
- **Schedules** shows recognized backup times for each stack. **No matching schedule** is informational. Check [backup health](monitor.md#backup-health) for how the monitor distinguishes missing starts from failures.

### Browse and manage points

```bash
sudo docker-backup list
sudo docker-backup list ledger --target primary
sudo docker-backup list --all --plain
sudo docker-backup list --images --target offsite -v
```

In a terminal choose a destination, stack and point. Use arrows, Enter and Esc. Use **V** for evidence and Page Up or Page Down for long details. **P** prints a shell-quoted restore command and exits. The browser never starts a restore. `--all` opens points directly. `--images` shows IDs, names from surviving references, size, verification and related points. Shared image bytes count once per destination. A stack filter limits this view. Use the whole destination to investigate unreferenced images. Pipes, redirected output, `--plain` and `--json` are noninteractive. Add `-v` to static output for individual records.

A point includes both the stack archive and every image marked archived at capture. **Integrity** reports the [aggregate result](../standards/backup.md#recovery-point-integrity). **Oldest verification** is the earliest of the latest successful checks on those required archives. A shared image checked at 06:25:11 can supply this time for a point created at 06:25:25. The time is shown only when all required checks are established. Use **V** or `-v` to see each component's own attempt and success times. A limited point can have intact files but lack current image evidence. Only a restore drill and application checks establish that the data works.

Use a full manifest address printed by the browser or static listing. Each change applies only to the selected destination. Image reference counts come from retained manifests.

```bash
point=/srv/backups/host01/stacks/ledger/ledger-20261223-070000Z.json
sudo docker-backup protect "$point"
sudo docker-backup note "$point" 'Before the database upgrade'
sudo docker-backup verify "$point"
```

Use `note "$point" ''` to clear a note. Notes are public metadata. Each action uses the same code from the CLI and browser. Reading the inventory and considering the choice hold no repository mutation locks. Writes require a configured, owned destination, the operation lock and fresh evidence that the reviewed files are unchanged. Refresh and review again after a refusal.

**Manual deletion is irreversible.** First remove protection deliberately with `sudo docker-backup unprotect "$point"` if appropriate. Then `sudo docker-backup delete "$point"` displays the selected point and warns when it is the last or last known-good point at this destination. Type the exact stack name. Even `--yes` cannot skip typing on a terminal. Unattended deletion requires `--yes`, including for the final point. Only this stack tarball and JSON are removed. Other copies and shared images remain. There is no wildcard, bulk or manual image deletion.

### Verify, prune and collect

```bash
sudo docker-backup verify ledger --dry-run -v
sudo docker-backup verify --older-than 30d
sudo docker-backup prune ledger --dry-run --gc -v
sudo docker-backup gc --target primary --dry-run
```

- `verify --dry-run` reads metadata and file attributes only. It estimates work and explains eligibility with `-v`. To actually check bytes, omit `--dry-run`. Verification recomputes SHA-256 and records results. A stack or point includes its referenced images. An image manifest selects just that image. A destination-wide run includes unreferenced images too. Age applies per artifact. Failed, interrupted and unverified artifacts remain due. Initial verified publication counts.
- Review failures, interruptions, skipped checks and bytes read. A failed shared image can affect many points. Use `-v` to see affected paths and expected versus observed evidence. An interrupted read retains prior success and known failure evidence. Recover damaged bytes from an independently trusted source before reverifying. No automatic repair occurs.
- **Prune and GC execute immediately** when `--dry-run` is omitted. `prune` evaluates [retention](../standards/backup.md#retention) on each eligible series. Use `-v` for actual keep and expire reasons. `--protect` at capture or `protect` afterward keeps a point out of ordinary expiration. Newer points with missing images cannot evict the last complete deployment by retention alone. The last verified complete and limitation-free choices are also protected where available.
- Missing, disabled, ignored or detached stacks retain their points. The report shows counts, reasons and stored bytes. Broken policy, unreadable metadata and integrity failures require attention. A failed pair suspends pruning of affected series, including all stacks relying on a bad image.
- `gc` removes provably unreferenced image pairs without a grace period. **Even `prune ledger --gc` runs GC over the whole selected destination.** Protected and unmanaged references count. Combined previews project the proposed removals. Execution rereads inventory under the lock. Ambiguous, damaged or incomplete inventory can block collection. Estimated archive bytes and actual space freed can differ. Preserve unknown files and interrupted pairs for manual inspection.

One backup and one verification can overlap. Setup, restore, metadata edits, manual deletion, prune and GC require exclusive access. Contention returns promptly. Review the active command before retrying. No worker, automatic retry or distributed lock is involved.

## Scheduling

Run `sudo docker-backup setup --cron` to review `/etc/cron.d/docker-kit-backup`. The wizard offers Debian cron installation if needed. Enable jobs independently, customize local times, generate commented examples only or skip. The following example enables all three jobs.

```cron
SHELL=/bin/bash
PATH=/usr/local/bin:/usr/local/sbin:/usr/bin:/usr/sbin:/bin

0 2 * * * root docker-backup --all
0 6 * * * root docker-backup prune --gc
0 9 * * 0 root docker-backup verify --older-than 30d
```

Existing schedules default to Keep. Exact overlaps in generated jobs need explicit confirmation. Disabled jobs remain as comments. Review the unified diff before replacement, which defaults to No and preserves the previous file privately under `/var/backups/docker-kit/`. There is no automatic merge or duration planning. Space jobs for your slowest measured run and review cron logs.

The file is the schedule. The [monitor](monitor.md#backup-health) reads it directly and checks starts and outcomes separately. A schedule shown in status does not prove that cron is running. Allow enough time for cron to notice edits. Keep one final newline. Plan downtime in Kuma and review schedules before toolkit removal.

Setup and status describe simple schedules in host-local time, such as **Daily at 02:00** or **Monday–Friday at 23:30**. Each matching job has its own entry. More complex expressions stay in cron notation. For example, `*/7 * * * *` starts again at minute zero of each hour. Use `docker-backup status -v` to inspect the expression, file line, selection and last recorded start, including maintenance jobs. JSON keeps the same normalized cron fields as before.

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
3. A normal `--dry-run` checks structure and feasibility. Pinning may require reading the stack archive even for a preview. Add `--verify` to precheck stack extraction paths and applicable image archives. A missing or damaged required image archive blocks advance verification even if the local Engine already holds the image. Neither preview loads, pulls or retags images. Plan space for filesystem overhead, a compressed image under `/var/tmp`, Engine layers and separate containerd storage.
4. A real restore verifies stack integrity and extraction paths before `Proceed with restoration? [y/N]`. By default, it verifies image archives as needed during recovery. Review completed and deferred checks. Use `--verify` for advance verification. Unattended recovery requires `-y` or `--yes`. Consent cannot waive a failed check. Restore rechecks the source and destination after consent and verifies the stack again during extraction. Both reads also apply to SSH. No local expanded copy is needed for a mapped dataset.
5. Verify data, credentials, ownership, external dependencies, image choices, profiles and project identity after restoration. The read-only postcheck is advisory. Run `docker-kit setup --check` in the restored directory before considering reconciliation. Prior preparation state and private inputs are preserved. **No containers are launched.** A relocated copy can still refer to the original Docker project, ports and external paths. Use a separate host for drills.

For included external data, choose **one** of these alternatives for a simple recovery. If you omit the choice, restore suggests dry runs and offers original destinations only where eligible. An original destination with a recorded mount requirement must still be on that mount. Verify alternate mappings yourself.

```bash
sudo docker-restore "$point" /opt/ledger --offline --map ./data=/mnt/library/ledger --dry-run
sudo docker-restore "$point" /opt/ledger --offline --local --dry-run
```

### Image recovery and tags

Check the point's image limitations first. If the required identity or platform cannot be established, choose `--no-images` for data recovery and reconcile manually before deployment. A known ID with no archived bytes may still be available locally or at the destination. A replacement tag alone cannot stand in for the missing image. A multi-platform index alone cannot prove which variant was deployed. When the point has no platform evidence, a legacy image archive must prove a single image before automatic recovery. This can require an extra archive read.

The default order is the exact local ID, a verified tag-free library archive, then an explicitly recorded registry digest. Any pull must match the platform and ID. Private registry access may need independent preparation. `--offline` disables registry access. `--no-images` requests files only and skips Engine operations. A damaged library pair is reported even if an alternative succeeds. Restore never repairs the repository. Keep other image writers idle.

- Already-correct references stay intact. Restore can recreate an absent mutable tag only when the deployed container evidence supports one unambiguous assignment. It never displaces a conflicting tag.
- If the saved reference would select a different image, restore can pin the exact local `sha256:…` ID and `pull_policy: never` in the effective Compose fields. This also covers supported custom builds. Each **edited** file gets a byte-identical sibling with `.original` appended. An existing original is never replaced. Overrides retain their load order. An unchanged definition gets no extra file.
- Review the preflight diff. It limits exposed values and strips comments from the preview. Unrelated source bytes and the backup itself stay unchanged. Afterward use `diff -u compose.yaml.original compose.yaml` or the corresponding override names on a private terminal. Review pins before future pulls, rebuilds or upgrades.
- Historical observations alone do not authorize tag creation. Mixed replicas, ambiguous aliases, unsupported edits, a changed tag or a conflicting original can require manual reconciliation. When safe, recovery retains the data and image material while withholding deployment inputs. Inspect the nonzero result.

### After restoration

**Complete** means the files were recovered. With confirmed prerequisites the report gives a copyable initial command such as `docker compose up -d --pull never --no-build`, including applicable `-f` or `--profile` selections. Check that your current shell, project directory, mounts and active profiles match the reviewed conditions before running it. A changed shell can change interpolation. Test the application and inspect the data. A successful health check alone cannot establish restoration fidelity.

**Complete with outstanding requirements** means the files are available but you have work to do before startup. Follow the reported storage, image, setup and configuration checks. Reconcile external datasets, any displaced paths, unobserved or historical services, hot capture consistency, drift and manual profile choices. Restore cannot reconstruct undocumented deployment flags. Review [older settings](host.md#migrate-earlier-installations) as needed.

### Failed or interrupted restore

**Restoration incomplete** requires manual intervention. Examine `.docker-kit/restore-incomplete.json`, withheld `.incomplete` inputs, all targets and the reported image IDs. After image recovery and native validation, overrides become visible before the primary and the marker is removed last. When safe, `.docker-kit/state.json` records changed originals and the source manifest digest. Setup and backup refuse an unfinished restore. Lint and monitor report it even without a visible Compose file. These safeguards cannot stop an independent Docker operator.

**Do not deploy or simply delete the marker.** Preserve partial data and any [pending image holds](cleanup.md#what-survives-cleanup). Check storage identity, integrity, free space, capabilities and image selection manually, including after interruption late in publication. Match every affected service to the reported immutable ID. Resolve the cause and retry only at fresh authorized destinations. No automatic rollback, deletion, overwrite or resume occurs.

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
| 3 | Partial success across items or destinations, including verified stack data with incomplete deployed image coverage |
| 4 | Conflicting operation in progress |
| 5 | Safety or prerequisite refusal |
| 129, 130, 143 | Hangup, interrupt, termination |

A handled interrupt or lock failure takes precedence. A mixture of successful and failed operations or an existing partial result reports 3. Among other all-failed results the priority is 5, 2, then 1. Inspect individual outcomes and recovery messages, including failures omitted from a subsequent target selection.
