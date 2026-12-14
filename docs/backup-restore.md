# docker-backup and docker-restore

Portable ordinary tar.gz of a stack, no proprietary format or backup database. Implement backup and restore together; local round trip first, then remote archive/retention.

## Backup

`docker-backup <stack>` resolves /opt/<stack>/compose.yaml. Proposed additions: --all (sequential), --destination PATH, --local-only, --dry-run, --no-stop (explicitly accept consistency risk). Config small, root-owned; YAML or simple data config, no need for a framework. Proposed destination /var/backups/docker, hostname/stack hierarchy, filename `<hostname>_<stack>_<UTC timestamp>.tar.gz`. Use standard tar/gzip; optional pigz level 1 for speed; preserve numeric ownership, modes, timestamps, ACLs, xattrs, hardlinks and symlinks as appropriate. Document filesystem limitations.

Default cold workflow: validate stack and external mounts, estimate size/check destination capacity, ensure destination not within archived tree (including dereferenced links), lock against concurrent toolkit operations, record current running/stopped services, gracefully quiesce stack, archive to temporary path, restore previous running state even on ordinary errors/signals, validate archive, checksum and atomic finalization, optional remote transfer after services resume. Never use down -v. Owner originally proposed down/up; stop/start is recommended first-pass default to avoid unintended recreate or upgrade, with down/up as an explicit alternative if needed. Do not start an already stopped stack or intentionally stopped services. Preserve replicas where applicable or refuse unsupported mixed states before stopping. Use trap for ordinary interruption; cannot guarantee recovery after SIGKILL/power loss; document recovery and optionally add simple persistent marker later. Report restart failure separately and never label failed archive successful. No monitor maintenance suppression; real outages are reported.

### Symlink policy

- preserve (suggested default): archive link itself, not target.
- include: dereference and archive target contents at the link's path, producing a complete portable copy; restore as ordinary files/directories, not original symlink. Warn explicitly that this can include huge media stores. Show targets and size estimate before quiescing. Detect loops, broken links, unavailable mounts and archive destination recursion. Global include may use tar dereference only after preflight; avoid blindly following arbitrary external links. Document nested links, hardlinks and external writers limitations.
- exclude: omit path entirely (per-path exclusions can follow local MVP). Later per-path include/preserve/exclude overrides; never silently dereference all paths when policy says preserve.

Cold backup is consistent only for writers actually stopped; shared external storage may have independent writers. Warn or refuse unsupported consistency claims. Backup of secrets contains secrets: restrictive permissions, trusted destinations, SSH host-key verification, no credentials in logs. Checksum detects accidental corruption, not authenticity.

### Later remote and retention

Optional SSH/SCP/SFTP/rsync (pick one simple initial transport, expand as needed), configurable host/user/path/key; no plaintext credential exposure. Transfer completed archive/checksum, ideally temp name then remote finalize. Preserve local archive on transfer failure; never keep app down for transfer. Retention optional, scoped to known successful archives, never delete previous successful copy on failure. Proposed keep last 7 only if explicitly configured. Manual backups until schedule configured.

## Restore

`docker-restore <archive.tar.gz>`; proposed --no-start, --dry-run, --replace (explicit only), --list. Infer stack from archive root or small manifest, verify checksum if available, validate supported layout and safe paths, extract into staging directory outside live stack, validate Compose and destination prerequisites, move into /opt/<stack>, pull/build as needed according to explicit policy, start and verify. Refuse existing stack by default. Never extract untrusted archives as root without robust path, symlink/hardlink and special-file validation; reject traversal, absolute paths and link escapes during extraction, duplicate/conflicting entries and unsupported device nodes. Preserved external links may be legitimate but must not allow extraction through them; validate target mounts before start. Small Python helper acceptable if shell is insufficient. Restore permissions/numeric ownership; validate profile, aliases, ports, hostname prefix and external symlink targets. Allow no-start for manual migration. Repoint symlinks explicitly; include policy yields local content. Replacement/rollback of existing stack is later feature requiring staging and explicit preservation of old stack.

Simple optional manifest can record format version, stack, hostname, profile, timestamp, consistency, running state, images/digests/platform and external storage; do not require proprietary extractor. Image availability is not guaranteed: restoring mutable tags can pull incompatible newer versions, especially databases. Record image identities when feasible; do not silently promise exact reproducibility. Later support original digest restore and optional export of locally built images. Host-level config, registry credentials and external data not included are outside complete stack recovery. No automatic rewrite of arbitrary Compose files in MVP.

## Acceptance

Disposable stack with real persistent test data and config: round-trip archive (also inspect using ordinary tar), verify permissions and contents; preserve/include symlink behavior; missing mounts and cycles; insufficient space or tar failure; restart failure; interruption; stack already stopped; existing restore destination; hostile archive fixtures; invalid Compose; destination mismatch; remote failure when implemented. Test restore, not merely archive creation. Verify no unexpected upgrades or volume deletion. Document downtime and recovery commands.
