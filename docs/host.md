# Installer and docker-kit

## Starting point

The [Milestone 0 review](milestone-0.md) records the exact revision of Andrew J. Moore’s Debian installer, its behavior, and the proposed implementation and test plan for this contract.

## Install on Debian 13

Use Debian 13 Trixie with systemd, root access, and APT access to the configured Debian repositories. Engine setup also needs HTTPS access to Docker’s repository. Toolkit installation installs missing prerequisites through APT, including `jq`, `iproute2`, `util-linux`, `curl`, `ca-certificates`, `python3`, and `acl`. The streamed command needs Bash, curl, and CA certificates for the initial HTTPS download. Engine management state is root-only under `/var/lib/docker-kit/host`.

The [README quick start](../README.md#quick-start) downloads one `main` archive and runs that snapshot’s `docker-kit install`. A trusted checkout uses its local files. Both routes reuse identical executables, replace copies that match a recorded checksum, and stop if a destination contains an unrecognized file or symlink. Some older copies are recognized by their original checksums.

After installing the toolkit, an interactive run offers to install Docker Engine on a clean host or standardize an existing installation. Press Enter or answer no to keep the Engine as it is. An already managed Engine is skipped. Unattended installs default to toolkit only. Use `--tools-only` to skip the offer, or `--with-engine` to explicitly run Engine setup, optionally with `--profile` or restart flags. Git is unnecessary.

If the host still uses `docker-host`, rerun the [Quick Start](../README.md#quick-start) bootstrap to install `docker-kit`. The bootstrap migrates the managed executable checksum and removes recognized copies of `docker-host`. Locally modified copies are flagged for review. Use `docker-kit` in schedules and scripts after the migration. Docker packages, settings, and running containers stay in place.

```bash
sudo ./install.sh --tools-only
sudo docker-kit engine install --dry-run
sudo docker-kit engine install
sudo docker-kit doctor
```

Run `sudo tests/bootstrap-vm.sh --disposable-vm` on a fresh Debian 13 VM to verify both toolkit installation routes and self-updates. The streamed install and self-update tests use a local archive fixture. See the [Quick Start](../README.md#quick-start) for streaming from `main` or testing from a checkout.

If a checkout preview reports missing prerequisites, run `sudo ./install.sh --tools-only` before retrying the preview. The preview itself is read-only.

When you omit `--profile`, the installer chooses in this order.

1. A Docker Kit host keeps its recorded profile and subnet.
2. A Proxmox VE host defaults to networkless. The installer checks for an enabled official Proxmox VE APT source or the `pve-manager` package. Repository detection reads local configuration without refreshing APT. [Proxmox VE repository formats and URLs](https://github.com/proxmox/pve-docs/blob/master/pve-package-repos.adoc)
3. A desktop prompts for regular or networkless. A configured systemd display manager or a local X11 or Wayland login counts as a desktop. For unattended desktop installs, supply `--profile`. [systemd display manager unit](https://freedesktop.org/software/systemd/man/latest/systemd.special.html#display-manager.service) · [systemd login session properties](https://www.freedesktop.org/software/systemd/man/latest/org.freedesktop.login1.html)
4. A console-only Debian host defaults to regular.

Use `--profile regular` or `--profile networkless` to override detection on a new installation. Networkless requires a clean host. An existing Docker installation can be taken over with the regular profile. For regular, optionally use `--subnet 172.30.80.0/24` with a subnet suited to the host and LAN. Run `./install.sh --help` or `docker-kit --help` to see all commands and options. Engine upgrades remain an explicit administrator operation through APT.

## Update Docker Kit

```bash
/usr/local/sbin/docker-kit update --check
sudo docker-kit update
```

Both commands fetch one archive of GitHub's `main` branch over HTTPS using curl and the host's CA certificates. The check can run as an ordinary user. The full path works even when `/usr/local/sbin` is absent from the user's `PATH`. The check compares script contents and prints the installed and upstream header revisions, including when bytes differ under the same revision. A successful check exits zero whether or not differences are reported. The check reads the archived scripts without executing them.

The update runs the downloaded installer with `--tools-only` using the scripts from that same archive. It lists each replaced or newly installed script with its previous and new revision. When no scripts change, it reports that all scripts are already current. The updater uses the bootstrap's checksum checks to preserve local edits and can be retried after an interruption. Docker's packages, daemon settings, service, and running containers are unaffected. Git is optional.

## Validate Compose stacks

```bash
/usr/local/sbin/docker-kit validate ./compose.yaml
/usr/local/sbin/docker-kit validate ./compose.yaml --project my-stack --format json
sudo docker-kit validate --host
sudo docker-kit validate --host my-stack
```

File validation uses the Compose plugin to render the project offline for all profiles. The checkout can be anywhere. The intended name defaults to the parent directory name. Use `--project` to supply a different intended name and ensure Compose resolves to that name. Rendering needs access to the stack files and a network namespace. Ordinary users need unprivileged user namespaces, and restricted runners need to grant namespace access. Host validation also needs access to the local Docker socket.

Host validation adds the canonical `/opt/<stack>/compose.yaml` check and compares the model with running and stopped containers and their mounts. With no stack specified it also discovers Compose files without containers and flags standalone containers. Inventory can cover deleted containers only through a Compose file that remains on disk. The command runs without changing or stopping projects, and reports rule IDs and affected services or paths.

Use `docker-kit validate --host --definitions-only` to check the files under `/opt` without inspecting a daemon.

- **PASS** means the applicable checks succeeded. The current checks cover project identity and layout, volume types, required local inputs, bind mount paths, bind drift, shared-network aliases, and the networkless profile on managed hosts.
- **WARN** covers host dependencies, external symlink targets, missing checkout paths that must be provisioned, or advice such as declaring a health check. Audit external data separately, especially when a backup preserves the symlink without copying the target.
- **FAIL** means a requirement was violated or required evidence such as local Docker inventory was unavailable. Examples include named or anonymous data volumes, external file inputs, a missing deployed bind source, and a mount that differs from Compose.

The command exits zero for pass and warn, and nonzero for fail or command errors. `--format json` returns a versioned report with the overall `status` and a `findings` array. Backup and restore use the shared project and storage checks. Backup also compares deployed binds before stopping containers. Monitor reports shared model warnings separately from service health. Review external Compose includes, data in container writable layers, and filesystem mount intent separately. Use a test restore to verify recovery.

Run `sudo tests/validate-vm.sh --disposable-vm` on a disposable regular Debian 13 Docker VM with access to the BusyBox image.

## Installation requirements

Use official Debian Docker packages (Engine, CLI, containerd, Compose plugin, Buildx as appropriate), modern deb822 source/keyring, correct architecture and underlying Debian release. Validate OS, conflicts, existing installation and config. Require root or elevate once. Idempotently install scripts and optional dependencies; install sample configs without overwriting local settings. Validate daemon config before restart; restart only when required and disclose impact. Never silently overwrite unrelated settings. Record selected profile and owned files/settings; doctor read-only; repair changes only owned/approved settings; uninstall preserves application data and Docker state by default. Explicit purge, if later implemented, requires clear authorization and must never delete /opt stacks. Handle partial installs and report errors.

Suggested paths: `/usr/local/sbin/docker-*`, `/etc/docker-kit/`, `/var/lib/docker-kit/` (only as needed), `/run/docker-kit/` (locks), `/etc/cron.d/` (configured jobs). `/usr/local/lib/docker-kit/` only if real reusable helpers emerge. Config secrets root-owned 0600. Preserve host-specific settings. `/opt` reserved for stacks.

Regular daemon baseline proposal:
```json
{"log-driver":"json-file","log-opts":{"max-size":"10m","max-file":"3"}}
```
Create external docker-internal bridge if absent; do not recreate incompatible existing network silently. Check existing subnet/route conflicts.

Networkless baseline candidate (must be tested against installed Engine/firewall backend):
```json
{"bridge":"none","iptables":false,"ip6tables":false,"ip-forward":false,"ip-masq":false,"userland-proxy":false,"log-driver":"json-file","log-opts":{"max-size":"10m","max-file":"3"}}
```
Prevent package installation from starting Docker with default bridge settings before config is applied. Preserve pre-existing service startup policy and host forwarding. Do not disable host networking, or delete arbitrary bridges/firewall rules. Networkless is a supported usage constraint, not a security sandbox preventing root from issuing conflicting Docker commands. Do not promise arbitrary builds; networkless prebuilt app runtime only.

## Adopt existing Docker

The same regular install command handles fresh hosts, installs provisioned by the old gist, and hosts running Debian’s Docker packages. Use `--dry-run` to see which path the installer detects.

When official Docker packages are present, the installer keeps their versions and adds any missing Compose or Buildx plugin. It recognizes the gist’s dedicated `docker.list` entry, including its space after `arch=`, backs it up, and converts it to deb822. It reuses equivalent deb822 sources and checks the actual host configuration because the gist left no installation record. Administrator settings such as the console sysctl, `yq`, and unrelated daemon settings stay in place. The host installer reuses or creates `docker-internal` without changing existing attachments or Compose files.

When daemon settings require a restart and Docker is running, interactive `docker-kit engine install` asks whether to restart Docker now. Answer yes to apply the settings immediately, including settings staged by an earlier run. Press Enter or answer no to leave the settings staged. An unattended adoption stages them by default. A stopped official Engine is still detected during toolkit installation. Starting it to complete adoption requires separate approval or `--allow-restart`. Doctor reports pending settings until Docker restarts. The restart can interrupt running containers, and Docker applies their existing restart policies. Logging defaults apply to containers created after activation.

When Debian’s `docker.io` and `docker-cli` packages are present, the installer plans to replace them with Docker’s official packages. Confirm the restart at the prompt. For unattended runs, approve downtime in the install command.

```bash
sudo docker-kit engine install --allow-restart
```

The preview lists the intended package replacement. During apply, Docker Kit refreshes package metadata and simulates the exact APT transaction before removing installed packages. The transaction selects Docker’s stable packages and refuses additional removals or changes to other installed package versions. This path requires downtime. Docker Kit records the active Docker storage path and image store and checks both after the upgrade. It supports the legacy `overlay2` and containerd `overlayfs` stores. Review application restart policies and have a recovery snapshot or backup before a package replacement. Containers, images, volumes, config, and Compose files remain on disk throughout the transaction. A custom daemon command line, ambiguous package or repository setup, or incompatible storage configuration requires administrator review.

## Doctor, repair, and uninstall

```bash
sudo docker-kit doctor
sudo docker-kit repair --dry-run
sudo docker-kit repair --allow-restart
sudo docker-kit uninstall --dry-run
sudo docker-kit uninstall --yes
sudo docker-kit engine doctor
sudo docker-kit engine repair --dry-run
sudo docker-kit engine uninstall --dry-run
```

Top-level doctor checks toolkit files and prerequisites, runs Engine doctor on managed hosts, and validates Compose stacks when the Compose plugin is available. Top-level repair can restore missing toolkit commands or prerequisites from `main` and runs Engine repair on managed hosts. Both report stack findings. Stack files remain operator-owned. Locally modified commands require review before repair. Use the `engine` subcommands for Engine-only checks and repair. Engine repair reconciles tracked daemon defaults and recreates a missing regular bridge. Use `--defer-restart` to stage daemon changes.

Top-level uninstall removes the toolkit commands and their checksum ledger. It leaves Docker running and preserves its configuration, APT sources, containers, workload data, and Engine management record. Operator-authored toolkit configuration and data also stay in place. The preview flags references in cron files it recognizes. Reinstall the toolkit to resume managing the same Engine.

`docker-kit engine uninstall` previews and removes the managed official Docker packages after approval. This stops Docker and leaves the Docker Kit commands, workload data, daemon settings, and APT configuration in place. Use `--yes` to confirm unattended removal. Refresh older Docker Kit installations before using the new toolkit-only uninstall.

## Recover from a failed run

- If a script refresh stops, rerun the bootstrap after resolving the reported error. It records executable checksums under `/var/lib/docker-kit/tools` and can finish an interrupted replacement. If interrupted while replacing `docker-kit`, doctor may report a checksum mismatch until the refresh finishes. If the installer reports a locally modified command, back up the file and move it out of `/usr/local/sbin` before retrying.
- Check the reported stage and run `systemctl status docker.service docker.socket` and `journalctl -u docker.service`. Retry the Docker host install with the original profile after correcting the problem.
- If installation stopped after writing a first-start guard, leave the toolkit’s systemd drop-ins in place until the retry has validated and published the daemon config. They keep package or boot activation from starting Docker with the wrong profile. A failed package transaction may need administrator recovery before retrying. For replacement, check `dpkg --audit` and review the package transaction before using native APT recovery commands.
- Adoption backs up the original legacy source to `/var/lib/docker-kit/host/docker.list.original` before conversion. If interrupted in between, rerunning uses that backup to finish the conversion. A backup of an existing changed daemon config is stored as `daemon.json.original` in the same directory.
- Replacement retains the previous storage settings and checks the active store on the new daemon. If it reports a mismatch, inspect the recorded and active paths before recreating workloads. Recover using the host snapshot or the original configuration and matching packages.

## Acceptance

Disposable Debian 13 VM: clean install and repeat, adopt a running gist-style installation and repeat, confirm preview is read-only, check package and workload preservation through adoption and uninstall, and test interrupted adoption and refusal of ambiguous legacy configurations. See the [Milestone 1 acceptance matrix](milestone-0.md#milestone-1-acceptance) for the adoption fixtures. Also test doctor drift, repair, daemon down, package failures, Compose smoke test and pull. Networkless: capture before/after links/routes/forwarding/firewall/NAT; no Docker-created bridges/rules or forwarding changes; host-mode app works, no accidental default networks; confirm before declaring PVE/LMDE supported. Explicit profile migration may be deferred; refuse unsafe transitions. Doctor can later report toolkit config, cron, missing mounts, stack conventions, backup/update status without rewriting application files.

Run `sudo tests/host-vm.sh --disposable-vm CASE` from a checkout in a separate disposable Debian 13 VM for each case. Use `regular`, `networkless`, `adopt`, or `replace` to test installation through uninstall. Install the host prerequisites and `iptables` and `nftables`, and allow registry access for the BusyBox probe image. Use `profiles` on a clean console-only VM to test simulated Proxmox APT sources, display manager and login sessions, interactive selection, and unattended refusal with dry runs.

Milestone 1 was tested on Debian 13.8 amd64 VMs with Docker Engine 29.10.2, Compose 5.8.1, and the default Docker iptables backend. All four smoke cases passed. The two takeover cases were rerun with automatic detection, including plugin installation without daemon restart and interactive approval of package replacement. Package replacement upgraded Debian Docker 26.1.5 while preserving the legacy `overlay2` store and test workloads. Additional checks covered a networkless reboot with forwarding enabled, refusal to remove an unrelated APT dependent, recovery from a failed APT update and a staged interruption of legacy source conversion, retry after a conflicting subnet, and doctor with the daemon down. Derivatives, other architectures, native nftables, and replacement of a Debian installation using the containerd image store were outside this run.

A separate test on a disposable Proxmox VE 9.3.1 amd64 VM running `7.0.14-33-pve` verified that `sudo ./install.sh` selected networkless without flags. Before and after installation and container smoke tests, the VM had the same `vmbr0` bridge and port, routes, Proxmox-managed firewall rules, independent nftables rules, and IPv4 and IPv6 forwarding settings. IPv4 forwarding started and stayed enabled, while IPv6 forwarding started and stayed disabled. Docker reported only the `host` and `none` networks, and both worked with a pulled image. This run used Proxmox’s `pve-firewall` service and an independent nftables test table.

A disposable Debian 13.8 amd64 desktop VM using XFCE 4.20, LightDM, and X.Org was tested from two independent clones of the same Docker-free snapshot. Running `sudo ./install.sh` from a graphical terminal displayed the profile prompt in both clones. Selecting regular created `docker-internal` and ran a container on it. Selecting networkless left the links, routes, firewall rules, and forwarding settings unchanged and ran containers in both `host` and `none` modes. Doctor passed and the XFCE session remained active in both clones.

The same test passed on Debian 13.8 amd64 with Sway 1.10.1 and a native Wayland terminal. Both clones used the same Docker-free snapshot. Logind reported an active local Wayland session, and the generic `display-manager.service` unit was absent. The installer displayed the profile prompt in both clones. Regular created `docker-internal`, and networkless preserved links, routes, firewall rules, and forwarding. Each profile ran test containers, and doctor passed in both.
