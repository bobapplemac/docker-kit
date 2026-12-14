# Backup and restore

Docker Kit backs up one native Compose project under `/opt/<stack>` as an ordinary `tar.gz` with a SHA-256 sidecar. Install the commands with the [Quick Start](../README.md#quick-start) or from a checkout.

```bash
sudo install -m 0755 -t /usr/local/sbin bin/docker-kit bin/docker-backup bin/docker-restore
```

Use Debian 13 with Bash, Python 3, GNU tar and coreutils, `jq`, `util-linux` (including `unshare` with network namespace access), and the Docker Compose plugin. Restore of archives with ACLs also uses `setfacl` from the `acl` package. Run as root to read the stack and preserve numeric ownership. Compose must be in a regular `compose.yaml`, with the project name matching the stack directory.

## Make a cold backup

```bash
sudo docker-backup my-stack --dry-run
sudo docker-backup my-stack
```

The default destination is `/var/backups/docker/<stack>/`. The archive filename is `<host>_<stack>_<UTC timestamp>.tar.gz`. Use `--destination /path/to/backups` to write directly into another directory. To restore or upload an existing backup under the previous `/var/backups/docker/<host>/<stack>/` default, use its original file path. The archive and sidecar are root-only. Store both on trusted storage because the archive can contain secrets, including `.env`. A checksum detects corruption. Use a trusted source to establish authenticity.

Backup estimates space, checks the Compose bind sources, and stops the exact containers running at the start, including active replicas. It restarts those same containers after writing the archive. Intentionally stopped containers and stopped stacks remain stopped. No containers are recreated. After restart, the command verifies the archive and publishes the checksummed result. Expect service downtime while the files are archived. The commands lock out concurrent Docker Kit backup and restore operations. Keep native Compose changes and any other writers idle throughout the operation.

Backup and restore use the same project and storage rules as `docker-kit validate`. Backup also checks that deployed bind mounts match the current Compose configuration. Use [host validation](host.md#validate-compose-stacks) to see rule IDs and affected services or paths before preparing a backup.

Use `--require-mount /mnt/storage` for each expected filesystem mount, even if that directory also exists on the root filesystem. Repeat the option for multiple mounts. Backup checks these before and after stopping the stack. It can detect a missing symlink target or bind source automatically, but it needs the mount argument to distinguish an unmounted directory from a mounted filesystem.

### Symlink modes

- `--symlinks preserve` is the default. The archive contains symlinks with their original targets. Files already inside the stack tree are included normally.
- `--symlinks include` walks and shows the targets, then archives their contents as regular files and directories at the symlinks' original paths. This includes nested links and can include large media stores. The estimate and checks reject broken links, directory cycles, and a destination inside the archived tree. Review the plan with `--dry-run` first and arrange downtime for any other writers to shared storage.

The archive retains numeric owner/group, permissions, timestamps, hardlinks, POSIX ACLs and `user.*` extended attributes where the filesystems support them. Device nodes, FIFOs, sockets and setuid/setgid regular files are unsupported. Use explicit bind mounts for persistent data. Docker volumes, container writable layers, images, host configuration, and registry credentials are outside the archive. Use symlinks within the stack for external storage. System binds such as `/etc/localtime` are expected to exist on the destination host.

### Recover from a failed backup

An ordinary failure or interruption after stopping containers triggers a restart of the original running set. A failed archive write or restart leaves no newly published archive. For a restart failure, the error prints the exact container IDs to recover. Check the daemon and the project with `sudo docker compose ps --all` from the stack, then use the printed `sudo docker start` command for containers that should be running. A hard kill, daemon failure or lost power can prevent automatic recovery. Review the running state before retrying. After verifying no backup is active, remove any abandoned `.docker-kit-backup.*` staging directory from the backup destination.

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

## Disposable VM acceptance

On a disposable Debian 13 VM with Docker Kit's regular profile, install `python3`, `acl`, `attr`, and `busybox-static`, then run `sudo tests/backup-vm.sh --disposable-vm` from the checkout. The test builds a local fixture image, runs a real Compose project, and exercises both symlink modes, including nested links, a missing mount, cycles, and destination recursion. It checks the stack-only default path, the hostname in the new filename, and preservation of a backup under the previous host-based path. It checks data, link targets, hardlinks, ownership, modes, timestamps, ACLs, and extended attributes after restore. It verifies recovery from a real tar write failure and an interruption, reports an injected restart failure, and checks that already-stopped containers stay stopped. Restore tests reject a checksum mismatch, truncated archives, unsafe paths and links, special files, invalid Compose, wrong project names, and an existing destination.

Milestone 3a passed on a disposable Debian 13 amd64 VM with Docker Engine 29.10.2 and Compose 5.8.1. Both restored projects served the original data through their bind mounts. The included archive restored external data after the original link target was moved away. The tests confirmed that a deliberately stopped replica stayed stopped during backup and that the local image and external network kept their IDs. A local download fixture also verified installation of both new commands through the streamed bootstrap.

### Remote transfer acceptance

Use a disposable Debian 13 sender named `dk-remote-sender` with Docker Kit's regular profile, `rsync`, and `busybox-static`. Configure the sender's root SSH alias `backup-fixture` to reach a separate disposable Debian 13 receiver named `dk-remote-receiver`. The receiver uses rsync and a clean mode-`0700` vault at `/home/debian/archive-vault` owned by the `debian` SSH account. Configure the sender's `backup-fixture-unknown` alias to the same receiver with an unregistered `HostKeyAlias` for the rejection test.

```bash
sudo tests/backup-remote-vm.sh --disposable-vms
```

The suite drops the SSH connection while rsync is sending, checks that only private partial files remain, and checks that retry reuses them with the stack lock held. It verifies the same running container startup timestamp before and after the retry. It also corrupts a staged remote archive after rsync succeeds, checks that the receiver refuses to publish it, then retries and restores from a downloaded published copy.

The suite passed between two disposable Debian 13 amd64 VMs with rsync 3.5.0. The retry reused 2,490,080 bytes from the partial archive and the restored service read data with the original SHA-256. An unknown SSH host key and a conflicting published archive were also rejected. The local Milestone 3a suite passed again on the sender.

Retention, per-path symlink rules, other transports, replacement restore, and recording exact image identities remain deferred. See the [roadmap](roadmap.md).
