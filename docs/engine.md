# Docker Engine on Debian 13

Use a local rootful Engine on a Debian 13 Trixie systemd host. See [installation](host.md) for the bootstrap and toolkit lifecycle. Use a trusted checkout for the commands below. Engine provisioning requires access to Debian and Docker's stable APT repositories. The installer supplies missing prerequisites. Read-only previews require jq, iproute2 and util-linux already present.

## Choose ownership

- **Engine only** installs the official Engine, CLI, containerd, Compose and Buildx on a clean host. Manage the result with Docker, systemd and APT. No Docker Kit commands, host record or monitoring setup are installed.
- **Toolkit only** leaves Engine ownership unchanged. A compatible unmanaged Engine supports ordinary operations. Source lint can run without Docker. Resolved inspection needs Compose and runtime operations need a reachable daemon. Check stack-specific prerequisites with lint.
- **Engine and toolkit** installs or explicitly adopts Docker with recommended settings. Review any package replacement and daemon restart before continuing.

```bash
sudo ./install.sh --engine-only --upstream --profile regular
sudo ./install.sh --engine-only --recommended --profile networkless
sudo ./install.sh --tools-only
sudo ./install.sh --with-engine --dry-run
sudo ./install.sh --with-engine
```

These are alternatives. Engine-only refuses an existing Engine, data directories or daemon configuration. Repeating a completed Engine-only installation therefore makes no takeover. Use `sudo docker-kit engine doctor` after installing the toolkit to review local capabilities. Use APT for subsequent package upgrades.

## Choose settings and networking

Engine-only defaults to upstream settings. An interactive run offers a choice unless a settings flag is given.

| Settings | Regular | Networkless |
|---|---|---|
| `--upstream` | Vendor defaults, no daemon file or shared bridge added | Vendor logging with network restrictions |
| `--recommended` | Bounded json-file logs and shared bridge | Bounded json-file logs with network restrictions |

Recommended logging rotates at 10m and retains three files per container. It applies to newly created containers. Networkless sets `bridge` to `none` and disables `iptables`, `ip6tables`, `ip-forward`, `ip-masq` and `userland-proxy` before first start. Use prebuilt images with host networking or disconnected mode. No Docker bridge DNS or published port translation is available. Review host listeners and firewall rules. Privileged users can still create networks explicitly.

Managed hosts reuse the recorded profile and subnet. On a new host, detected Proxmox VE (pve-manager or an enabled official PVE APT source) defaults to networkless. Regular installation there requires typing `regular` at a terminal. A graphical login or configured display manager prompts for a profile and requires explicit `--profile` in automation. Other hosts default to regular. Networkless requires a clean host. Profile migration is unsupported.

## Share a network without adopting the Engine

```bash
sudo docker-kit engine network --dry-run
sudo docker-kit engine network
```

This explicit operation requires a running local service with a default bridge. It reuses a compatible local, non-internal bridge named `docker-internal` or creates it when absent. It leaves packages, daemon settings and existing network attachments alone. To select an IPv4 subnet, add e.g. `--subnet 172.30.80.0/24` to both commands. Review LAN and VPN routes, including inactive VPNs. Creation refuses visible route conflicts for an explicit subnet. Without one, Docker allocates addresses. Reuse rejects incompatible networks and a different requested subnet.

For Netkeeper migration, inspect `docker network inspect docker-internal` locally and record its ID, subnet and attachments. Preview reuse with the expected subnet. Retire the previous provisioner using its own controls, preserving the network and workloads. Run the command again without `--dry-run` and verify the same ID. No labels or running containers need changing. On unmanaged Engines repeat the explicit command to recreate a missing bridge, supplying the intended subnet each time. No persistent allocator or background reconciliation runs.

## Adopt existing Docker

```bash
sudo docker-kit engine install --dry-run
sudo docker-kit engine install
sudo docker-kit engine repair --dry-run
```

When official Docker packages are present, the installer keeps their versions and adds any missing Compose or Buildx plugin. It recognizes the gist’s dedicated `docker.list` entry, including its space after `arch=`, backs it up, and converts it to deb822. It reuses equivalent deb822 sources and checks the actual host configuration because the gist left no installation record. Administrator settings such as the console sysctl, `yq`, and unrelated daemon settings stay in place. The host installer reuses or creates `docker-internal` without changing existing attachments or Compose files.

When daemon settings require a restart and Docker is running, interactive `docker-kit engine install` asks whether to restart Docker now. Answer yes to apply the settings immediately, including settings staged by an earlier run. Press Enter or answer no to leave the settings staged. An unattended adoption stages them by default. A stopped official Engine is still detected during toolkit installation. Starting it to complete adoption requires separate approval or `--allow-restart`. Doctor reports pending settings until Docker restarts. The restart can interrupt running containers, and Docker applies their existing restart policies. Logging defaults apply to containers created after activation.

When Debian’s `docker.io` and `docker-cli` packages are present, the installer plans to replace them with Docker’s official packages. Confirm the restart at the prompt. For unattended runs, approve downtime in the install command.

```bash
sudo docker-kit engine install --allow-restart
```

The preview lists the intended package replacement. During apply, Docker Kit refreshes package metadata and simulates the exact APT transaction before removing installed packages. The transaction selects Docker’s stable packages and refuses additional removals or changes to other installed package versions. This path requires downtime. Docker Kit records the active Docker storage path and image store and checks both after the upgrade. It supports the legacy `overlay2` and containerd `overlayfs` stores. Review application restart policies and have a recovery snapshot or backup before a package replacement. Containers, images, volumes, config, and Compose files remain on disk throughout the transaction. A custom daemon command line, ambiguous package or repository setup, or incompatible storage configuration requires administrator review.

For managed installations, preview repair before applying. Use `--defer-restart` to stage settings or `--allow-restart` to approve downtime. Neither toolkit repair nor toolkit removal changes Engine ownership. The separate pre-existing `sudo docker-kit engine uninstall --dry-run` previews removal of managed official packages only. Applying it without the preview flag requires confirmation or explicit `--yes`, stops Docker and preserves data, daemon configuration and repository settings. Unmanaged hosts refuse this operation.

## Recovery

Check `systemctl status docker.service docker.socket`, `journalctl -u docker.service` and `dpkg --audit`. Review any failed transaction before native APT recovery. Leave first-start guards in place and retry with the original settings, profile and subnet. Interrupted Engine-only setup keeps recovery files under `/var/lib/docker-kit-engine-setup` until completion. Managed installation keeps records in `/var/lib/docker-kit/host`, including original daemon and legacy repository files when changed. If replacement reports a storage mismatch, inspect the recorded and active paths before recreating workloads. Recover from the host snapshot or original configuration and matching packages.
