# Backup and restore

Paths below assume the default `stack_root: /opt` in `/etc/docker-kit.yaml`. A different validated root changes discovery and stack paths without moving data. Install the complete toolkit, including Python 3 and python3-yaml. See [shared checks](checks.md).

Docker Kit backs up one native Compose project under `/opt/<stack>` as an ordinary `tar.gz` with a SHA-256 sidecar. Install the commands with the [Quick Start](../README.md#quick-start) or run directly from a trusted checkout.


Use Debian 13 with Bash, Python 3.13, GNU tar and coreutils, `jq`, `util-linux` (including `unshare` with network namespace access), and the Docker Compose plugin. Restore of archives with ACLs also uses `setfacl` from the `acl` package. Run as root to read the stack and preserve numeric ownership. Compose must be in a regular `compose.yaml`, with the project name matching the stack directory.

## Deployment inputs and drift

Use one canonical compose.yaml and at most one [conventional override](lint.md#evidence-boundaries). Run native Compose from the stack directory. Keep Compose files and local interpolation and service environment files under that directory, owned by root without group or public writes. Select active profiles in .env. Operations use deployment-local inputs in an isolated environment. Ambiguous definitions, unavailable required inputs and unsupported composition can prevent operation. Restore checks the archived inputs while staged and verifies them again under the final directory before launching with the same file order.

The named stack remains eligible for explicit evaluation even when `ignore: true`. Ordinary archives include `.env`, `.docker-kit/config.yaml` and `.docker-kit/state.json` when present. They can contain private deployment inputs. Protect every copy. Neither ignore nor a standards waiver alters any backup or recovery check. There is no automatic backup scheduler.

[Declared storage requirements](../standards/setup.md#external-storage) apply even when the data is excluded. Verify the intended links, mounted filesystems and regular canaries. Backup captures their identities and checks them after shutdown and before each attempted restart, including error recovery. Changing the selected inputs or losing that evidence can leave a stack stopped. Restore verifies startup requirements against staged paths and again at publication. Investigate missing storage before attempting recovery. Only [setup](setup.md) offers marker creation.

A direct external bind can remain in Compose. Its dataset is **excluded** from ordinary backup. Docker Kit warns and continues if the prerequisites pass. It neither requests nor stores an acknowledgement for this exclusion. Persistent classification belongs to the [future storage policy](development/roadmap.md#stack-policy). Verify external mounts, preserve that data separately and make it available at the intended location before startup. Prefer a stack-local symlink for deliberate inclusion through the controls below. The [storage guide](../standards/compose.md#external-data-and-backups) illustrates a canary.

Removing a command or entrypoint override can change the next deployment even if the image tag stays the same. Backup checks for this difference against the deployed image defaults. Missing supplementary evidence produces a limited-comparison notice. It does not authorize skipping any mandatory checks.

Compare `sudo docker-kit lint my-stack --for backup` with the current deployment. Resolve unexpected changes before backup. If the definition deliberately differs, interactive backup can ask for consent. Default is no. Unattended runs require explicit `sudo docker-backup my-stack --allow-drift` for that invocation. This acknowledges the supported material configuration differences only. Backup still archives the current files and resumes the original containers. Restoring those files can produce different application behavior. The flag cannot authorize a storage mismatch, unsafe state, unclassified mount, missing input, excess size, insufficient capacity or unsafe restart. If the deployment inputs, container configuration or network membership change during review, repeat the inspection. Keep writers and native administration idle.

## Make a cold backup

```bash
sudo docker-backup my-stack --dry-run
sudo docker-backup my-stack
```

The default destination is `/var/backups/docker/<stack>/`. The archive filename is `<host>_<stack>_<UTC timestamp>.tar.gz`. Use `--destination /path/to/backups` to write directly into another directory. To restore or upload an existing backup under the previous `/var/backups/docker/<host>/<stack>/` default, use its original file path. The archive and sidecar are root-only. Store both on trusted storage because the archive can contain secrets, including `.env`. A checksum detects corruption. Use a trusted source to establish authenticity.

Backup estimates space, checks the Compose bind sources, and stops the exact containers running at the start, including active replicas. After writing the archive it checks storage and project membership before restarting each original container that still needs a start. Intentionally stopped containers and stopped stacks remain stopped. No containers are recreated. After restart, the command verifies the archive and publishes the checksummed result. Expect service downtime while the files are archived. The commands lock out concurrent Docker Kit backup and restore operations. Keep native Compose changes and any other writers idle throughout the operation.

Backup and restore use the same project and storage rules as `docker-kit lint`. Backup also checks that deployed bind mounts match the current Compose configuration. Use [lint](lint.md) to see rule IDs and affected services or paths before preparing a backup.

Use `--require-mount /mnt/storage` for every filesystem required for backup **or safe application startup**, even when its data is excluded. Repeat the option for multiple mounts. Without this declaration, an already unmounted filesystem with an underlying local directory can look like an ordinary bind source. Verify the intended filesystem is mounted before invoking backup.

Backup records the mount ID, filesystem source and root, mount flags, resolved path, device, inode and object type for required mounts and declared and deployed bind sources. This includes external bind targets reached through stack-local symlinks in preserve mode. It compares this private, per-run evidence immediately before stopping, after stopping and before each start. A changed mount, replaced source, redirected link, missing path or failed inspection blocks automatic restart. Even a deliberate remount or atomic replacement of a bound file may require manual recovery.

These checks compare identities within the current Linux mount namespace. They cannot authenticate an initially wrong filesystem, detect every remote storage outage or prevent a mount changing after the last check. Keep deployments, mounts and other writers stable during backup.

### Size and capacity

```sh
sudo docker-backup nextcloud --dry-run
sudo docker-backup nextcloud --max-size 50G
```

The default threshold is **5 GiB** of included uncompressed regular file data. Sparse files count at logical size and hardlinked data counts once, attributed to the first path encountered. The estimate covers ordinary stack files as well as included link targets. When over budget, the same walk reports up to five largest contributors. Root files appear individually. Files directly in `data` count toward `data`, and files under `data/media` count only toward `data/media`, including deeper descendants. Displayed IEC sizes are rounded. Authorization and capacity comparisons use exact byte counts. For size alone, dry run warns without prompting or stopping anything. The drift authorization gate still applies to `--dry-run`. Independent errors such as insufficient space still fail a dry run.

Set `DOCKER_BACKUP_MAX_SIZE=10G` in the operator-managed root crontab or job environment to change the default. Use `--max-size 50G` for a hard ceiling on estimated included file data for one invocation, including a scheduled command. CLI wins. Use positive integer bytes or uppercase K, M, G or T in powers of 1024. There is no unlimited mode.

Above the default or configured threshold, an interactive backup offers an explicit ceiling of the observed bytes plus 5% for shutdown activity. Only `y` or `yes` approves it. Without a terminal, or above an explicit CLI ceiling, the command refuses before downtime. Review the breakdown and rerun with a suitable bound. The cold estimate can grow or shrink during shutdown, provided it stays authorized and scope remains safe. No second prompt occurs during downtime.

**Size authorization is not a real-time disk quota.** It bounds the estimated logical data before writing. Backup also rejects an archive whose logical bytes differ from the cold inventory before publication. Staging files and archive overhead can consume additional space while writing.

Destination free space is checked independently on both passes using logical data plus 2 KiB per entry, 1 MiB fixed overhead and 5% reserve. This estimate cannot guarantee space for every ACL, extended attribute, quota or concurrent write. Keep space in the private temporary filesystem for member names and file identity records, proportional to entry count and path length. A size approval never waives storage, scope or capacity checks.

### Archive boundaries and symlinks

Before estimating, backup checks Linux mount records under the stack and every approved external root. **Any nested mount blocks the backup**, including a file mount or same-device bind. Each directory must still be on its expected mount before enumeration. A mount at an archive root is allowed. Use `--require-mount` to require its presence. A nested mount cannot be authorized with that flag. Review the layout, segregate external storage deliberately and arrange separate protection for excluded datasets before retrying. Do not unmount live data just to pass the check.

- `--symlinks preserve` is the default. The archive stores links as written, including dangling links that are not required bind sources. External datasets are excluded. Files inside the stack remain covered at their real paths.
- `--symlinks include` dereferences **all** links. For each external target supply its exact canonical absolute path with `--include-root`. This is an authorization check, not a selective filter. A nested link inside an external tree must stay there. Broken links, repeated directories, cycles, overlapping or unused roots, broad top-level and system paths, and destinations within archived trees are refused. Review every target and quiesce other writers first.

```sh
sudo docker-backup nextcloud --symlinks include --include-root /mnt/media/nextcloud \
    --require-mount /mnt/media --max-size 50G --dry-run
```

The cold walk compares link scope with the plan and supplies GNU tar an explicit NUL-separated list with recursion disabled. Before recovery, backup rechecks file identities, sizes and change times, including directories, to catch late additions or replacements. These checks add downtime on large trees. After recovery it verifies gzip integrity, archive member order and logical bytes against the cold inventory before publishing. These are point-in-time checks. A concurrent privileged mount change or writer can race inspection and reads. Use trusted, stable trees and destinations.

The archive retains numeric owner/group, permissions, timestamps, hardlinks, POSIX ACLs and `user.*` extended attributes where the filesystems support them. Device nodes, FIFOs, sockets and setuid/setgid regular files are unsupported. Use explicit bind mounts for persistent data. Docker volumes, container writable layers, images, host configuration, and registry credentials are outside the archive. Use symlinks within the stack for external storage. System binds such as `/etc/localtime` are expected to exist on the destination host.

### Recover from a failed backup

After an ordinary failure or interruption, the same guarded recovery runs at most once. A partial stop can leave some original containers running. Only exited members of the original running set are candidates for restart. A change to project membership or unexpected container state blocks recovery. If a start fails, later containers can remain stopped. A failed archive write, unsafe recovery or unverified restart returns nonzero and publishes no new pair. The original failure or signal status is retained. A hard kill or power loss can prevent recovery entirely.

1. Read the failure and recovery messages. The printed IDs identify the **original running set**. Some may already be running. From the stack directory, check `sudo docker compose ps --all` and compare the full IDs with `sudo docker container ls --all --no-trunc`.
2. Verify each required filesystem with `findmnt --mountpoint /mnt/storage` using its actual mountpoint. Check source, filesystem root, options, expected data, file types, access and symlink targets. Resolve any underlying-directory writes or changed mount before starting services.
3. Review replacements, dependencies and application consistency. Only when storage and container identity are safe, start the intended stopped originals in the appropriate order and verify application health. Leave previously stopped replicas stopped. If evidence is uncertain, keep the affected services offline.
4. Confirm no backup remains active before inspecting abandoned `.docker-kit-backup.*` staging directories. Retry only after resolving the failure.

## Send a completed backup over SSH

Install OpenSSH and rsync on the sender and receiver. The receiver uses Bash, GNU coreutils, and `flock` from `util-linux`. Docker Kit and Docker are only needed on the sender. Set up a dedicated unprivileged SSH account on the receiver with an existing real destination directory that it owns, for example `/srv/docker-backups/my-host` with mode `0700`.

Use an SSH alias so the identity, hostname, and port live in standard OpenSSH configuration. For `sudo docker-backup`, configure the alias and known host key for root on the sender. Obtain the receiver host key from a trusted source. The upload uses batch mode and requires a known host key. [OpenSSH client configuration](https://man.openbsd.org/ssh_config)

```sshconfig
Host backup-vault
    HostName backups.example.net
    User docker-backup
    IdentityFile /root/.ssh/docker-backup
    IdentitiesOnly yes
```

```bash
sudo docker-backup my-stack --remote backup-vault:/srv/docker-backups/my-host --dry-run
sudo docker-backup my-stack --remote backup-vault:/srv/docker-backups/my-host
```

Remote transport is opt-in. `--remote` uses the exact receiver directory you supply. On a shared receiver, give each sender its own directory, such as `/srv/docker-backups/<host>`. The stack resumes and the local archive and checksum are published before SSH connects. Dry run prints the destinations without making a network connection. Use an alias made of letters, digits, dots, underscores, or dashes, beginning with a letter or digit. Use an absolute receiver directory path containing the same characters, with no trailing slash or dot segments.

The receiver stores incomplete uploads in its private `.docker-kit-incoming` directory. Rsync reuses retained partial data on retry. The receiver hashes the staged archive against the SHA-256 sidecar and the sender's expected digest, then renames the directory containing both files into place. The final directory is named after the archive without its `.tar.gz` suffix. The incoming directory and final directory must be on the same filesystem. An existing valid copy can be verified again. A conflicting published copy is left intact. [rsync partial transfer behavior](https://download.samba.org/pub/rsync/rsync.1#opt--partial-dir)

If the upload fails, the exit status is nonzero and the local archive and sidecar remain available. Retry the exact pair using the command printed in the failure message.

```bash
sudo docker-backup --upload /path/to/backup.tar.gz --remote backup-vault:/srv/docker-backups/my-host
```

`--upload` takes the original archive filename and matching sidecar. It can also ship an earlier local-only backup and can run under any account that can read the pair and authenticate with SSH. It does not access Docker or take the stack lock. For restore, download both files from the published remote directory with rsync or another trusted copy mechanism and pass the local archive to `docker-restore`.

No backups or staging files are automatically pruned. Keep interrupted staging files for retry. If they are no longer needed, inspect and remove abandoned staging directories on the receiver after confirming no transfer is active. Restore only trusted backups because Compose configuration can start services with host privileges.

## Restore into a new stack directory

Use `docker-backup` to create or upload an archive. Use `docker-restore` to validate an archive and recover a stack from it. The restore command can run on a recovery host using just the archive, its checksum, and the restore prerequisites.

Use an archive from a source you trust and review its Compose project before starting it. Run `--list` to validate and list the archive paths. You can also inspect a backup with standard `tar -tzf`.

```bash
sudo docker-restore stack.tar.gz --list
sudo docker-restore stack.tar.gz --dry-run
sudo docker-restore stack.tar.gz
```

Restore checks the SHA-256 sidecar when present. It checks paths, link placement, file types and duplicate entries while reading the archive. It extracts into a private staging directory on the `/opt` filesystem and validates Compose there. It never writes through archive symlinks, and hardlinks can reference only earlier regular files in the same stack. Existing destination directories are refused. Dry run performs the staged validation without publishing the stack or starting containers. Budget space on `/opt` for the compressed snapshot and extracted files.

The default restore checks available bind sources, optional `--require-mount` paths, external networks, and compatibility with a managed networkless host. It waits for Compose readiness with pulling and building disabled. Confirm that the local image tags point to the intended versions and review host-specific names, ports, network aliases, and storage before starting on a different host. Compose configuration is kept intact. The restore starts the normal active services for that project. [Compose startup options](https://docs.docker.com/reference/cli/docker/compose/up/)

Use `--no-start` to inspect or edit the restored files, repoint preserved symlinks, or prepare the required images and networks before manually starting with Compose. This mode permits unavailable symlink targets and skips startup prerequisites. If startup fails after publication, the restored files remain in place. Check `sudo docker compose ps --all` from that directory and resolve the error before retrying through Compose.

## Local recovery tests

Run `bash tests/backup-recovery.sh` from the checkout on Debian with Bash, Python 3, jq, util-linux, coreutils and procfs. The test loads the actual recovery functions and uses temporary bind paths and a fake Docker inventory. It requires no Docker socket or root. Expect a PASS for every case, including partial stops, replacement, inspection timeout, a changed source between starts and preservation of failure status.

## Disposable VM acceptance

On a disposable Debian 13 VM with Docker Kit's regular profile, install `python3`, `acl`, `attr`, and `busybox-static`, then run `sudo tests/backup-vm.sh --disposable-vm` from the checkout. The test builds a local fixture image, runs a real Compose project, and exercises both symlink modes, including nested links, a missing mount, cycles, and destination recursion. It checks the stack-only default path, the hostname in the new filename, and preservation of a backup under the previous host-based path. It checks data, link targets, hardlinks, ownership, modes, timestamps, ACLs, and extended attributes after restore. It verifies recovery from a real tar write failure and an interruption, reports an injected restart failure, and checks that already-stopped containers stay stopped. Restore tests reject a checksum mismatch, truncated archives, unsafe paths and links, special files, invalid Compose, wrong project names, and an existing destination.

With the same prerequisites, run `sudo tests/backup-scope-vm.sh --disposable-vm` separately. It uses temporary Docker and tar wrappers, a real Compose service, bind mounts, tmpfs and `script` for terminal prompts. Expect unchanged startup time on preflight refusal, recovery after ordinary cold failures, no published pair on rejection and zero start attempts on unsafe storage. Use a fresh guest after an interrupted run.

### Remote transfer acceptance

Use a disposable Debian 13 sender named `dk-remote-sender` with Docker Kit's regular profile, `rsync`, and `busybox-static`. Configure the sender's root SSH alias `backup-fixture` to reach a separate disposable Debian 13 receiver named `dk-remote-receiver`. The receiver uses rsync and a clean mode-`0700` vault at `/home/debian/archive-vault` owned by the `debian` SSH account. Configure the sender's `backup-fixture-unknown` alias to the same receiver with an unregistered `HostKeyAlias` for the rejection test.

```bash
sudo tests/backup-remote-vm.sh --disposable-vms
```

The suite drops the SSH connection while rsync is sending, checks that only private partial files remain, and checks that retry reuses them with the stack lock held. It verifies the same running container startup timestamp before and after the retry. It also corrupts a staged remote archive after rsync succeeds, checks that the receiver refuses to publish it, then retries and restores from a downloaded published copy.


Retention, per-path symlink rules, other transports, replacement restore, and recording exact image identities remain deferred. See the [roadmap](development/roadmap.md).
