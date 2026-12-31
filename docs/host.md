# Installer and docker-kit

## Install on Debian 13

Use Debian 13 Trixie, root or sudo, Bash, GNU tar, curl and CA certificates. The Engine requires systemd and access to Docker's APT repository. Docker Kit installs missing prerequisites from Debian with APT. These include jq, iproute2, util-linux, curl, ca-certificates, python3, python3-yaml, python3-prompt-toolkit, python3-croniter, acl and pigz. The setup screens and backup browser use the terminal library. Schedule calculations use croniter. Install Debian openssh-client if using SSH destinations. A minimal host without Python first needs the bootstrap's Python installation.

```bash
curl -fsSL https://raw.githubusercontent.com/bobapplemac/docker-kit/main/install.sh | bash
```

The bootstrap downloads one archive from GitHub main and prompts on the controlling terminal. Running downloaded code as root trusts the repository and HTTPS transport. To inspect the files first, use `./install.sh` in a trusted checkout. No Git installation is needed on the host.

On a fresh machine, press Enter for Docker Engine and Docker Kit. With Docker present, the default installs the toolkit alone. With Docker Kit already installed, choose update, verification, repair, Engine review or removal. Without a terminal the bootstrap installs or refreshes the toolkit alone.

| Explicit choice | Effect |
|---|---|
| `--tools-only` | Install the five commands and supporting files. Leave Docker as it is. |
| `--with-engine` | Install the toolkit and request managed Engine setup or adoption. |
| `--engine-only` | Install an independent Engine on a clean host. The networkless profile includes its required authorization component. |
| `--repair-networkless` | Review or repair existing enforcement without requiring the toolkit or Docker API. Use `--dry-run` for the file preview. |
| `--uninstall` | Remove the toolkit after confirmation. |

```bash
curl -fsSL https://raw.githubusercontent.com/bobapplemac/docker-kit/main/install.sh | bash -s -- --tools-only
sudo ./install.sh --engine-only --upstream --profile regular
sudo ./install.sh --engine-only --recommended --profile networkless
sudo ./install.sh --with-engine --profile regular --dry-run
sudo docker-kit doctor --check
```

These are independent examples. Engine-only setup defaults to upstream settings. Networkless always restricts networking, even with upstream settings. Missing prerequisites can prevent an Engine preview. See [Engine profiles, Proxmox safeguards, adoption and shared networks](engine.md) before making infrastructure changes.

### Migrate earlier installations

**Earlier networkless hosts.** A tools update leaves historical restrictions unchanged. Review [clean installation and transition](networkless.md#start-clean). A general update cannot convert a running Engine to enforced networking.

**From r20 or r21** use the ordinary update. Keep the existing v1 repositories, ownership records and schedules. No new package or image policy is required. Before the next unattended run, check `sudo docker-kit lint STACK --for backup` and `sudo docker-backup STACK --dry-run` on the Docker host. Investigate [live storage mismatches](checks.md) before any restart. A verified stack can now return exit 3 for [incomplete deployed image coverage](backup-restore.md#image-recovery-and-tags). Check scripts that interpret partial results. Use current tools for new points and retain existing archives.

**From r19** leave the v1 archives, markers, ownership records and cron jobs in place. Arrange a quiet window and review the following changes before resuming jobs.

1. Remove `max_age`, `max_verification_age`, `max_prune_age` and `max_gc_age` from `monitor.backup` in recipe and local settings and `defaults.monitor.backup` on the host. Remove empty sections or set `grace_period: 5m`. This is time allowed to **start** a cron job. There is no automatic conversion from age limits. The top-level host `monitor.updates.max_age_seconds` still controls the image update cache.
2. Use the current bootstrap's **Update Docker Kit** or `--tools-only`. The installed r19 updater can publish the files but checks only its old package list. If using `sudo docker-kit update` instead, follow it with `sudo docker-kit doctor --repair` for `python3-croniter` and `sudo docker-kit doctor --check`. Repair alone on r19 keeps r19.
3. Check each stack with `sudo docker-kit show STACK --config -v` and `sudo docker-backup status -v`. Check the [recognized jobs](monitor.md#backup-health) and run health monitoring to establish a baseline. Use `docker-backup list` to browse points. Update scripts for the [new report shapes and preview behavior](backup-restore.md#status-inventory-and-maintenance).
4. Check these settings again after restoring older archives. Preserve existing r19 recovery files and tag choices until you have independently verified which images and file set an existing deployment needs. New restores leave conflicting tags untouched and can [pin IDs directly](backup-restore.md#image-recovery-and-tags).

For r18 and earlier, first review and pause old backup jobs. Keep legacy tarballs with their checksums. In each host default, recipe or local settings file promote `accounts`, `directories` and `files` to the same level as `environment` and remove the old `setup` key. Keep `.docker-kit/state.json` and its permission and canary history. Validate with `docker-kit show --config -v`, lint and `docker-kit setup --check` after updating. Review [new destinations, commands and schedules](backup-restore.md) before resuming cron. No automatic migration is performed.

Older updates may also need pigz for compression and the Debian terminal library. The current tools-only bootstrap handles the package changes in one pass. This leaves Docker and running applications alone.

Review local development preferences before moving them to `.docker-kit/config.yaml` beside the primary Compose file. Use a private `0700` directory and a `0600` file. No automatic conversion or legacy aliases are provided. Verify with `docker-kit show --config -v` and review [secret classifications](../standards/setup.md#disclosure) before sharing reports.

From r13, repeat the standard curl command above once. Choose **Update Docker Kit** on the existing installation. For a tools-only refresh without the menu, use the following command. With a terminal, review and confirm the plan.

```bash
curl -fsSL https://raw.githubusercontent.com/bobapplemac/docker-kit/main/install.sh | bash -s -- --tools-only
```

The r13 updater expects lib/inspection.py and cannot discover its successors. Both update and update checks report “Incomplete installation archive” before changing components. This refusal is intentional. The current bootstrap discovers projects.py and show.py and retires the old module. The tools refresh keeps operator settings, Engine ownership, networks and workloads. Afterward run `sudo docker-kit doctor --check` and use ordinary updates. Earlier development receipts may need manual review. Never delete ownership evidence to bypass a refusal.

### Files and settings

| Path | Purpose |
|---|---|
| `/usr/local/bin/docker-*` | Five commands, mode 0755 |
| `/usr/local/lib/docker-kit/*.py` | Python modules, mode 0644. [Show](show.md) uses show.py, projects.py, native.py and shared inspection code. settings.py resolves stack preferences and waivers.py handles lint dispositions and interactive edits. [Setup](setup.md) uses setup.py, terminal.py, environment.py, filesystem.py and accounts.py. Disclosure and local writes are shared in disclosure.py and localfiles.py. |
| `/usr/local/share/docker-kit/rules.json` | Installed machine-readable catalog |
| `/usr/local/share/docker-kit/REVISION` | Installed revision for help and version reporting |
| `/etc/docker-kit.yaml` | Optional operator settings |
| `/var/lib/docker-kit/installed.json` | Public receipt with no operator configuration |
| `/var/lib/docker-kit/tools` | Protected integrity record and any historical saved edits |
| `/var/lib/docker-kit/in-progress.json` | Private evidence during publication |
| `/var/lib/docker-kit/host`, `monitor` | Separate Engine and monitoring records |
| `/var/lib/docker-kit/network.json` | Independent shared bridge approval and identity |
| `/var/lib/docker-kit-networkless/` | Separate host enforcement integrity and storage identities. Retained on purge. |
| `/var/lib/docker-kit/backup-owners/` | Durable per-address repository ownership evidence |
| `/var/lib/docker-kit/backup/` | Operation and invocation results, staging receipts, pending recovery image holds, observations and monitor baselines. Preserve unresolved receipts. |
| `/etc/cron.d/docker-kit-backup` | Optional operator-managed schedule. Disable obsolete jobs before removal. |

[Backup and recovery](backup-restore.md) use the discovered modules under the same managed library. These include backup.py, backup_policy.py, backup_run.py, backup_setup.py, backup_inventory.py, backup_status.py, backup_schedule.py, backup_monitor.py, storage.py, stack_archive.py, distribution.py, images.py, manifests.py, repository.py, receiver.py, maintenance.py, restore.py, restore_tree.py, restore_compose.py and restore_images.py. Repository ownership, application data, operator schedules and recovery archives are outside the installation receipt. The [Engine](engine.md) uses `engine.py`, `engine_apt.py`, `engine_safety.py` and `engine_network.py` for authority, package safeguards, activation and bridge review. `engine_policy.py` publishes the [host worker and systemd units](networkless.md#ownership-and-limits) using the same release's `networkless.py`. The shared modules `image_identity.py` and `live_storage.py` provide local image evidence and live bind verification.

Use [engine.logging and network.subnet](engine.md) for host infrastructure preferences and the shared allocation. Place optional [stack defaults](../standards/settings.md) under `defaults`. Doctor checks the host file and operational fields. Use `show --config` or lint on a stack for stack-schema diagnostics.

Initial installation creates a commented reference. Missing, empty and commented YAML use built-in defaults. Set `stack_root: /srv/docker` to use a dedicated, existing root-owned directory instead of `/opt`. Use an absolute path with real directory components protected against group or other writes. Changing it moves no data. Protect the file with `chmod 600 /etc/docker-kit.yaml` **before** adding [monitor settings](monitor.md). If the YAML is absent on migration, the installer imports protected `/etc/docker-kit/monitor.json` and leaves the original intact. Review and archive that original separately to avoid a future reimport. Existing YAML stays operator-owned. If inaccessible, inspect as an authorized account. Even explicit source checks need readable preferences to apply exceptions.

## Update Docker Kit

```bash
docker-kit update --check
docker-kit update --check --json
sudo docker-kit update
sudo docker-kit update --yes
```

Checks work without root. They fetch one main archive, discover the private modules and inspect designated assets without executing candidate code and compare actual installed bytes. A successful inspection exits zero even with changes. JSON includes `installed`, `available`, `changed_components`, `retired_components`, `missing_packages` and `update_available`. The installed receipt describes the last successful publication. The changed list uses current disk contents, including missing files and edits under unchanged revisions.

The receipt records one global `revision`, ruleset, UTC installation time and component SHA-256 hashes. Its digest hashes sorted logical paths, a tab, the corresponding lowercase SHA-256 and a newline per component. A 40-character lowercase hexadecimal Git commit in archive PAX metadata identifies the observed upstream source when available. Checkout installations use no commit claim. Documentation-only upstream changes leave installed files and receipt untouched. These measures detect differences and describe provenance. They cannot authenticate a compromised upstream. Installation trusts the selected source and HTTPS transport.

`update --check` compares the toolkit. Use `sudo docker-kit doctor --check` to assess installed networkless enforcement separately. An applied update also checks an existing component and can restart its authorization units. Allow for brief Docker API errors. The Engine and its workloads stay running. After a first toolkit install alongside an independently provisioned component, use doctor to review any differences.

The protected receipt establishes ownership. Unchanged obsolete modules retire automatically. Missing retired files are harmless. Unknown regular files are reported and kept. Unexpected symlinks, unsafe ownership, unsupported objects and import shadows require manual review. Do not put local Python code or bytecode in the installed library.

Review the plan before confirming. A separate default-No prompt lists local implementation edits and new destinations that already exist. Save any changes you want to keep yourself. Replacement and removal do not make automatic copies. Ordinary `--yes` refuses edits. For deliberate automation use `sudo docker-kit update --yes --replace-modified` or `sudo docker-kit doctor --repair --yes --replace-modified`. The bootstrap accepts `--tools-only --replace-modified`. The flag authorizes only the listed implementation replacements or removals. It never waives path safety or changes operator settings. Only explicit uninstall with `--purge` removes the recognized host configuration.

## Prepare a stack

Use [docker-kit setup](setup.md) on an individual trusted stack. Local setup never creates networks or changes Engine settings. Use doctor to diagnose host prerequisites.

## Validate Compose stacks

Use [docker-kit lint](lint.md) for stack diagnostics, inventory and operational readiness. Doctor checks the host independently.

Docker Kit checks the local listener passively before asking Docker for runtime evidence. An active `docker.socket` without a running daemon is insufficient. Source lint, configuration preview and other independent operations remain available. An installed lint inspection may report incomplete runtime coverage. Check service state and storage before any deliberate start. See [Engine maintenance](checks.md#engine-maintenance) and the [earlier installation note](engine.md#package-removal) before managing packages.

## Doctor, repair, and uninstall

```bash
sudo docker-kit doctor
sudo docker-kit doctor --check
sudo docker-kit doctor --json
sudo docker-kit doctor --repair --yes
sudo docker-kit engine doctor
sudo docker-kit engine repair --dry-run
sudo docker-kit uninstall --dry-run
sudo docker-kit uninstall --purge
sudo ./install.sh --uninstall --dry-run
curl -fsSL https://raw.githubusercontent.com/bobapplemac/docker-kit/main/install.sh | bash -s -- --uninstall
```

Doctor inspects protected records, managed files, Debian dependencies and host configuration. Use `--check` or `--json` for read-only assessment. Correct invalid operator settings manually.

| Result | Exit | Examples |
|---|---|---|
| ✓ Healthy | 0 | Working toolkit and functional independent or conforming managed infrastructure |
| ! Healthy with limitations | 0 | Source tools only, missing optional Compose support or uncertain activation of external edits |
| ✗ Requires attention | Nonzero | Damaged toolkit, conflicting records, missing managed component or bridge, logging drift or pending activation |

The `docker-kit.doctor/2` JSON report retains `healthy`, `engine`, `engine_status` and `engine_detail`. Read `assessment` (`healthy`, `limited` or `attention`) instead of inferring readiness from ownership. `healthy` is true for either success. The Engine status can now include `limited`. `network` reports separate bridge ownership. See `infrastructure.details`, `limitations` and `issues` for observations. These checks neither authorize a stack operation nor replace its own prerequisites.

**Repair keeps the installed revision.** Verified local files can restore a missing public receipt or file permissions. For damaged components the installer checks the original Git commit when available. A checkout or the current main archive can supply the same bytes. Every selected component hash must match protected evidence. If exact recovery fails, an interactive operator can choose to review an upgrade instead. The default cancels. `--repair --yes` never accepts this fallback or replaces local edits. To use an original checkout interactively, run its `./install.sh` and choose repair.

Missing prerequisites may be installed. If APT would upgrade installed packages, review that transaction separately. Toolkit repair never adopts an Engine, restarts Docker or changes a stack. It can service an existing [authorization worker](networkless.md#repair-authorization). Use the separate [Engine repair preview](engine.md) before authorizing infrastructure changes.

Toolkit removal requires confirmation or `--yes`. It removes verified components and installation records. Missing components can be skipped, while edits require confirmation or explicit `--replace-modified` authorization. Ordinary uninstall preserves both management grants for reinstall. `--purge` relinquishes both, removes the validated host YAML and keeps existing Engine configuration and networks. Finish pending transactions first. Update older tools before managed purge. Both paths retain Debian prerequisites, preserved edits, legacy settings, protected configuration backups, monitoring history, Docker, volumes, stacks and backups. Local deployment files, data and declared system accounts remain. Networkless enforcement, its systemd units and recovery records stay with Docker. Ordinary toolkit use requires no service and installs no scheduled job. Check operator schedules for obsolete references.

**Custom stack root?** Purge resets discovery to `/opt`. Save the settings and suspend scheduled tasks first. Preview `sudo docker-kit uninstall --purge --dry-run`. Confirm the exact old path when prompted, or add `--yes --confirm-stack-root /srv/Stacks` with your actual path. Reinstate `stack_root` after reinstall before resuming backup, cleanup or monitoring. Review `docker-cleanup --images --dry-run`. Images for undiscovered stacks without containers can become candidates. Use `--keep` when needed.

## Recover from a failed run

Toolkit maintenance coordinates with host operations through a nonblocking lock on the existing `/var/lib` directory. Retry after other operations finish. The installer records verified retirement hashes and the target hashes before replacing individual files atomically. The private marker blocks installed stack operations until verification and record publication succeed. Run `sudo docker-kit doctor --repair` or rerun the curl bootstrap if commands, Python or private modules are broken. Do not delete the marker. Changes outside the accepted hashes require fresh authorization. Check mode refuses to report currency during interruption. If protected evidence is missing or contradictory, verify ownership and archive ambiguous files before retrying. Never reconstruct authority from the public receipt.

After an interrupted update, repair targets the last successful installation. If the interruption occurred during first installation, supply the same original files. Use a trusted bootstrap if installed code may have changed. Review [Engine recovery](engine.md) separately for interrupted package or daemon configuration.

## Acceptance

On a fresh disposable Debian 13 guest, run `sudo tests/bootstrap-vm.sh --disposable-vm`. It changes installed packages and toolkit files. It uses a local GitHub archive fixture to exercise streamed installation, checkout installation, read-only updates, exact repair, interrupted publication, modified-file decisions, simulated inventory changes and removal. It should finish with a successful lifecycle message and no installed toolkit commands.
