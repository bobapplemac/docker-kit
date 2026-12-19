# Installer and docker-kit

## Starting point

The [Milestone 0 review](milestone-0.md) records the exact revision of Andrew J. Moore’s Debian installer, its behavior, and the proposed implementation and test plan for this contract.

## Install on Debian 13

Use Debian 13 Trixie, root or sudo, Bash, GNU tar, curl and CA certificates. The Engine requires systemd and access to Docker's APT repository. Docker Kit installs missing prerequisites from Debian with APT. These include jq, iproute2, util-linux, curl, ca-certificates, python3, python3-yaml and acl. A minimal host without Python first needs the bootstrap's Python installation.

```bash
curl -fsSL https://raw.githubusercontent.com/bobapplemac/docker-kit/main/install.sh | bash
```

The streamed installer uses one main archive and reads prompts from the controlling terminal. Run a trusted checkout's `./install.sh` instead to use the actual local files. Both routes run the same installer. A fresh host offers the toolkit and Engine together, toolkit alone or cancellation. With Docker present, toolkit alone is the default. Review adoption before choosing it. Existing installations offer update or repair, verification and Engine review. Without a terminal the installer installs or refreshes the toolkit only. Use explicit arguments in automation.

```bash
curl -fsSL https://raw.githubusercontent.com/bobapplemac/docker-kit/main/install.sh | bash -s -- --tools-only
sudo ./install.sh --with-engine --profile regular
sudo docker-kit engine install --dry-run
sudo docker-kit doctor --check
```

For a previously published development installation, rerun the bootstrap once. Its protected checksums identify managed commands in `/usr/local/sbin`. The installer verifies their replacements before removing the old files. Change absolute command paths in operator schedules to `/usr/local/bin` and clear shell command caches with `hash -r`. Unrecorded files, unexpected links, conflicting ownership or unsafe directory permissions need manual review.

### Files and settings

| Path | Purpose |
|---|---|
| `/usr/local/bin/docker-*` | Five commands, mode 0755 |
| `/usr/local/lib/docker-kit/*.py` | Interpreter-invoked Python implementation, mode 0644 |
| `/usr/local/share/docker-kit/rules.json` | Installed machine-readable catalog |
| `/etc/docker-kit.yaml` | Optional operator settings |
| `/var/lib/docker-kit/installed.json` | Public receipt with no operator configuration |
| `/var/lib/docker-kit/tools` | Protected integrity record and preserved edits |
| `/var/lib/docker-kit/in-progress.json` | Private evidence during publication |
| `/var/lib/docker-kit/host`, `monitor` | Separate Engine and monitoring records |

Initial installation creates a commented reference. Missing, empty and commented YAML use built-in defaults. Set `stack_root: /srv/docker` to use a dedicated, existing root-owned directory instead of `/opt`. Use an absolute path with real directory components protected against group or other writes. Changing it moves no data. Protect the file with `chmod 600 /etc/docker-kit.yaml` **before** adding [monitor settings](monitor.md). If the YAML is absent on migration, the installer imports protected `/etc/docker-kit/monitor.json` and leaves the original intact. Review and archive that original separately to avoid a future reimport. Existing YAML stays operator-owned. If inaccessible, use an explicit source path with `lint --source` or run discovery as an authorized user.

Run `sudo tests/bootstrap-vm.sh --disposable-vm` on a fresh Debian 13 VM to verify both toolkit installation routes and self-updates. The streamed install and self-update tests use a local archive fixture. See the [Quick Start](../README.md#quick-start) for streaming from `main` or testing from a checkout.

If a checkout preview reports missing prerequisites, run `sudo ./install.sh --tools-only` before retrying the preview. The preview itself is read-only.

When you omit `--profile`, the installer chooses in this order.

1. A Docker Kit host keeps its recorded profile and subnet.
2. A Proxmox VE host defaults to networkless. The installer checks for an enabled official Proxmox VE APT source or the `pve-manager` package. Repository detection reads local configuration without refreshing APT. [Proxmox VE repository formats and URLs](https://github.com/proxmox/pve-docs/blob/master/pve-package-repos.adoc)
3. A desktop prompts for regular or networkless. A configured systemd display manager or a local X11 or Wayland login counts as a desktop. For unattended desktop installs, supply `--profile`. [systemd display manager unit](https://freedesktop.org/software/systemd/man/latest/systemd.special.html#display-manager.service) · [systemd login session properties](https://www.freedesktop.org/software/systemd/man/latest/org.freedesktop.login1.html)
4. A console-only Debian host defaults to regular.

Use `--profile regular` or `--profile networkless` to override detection on a new installation. Regular on a new Proxmox host requires typing `regular` at a terminal. Networkless requires a clean host. An existing Docker installation can be taken over with the regular profile. For regular, optionally use `--subnet 172.30.80.0/24` with a subnet suited to the host and LAN. Run `./install.sh --help` or `docker-kit --help` to see all commands and options. Engine upgrades remain an explicit administrator operation through APT.

## Update Docker Kit

```bash
docker-kit update --check
docker-kit update --check --json
sudo docker-kit update
sudo docker-kit update --yes
```

Checks work without root. They fetch one main archive, inspect the fixed component list without executing candidate code and compare actual installed bytes. A successful inspection exits zero even with changes. JSON includes `installed`, `available`, `changed_components` and `update_available`. The installed receipt describes the last successful publication. The changed list uses current disk contents, including missing files and edits under unchanged revisions.

The receipt records script revisions, ruleset, UTC installation time and component SHA-256 hashes. Its digest hashes sorted logical paths, a tab, the corresponding lowercase SHA-256 and a newline per component. A 40-character lowercase hexadecimal Git commit in archive PAX metadata identifies the observed upstream snapshot when available. Checkout installations use no commit claim. Documentation-only upstream changes leave installed files and receipt untouched. These measures detect differences and describe provenance. They cannot authenticate a compromised upstream. Installation trusts the selected source and HTTPS transport.

Review the preview and confirm to apply. Ordinary `--yes` refuses local edits. Run interactively without it to inspect differences and preserve originals under `tools/saved-*` before replacement. The default cancels. Always protect terminal output when inspecting local code. Toolkit updates leave Docker Engine, Compose, workloads and network settings alone. The fixed list of components and dependencies belongs to the installer. Use the bootstrap if a future release changes that list.

## Validate Compose stacks

Use [docker-kit lint](lint.md) for stack diagnostics, inventory and operational readiness. Doctor checks the host independently.

## Engine installation requirements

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
sudo docker-kit doctor --check
sudo docker-kit doctor --json
sudo docker-kit doctor --repair --yes
sudo docker-kit engine doctor
sudo docker-kit engine repair --dry-run
sudo docker-kit uninstall --dry-run
sudo docker-kit uninstall --purge
```

Doctor checks protected installation records, files, dependencies, configuration and a managed Engine. With a terminal it offers review or repair. `--check` and `--json` only inspect. An unhealthy installation returns nonzero. `--repair` previews a refresh from main, which can also upgrade toolkit components. Use `--yes` to approve deterministic replacements and missing packages. Correct invalid operator settings by hand. Reconcile infrastructure separately with `docker-kit engine repair`. Review the preview before approving any restart with `--allow-restart`, or stage changes with `--defer-restart`.

Toolkit uninstall requires confirmation or `--yes`. It removes verified components and their installation records. `--purge` also removes the recognized YAML. Both retain Debian prerequisites, preserved edits, legacy configuration, host and monitoring state, Docker, volumes, stacks and backups. Docker Kit installs no service or scheduled job of its own. Check operator-managed schedules for obsolete references. The separate existing `docker-kit engine uninstall` removes managed official Engine packages after explicit approval and stops Docker. Review `docker-kit engine uninstall --dry-run` first.

## Recover from a failed run

Toolkit maintenance coordinates with host operations through a nonblocking lock on the existing `/var/lib` directory. Retry after other operations finish. The installer records accepted hashes and the target hashes before replacing individual files atomically. The private marker blocks installed stack operations until verification and record publication succeed. Run `sudo docker-kit doctor --repair` or rerun the curl bootstrap if commands, Python or private modules are broken. Do not delete the marker. A changed file outside the accepted hashes still requires interactive preservation. If protected evidence is missing or contradictory, verify ownership and archive ambiguous files before retrying. Never reconstruct authority from the public receipt.

- Check the reported stage and run `systemctl status docker.service docker.socket` and `journalctl -u docker.service`. Retry the Docker host install with the original profile after correcting the problem.
- If installation stopped after writing a first-start guard, leave the toolkit’s systemd drop-ins in place until the retry has validated and published the daemon config. They keep package or boot activation from starting Docker with the wrong profile. A failed package transaction may need administrator recovery before retrying. For replacement, check `dpkg --audit` and review the package transaction before using native APT recovery commands.
- Adoption backs up the original legacy source to `/var/lib/docker-kit/host/docker.list.original` before conversion. If interrupted in between, rerunning uses that backup to finish the conversion. A backup of an existing changed daemon config is stored as `daemon.json.original` in the same directory.
- Replacement retains the previous storage settings and checks the active store on the new daemon. If it reports a mismatch, inspect the recorded and active paths before recreating workloads. Recover using the host snapshot or the original configuration and matching packages.

## Acceptance

Milestone D guest checks covered the published bin-only installation and protected monitor JSON migration, fresh toolkit-only setup, streamed and checkout installs, regular Engine setup and profile detection fixtures. The bootstrap suite uses a local archive in place of codeload. It exercises both commit evidence paths, unchanged and changed content, malformed archives, unprivileged checks, saved edits, a killed publication, dependency recovery and safe purge. A separate existing-Engine guest kept its daemon invocation, running BusyBox container, named volume and legacy configuration through toolkit installation and purge. Earlier adoption and networkless results below are historical.

Disposable Debian 13 VM: clean install and repeat, adopt a running gist-style installation and repeat, confirm preview is read-only, check package and workload preservation through adoption and uninstall, and test interrupted adoption and refusal of ambiguous legacy configurations. See the [Milestone 1 acceptance matrix](milestone-0.md#milestone-1-acceptance) for the adoption fixtures. Also test doctor drift, repair, daemon down, package failures, Compose smoke test and pull. Networkless: capture before/after links/routes/forwarding/firewall/NAT; no Docker-created bridges/rules or forwarding changes; host-mode app works, no accidental default networks; confirm before declaring PVE/LMDE supported. Explicit profile migration may be deferred; refuse unsafe transitions. Doctor can later report toolkit config, cron, missing mounts, stack conventions, backup/update status without rewriting application files.

Run `sudo tests/host-vm.sh --disposable-vm CASE` from a checkout in a separate disposable Debian 13 VM for each case. Use `regular`, `networkless`, `adopt`, or `replace` to test installation through uninstall. Install the host prerequisites and `iptables` and `nftables`, and allow registry access for the BusyBox probe image. Use `profiles` on a clean console-only VM to test simulated Proxmox APT sources, display manager and login sessions, interactive selection, and unattended refusal with dry runs.

Milestone 1 was tested on Debian 13.8 amd64 VMs with Docker Engine 29.10.2, Compose 5.8.1, and the default Docker iptables backend. All four smoke cases passed. The two takeover cases were rerun with automatic detection, including plugin installation without daemon restart and interactive approval of package replacement. Package replacement upgraded Debian Docker 26.1.5 while preserving the legacy `overlay2` store and test workloads. Additional checks covered a networkless reboot with forwarding enabled, refusal to remove an unrelated APT dependent, recovery from a failed APT update and a staged interruption of legacy source conversion, retry after a conflicting subnet, and doctor with the daemon down. Derivatives, other architectures, native nftables, and replacement of a Debian installation using the containerd image store were outside this run.

A separate test on a disposable Proxmox VE 9.3.1 amd64 VM running `7.0.14-33-pve` verified that `sudo ./install.sh` selected networkless without flags. Before and after installation and container smoke tests, the VM had the same `vmbr0` bridge and port, routes, Proxmox-managed firewall rules, independent nftables rules, and IPv4 and IPv6 forwarding settings. IPv4 forwarding started and stayed enabled, while IPv6 forwarding started and stayed disabled. Docker reported only the `host` and `none` networks, and both worked with a pulled image. This run used Proxmox’s `pve-firewall` service and an independent nftables test table.

A disposable Debian 13.8 amd64 desktop VM using XFCE 4.20, LightDM, and X.Org was tested from two independent clones of the same Docker-free snapshot. Running `sudo ./install.sh` from a graphical terminal displayed the profile prompt in both clones. Selecting regular created `docker-internal` and ran a container on it. Selecting networkless left the links, routes, firewall rules, and forwarding settings unchanged and ran containers in both `host` and `none` modes. Doctor passed and the XFCE session remained active in both clones.

The same test passed on Debian 13.8 amd64 with Sway 1.10.1 and a native Wayland terminal. Both clones used the same Docker-free snapshot. Logind reported an active local Wayland session, and the generic `display-manager.service` unit was absent. The installer displayed the profile prompt in both clones. Regular created `docker-internal`, and networkless preserved links, routes, firewall rules, and forwarding. Each profile ran test containers, and doctor passed in both.
