# Local backup and restore

Docker Kit backs up one native Compose project under `/opt/<stack>` as an ordinary `tar.gz` with a SHA-256 sidecar. Install the commands with the [Quick Start](../README.md#quick-start) or from a checkout.

```bash
sudo install -m 0755 -t /usr/local/sbin bin/docker-backup bin/docker-restore
```

Use Debian 13 with Bash, Python 3, GNU tar and coreutils, `jq`, `util-linux` (including `unshare` with network namespace access), and the Docker Compose plugin. Restore of archives with ACLs also uses `setfacl` from the `acl` package. Run as root to read the stack and preserve numeric ownership. Compose must be in a regular `compose.yaml`, with the project name matching the stack directory.

## Make a cold backup

```bash
sudo docker-backup my-stack --dry-run
sudo docker-backup my-stack
```

The default destination is `/var/backups/docker/<host>/<stack>`. Use `--destination /path/to/backups` to write directly into another directory. Each run prints the archive path, which includes a UTC timestamp. The archive and sidecar are root-only. Store both on trusted storage because the archive can contain secrets, including `.env`. A checksum detects corruption. Use a trusted source to establish authenticity.

Backup estimates space, checks the Compose bind sources, and stops the exact containers running at the start, including active replicas. It restarts those same containers after writing the archive. Intentionally stopped containers and stopped stacks remain stopped. No containers are recreated. After restart, the command verifies the archive and publishes the checksummed result. Expect service downtime while the files are archived. The commands lock out concurrent Docker Kit backup and restore operations. Keep native Compose changes and any other writers idle throughout the operation.

Use `--require-mount /mnt/storage` for each expected filesystem mount, even if that directory also exists on the root filesystem. Repeat the option for multiple mounts. Backup checks these before and after stopping the stack. It can detect a missing symlink target or bind source automatically, but it needs the mount argument to distinguish an unmounted directory from a mounted filesystem.

### Symlink modes

- `--symlinks preserve` is the default. The archive contains symlinks with their original targets. Files already inside the stack tree are included normally.
- `--symlinks include` walks and shows the targets, then archives their contents as regular files and directories at the symlinks' original paths. This includes nested links and can include large media stores. The estimate and checks reject broken links, directory cycles, and a destination inside the archived tree. Review the plan with `--dry-run` first and arrange downtime for any other writers to shared storage.

The archive retains numeric owner/group, permissions, timestamps, hardlinks, POSIX ACLs and `user.*` extended attributes where the filesystems support them. Device nodes, FIFOs, sockets and setuid/setgid regular files are unsupported. Use explicit bind mounts for persistent data. Docker volumes, container writable layers, images, host configuration, and registry credentials are outside the archive. Use symlinks within the stack for external storage. System binds such as `/etc/localtime` are expected to exist on the destination host.

### Recover from a failed backup

An ordinary failure or interruption after stopping containers triggers a restart of the original running set. A failed archive write or restart leaves no newly published archive. For a restart failure, the error prints the exact container IDs to recover. Check the daemon and the project with `sudo docker compose ps --all` from the stack, then use the printed `sudo docker start` command for containers that should be running. A hard kill, daemon failure or lost power can prevent automatic recovery. Review the running state before retrying. After verifying no backup is active, remove any abandoned `.docker-kit-backup.*` staging directory from the backup destination.

## Restore into a new stack directory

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

On a disposable Debian 13 VM with Docker Kit's regular profile, install `python3`, `acl`, `attr`, and `busybox-static`, then run `sudo tests/backup-vm.sh --disposable-vm` from the checkout. The test builds a local fixture image, runs a real Compose project, and exercises both symlink modes, including nested links, a missing mount, cycles, and destination recursion. It checks data, link targets, hardlinks, ownership, modes, timestamps, ACLs, and extended attributes after restore. It verifies recovery from a real tar write failure and an interruption, reports an injected restart failure, and checks that already-stopped containers stay stopped. Restore tests reject a checksum mismatch, truncated archives, unsafe paths and links, special files, invalid Compose, wrong project names, and an existing destination.

Milestone 3a passed on a disposable Debian 13 amd64 VM with Docker Engine 29.10.2 and Compose 5.8.1. Both restored projects served the original data through their bind mounts. The included archive restored external data after the original link target was moved away. The tests confirmed that a deliberately stopped replica stayed stopped during backup and that the local image and external network kept their IDs. A local download fixture also verified installation of both new commands through the streamed bootstrap.

Remote transfer, retention, per-path symlink rules, replacement restore, and recording exact image identities are deferred. See the [roadmap](roadmap.md).
