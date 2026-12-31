# Docker Engine on Debian 13

Use a local rootful Engine on a Debian 13 Trixie systemd host. See [installation](host.md) for the bootstrap and toolkit lifecycle. Use a trusted checkout for the commands below. Engine provisioning requires access to Debian and Docker's stable APT repositories. The installer supplies missing prerequisites. Previews require Python 3, jq, iproute2 and util-linux. Install Debian python3-yaml for managed previews.

## Choose ownership

- **Engine only** installs the official Engine, CLI, containerd, Compose and Buildx on a clean host. Manage the result with Docker, systemd and APT. It installs no public commands, Engine management grant or monitoring. Networkless includes its required authorization component.
- **Toolkit only** leaves Engine ownership unchanged. A compatible unmanaged Engine supports ordinary operations. Source lint can run without Docker. Resolved inspection needs Compose and runtime operations need a reachable daemon. Check stack-specific prerequisites with lint.
- **Engine and toolkit** installs or explicitly adopts Docker with recommended settings. Review any package replacement and daemon restart before continuing.

```bash
sudo ./install.sh --engine-only --upstream --profile regular
sudo ./install.sh --engine-only --recommended --profile networkless
sudo ./install.sh --tools-only
sudo ./install.sh --with-engine --dry-run
sudo ./install.sh --with-engine
```

These are alternatives. Engine-only refuses an existing Engine, data directories or daemon configuration. Repeating a completed Engine-only installation therefore makes no takeover. Use `sudo docker-kit engine doctor` after installing the toolkit to review local capabilities. Add `--json` for `docker-kit.engine/1` with observations, issues and bridge ownership. Use APT for subsequent package upgrades.

## Choose settings and networking

Engine-only defaults to upstream settings. An interactive run offers a choice unless a settings flag is given.

| Settings | Regular | Networkless |
|---|---|---|
| `--upstream` | Vendor defaults, no daemon file or shared bridge added | Vendor logging with network restrictions |
| `--recommended` | Bounded json-file logs and shared bridge | Bounded json-file logs with network restrictions |

Recommended logging rotates at 20m and retains five files per container. See [logging](#logging-and-activation). [Networkless](networkless.md) requires explicit `host` or `none` networking and rejects Docker-managed networks and port publication. Use the same explicit choices for build steps. A host-side authorization component enforces this profile even after toolkit removal. Earlier restrictive installations need a [clean transition](networkless.md#start-clean).

Managed hosts reuse the recorded profile. The shared bridge has its own assignment and approval. On a new host, detected Proxmox VE (PVE packages, installation paths or an enabled official PVE APT source) defaults to networkless. An inconclusive APT check stops regular provisioning. Regular installation on PVE requires typing `regular` at a terminal. A graphical login or configured display manager prompts for a profile and requires explicit `--profile` in automation. Other hosts default to regular. Networkless requires a clean host. Profile migration is unsupported.

## Share a network without adopting the Engine

```bash
sudo docker-kit engine network --dry-run
sudo docker-kit engine network
```

A fresh managed regular install proposes this bridge unless you pass `--skip-network`. The separate command works on a running independent local Engine with a default bridge. It never changes the daemon or moves a container. Engine-only recommended provisioning creates a native bridge without a toolkit grant or YAML. Record the address yourself in that case.

Docker Kit checks visible IPv4 addresses, peers, gateways, routes across tables and Docker allocations. The preferred `172.23.10.0/24` falls back to the first free /24 in ascending order within `172.16.0.0/12`. The first usable address is the gateway. MTU is 1500 and IPv6 is disabled on the shared bridge. An ambiguous route, conflicting assignment or exhausted pool can prevent creation. Inspect `ip -4 address`, `ip -4 route show table all` and `docker network ls`. Check policy routing, inactive VPNs, remote subnets and upcoming allocations yourself. Creation gets a second review against the running daemon, which can allocate its own default bridge after a fresh preview.

Choose a private CIDR in advance with `--subnet 172.30.80.0/24` or set the following in `/etc/docker-kit.yaml`. Automatic fallback never uses 10/8 or 192.168/16. A deliberately selected private subnet with enough addresses may be outside the automatic pool.

```yaml
network:
  subnet: 172.30.80.0/24
```

For an existing `docker-internal`, review `docker network inspect docker-internal` and `docker ps -a`. Accept with the interactive prompt or `sudo docker-kit engine network --adopt-network ID` using the reviewed full ID or at least its first 12 characters. Adoption preserves the native ID, labels, subnet and endpoints. Check any custom options. A compatible bridge uses local scope, ordinary inter-container communication, one default IPv4 IPAM allocation and the stated MTU and gateway. Internal, IPv6, ambiguous or incompatible networks need native review.

The manager appends a missing subnet block when safe and stores the accepted ID and settings digest separately. Use doctor and the same network preview for repair. A missing standard bridge may be recreated at its **recorded** subnet. Review stopped and created consumers, static addresses, DNS and application trust settings before using a new ID. A conflict stops recreation. Custom or labelled bridges require manual recreation. A changed identity or settings require fresh acceptance. Docker Kit never deletes a conflicting bridge or changes its address. Native prune or Compose teardown can still remove an idle network.

**To replace deliberately**, identify all consumers first. Retire or reconfigure them in a maintenance window. Release bridge management, preserve your original settings, remove only the reviewed native network after checking endpoints and provision the intended native replacement. Adjust `network.subnet`, preview and accept its new ID. Verify application proxy allowlists, firewall rules, routes, aliases, static addresses and service access before resuming normal operation.

### Retire Netkeeper

1. Record the network ID, address plan, labels, driver options and attached applications. Inspect the original controller project. A `com.docker.compose.project` label can mean a later `docker compose down` on that project deletes the idle bridge.
2. Keep compatible networks. Confirm that application projects treat the bridge as [external](../standards/compose.md). Review adoption while they are running. Check actual traffic and the unchanged ID.
3. Disable controller automation. In the old project, selectively stop and remove only the keeper service with `docker compose stop SERVICE` and `docker compose rm SERVICE`. Retire the old project without tearing down the shared network. Recheck endpoints and traffic. Docker persists the bridge independently.
4. For an incompatible bridge, plan administrator-led replacement as above. Preserve the old project definition for reference and avoid invoking its teardown against the replacement.

## Adopt existing Docker

```bash
sudo docker-kit engine install --dry-run
sudo docker-kit engine install
sudo docker-kit engine repair --dry-run
```

For the regular profile, use the commands above. To regain management of a running, previously commissioned networkless Engine, explicitly include `--profile networkless` in both install commands. Docker Kit must verify the retained policy first. No deployment is converted between profiles.

When official Docker packages are present, the installer keeps their versions and adds any missing Compose or Buildx plugin. It recognizes the gist’s dedicated `docker.list` entry, including its space after `arch=`, backs it up, and converts it to deb822. It reuses equivalent deb822 sources and checks the actual host configuration because the gist left no installation record. Administrator settings such as the console sysctl, `yq`, and unrelated daemon settings stay in place. Adoption leaves an independent bridge alone by default. Review that separately or use `--adopt-network ID` for a compatible bridge. Use `--skip-network` for separate Engine maintenance on a host with managed networking.

## Logging and activation

The managed target is `json-file` at `20m` × 5. Express deliberate changes in `/etc/docker-kit.yaml`. Each field is optional.

```yaml
engine:
  logging:
    max_size: 50m
    max_file: 7
```

Use a positive integer followed by `k`, `m` or `g` for size and a positive integer for the count. In `daemon.json` Docker expects both values as strings. Compression needs at least two files. A different driver or unsupported options require manual reconciliation. Driver validation at container startup can reject settings that `dockerd --validate` accepts. Keep custom unit arguments, ACLs and unrecognized options under native administration. Review validated operator-owned settings before activation.

Doctor compares current defaults plus explicit overrides to the file on disk. It reports the active driver and observed [container logging](https://docs.docker.com/engine/logging/configure/). Docker info does not expose active rotation limits. File timestamps can suggest changes since startup. Inspect a deliberately created container without logging overrides to sample the loaded defaults. Docker's [json-file settings](https://docs.docker.com/engine/logging/drivers/json-file/) affect new containers. Existing ones retain their earlier values, including explicit overrides, across restarts. Inspect `docker inspect -f '{{json .HostConfig.LogConfig}}' NAME` locally and check the original Compose logging section before deliberately recreating anything. Identical observed settings do not prove their origin. Docker Kit never recreates an application to change logging.

**From r23 and earlier** run `sudo docker-kit doctor --check` after updating the toolkit. Existing `10m` × 3 settings remain on disk. To keep them, set both overrides. Otherwise preview `sudo docker-kit engine repair --dry-run`. Earlier explicit subnets guide migration if no YAML assignment exists. Review the existing network separately to establish bridge authority. A settings file alone never establishes management.

When a running daemon needs changes or activation, interactive install or repair offers **Apply and restart**, **Write for next restart**, or **Cancel**. Enter cancels. Unattended callers must pass `--allow-restart` or `--defer-restart`. The latter leaves the service running and the changed file ready for the next start, including a reboot or a package-triggered restart. Docker Kit schedules nothing. Review active workloads, mounts and restart policies first. After a separate native restart, confirm the new service and settings with doctor and run `engine repair` to settle any remaining activation records before package removal.

**Keep existing workloads running for the review.** Docker Kit checks [live storage](checks.md#engine-maintenance) before publishing even deferred settings. If Docker is already stopped, verify the correct disks, mounts, daemon configuration and restart policies before a deliberate native start. No flag waives this check. A running socket unit alone can activate a stopped daemon on contact. Use `systemctl status docker.service docker.socket` before trying native Docker commands.

When Debian’s `docker.io` and `docker-cli` packages are present, the installer plans to replace them with Docker’s official packages. Confirm the restart at the prompt. For unattended runs, approve downtime in the install command.

```bash
sudo docker-kit engine install --allow-restart
```

The preview lists the intended package replacement. During apply, Docker Kit refreshes package metadata and simulates the exact APT transaction before removing installed packages. The transaction selects Docker’s stable packages and refuses additional removals or changes to other installed package versions. This path requires downtime. Docker Kit records the active Docker storage path and image store and checks both after the upgrade. It supports the legacy `overlay2` and containerd `overlayfs` stores. Review application restart policies and have a recovery snapshot or backup before a package replacement. Containers, images, volumes, config, and Compose files remain on disk throughout the transaction. A custom daemon command line, ambiguous package or repository setup, or incompatible storage configuration requires administrator review.

For managed installations, preview repair before applying. Use `--defer-restart` to stage settings or `--allow-restart` to approve downtime. Ordinary toolkit repair, update and uninstall all preserve management. Purge releases it.

## Release management

```bash
sudo docker-kit engine release --dry-run
sudo docker-kit engine release
sudo docker-kit engine network --release --dry-run
sudo docker-kit engine network --release
```

Choose either responsibility independently. Review before using `--yes`. Releasing the Engine leaves the daemon running, the packages, repositories, settings, containers and data intact, and any independent bridge grant in place. Releasing a bridge leaves the network and subnet in place. Neither release undoes previous configuration. Protected copies of earlier files remain in `saved-*` under `/var/lib/docker-kit/host`. Deliberately adopt again to regain the selected authority.

Ordinary toolkit removal preserves both grants for reinstallation. [Purge](host.md#doctor-repair-and-uninstall) relinquishes both and removes the host YAML. Unresolved installation or activation evidence can prevent release and purge. Resolve it before removing your recovery tools.

## Package removal

`sudo docker-kit engine uninstall --dry-run` lists the five managed official packages, versions and architectures. Review any shared users of Docker, containerd or runc. An extra containerd namespace, detected competing consumer, separate rootless extras, mixed installation or incomplete package state requires manual review. Local observations cannot prove exclusive use. If unsure, keep the packages.

Applying the same command without `--dry-run` requires typing `uninstall` or explicitly passing `--yes`. It stops Docker and removes the five packages. This retires both grants. Data, APT settings, recorded subnet and toolkit remain. The daemon file stays in place. After managed removal of an enforced Engine, the installer retires the authorization component and removes only its registration. The remaining six settings alone cannot provide enforcement on a later native reinstall. No automatic dependency cleanup runs. On both removal and Debian replacement, Docker Kit checks the actual APT transaction immediately before dpkg. An additional package action, changed version or unavailable proof stops authorization. Check `dpkg --audit`, review package owners and inspect the proposed changes with native `apt-get -s` if the host needs other work.

**Upgrading from r22 or earlier.** The toolkit update leaves Engine records alone. A managed installation without an exact package grant can continue using Docker. To authorize managed removal later, review `sudo docker-kit engine install --dry-run` first. Run the separate install only if you intend to confirm management and accept the proposed settings. Independent installations can use native APT.

## Recovery

Check `systemctl status docker.service docker.socket`, `journalctl -u docker.service` and `dpkg --audit`. Leave first-start guards in place. For interrupted [networkless provisioning](networkless.md#repair-authorization), preserve the first-start guards and recover under administrator control. An interrupted clean regular install can be retried with the original settings, profile and subnet while the guards are intact and the host has no activated storage. Interrupted Engine-only setup keeps recovery files under `/var/lib/docker-kit-engine-setup` until completion. Managed installation keeps records in `/var/lib/docker-kit/host`, including original daemon and legacy repository files when changed.

If package replacement was interrupted after removal began, preserve the records and guard files. Verify both storage roots, the original image store and every affected mount before attempting native recovery. Review installed versions and package state separately. Restore the original host snapshot or reconcile the storage, configuration, units and matching packages under administrator control. A package transaction can leave partial changes. Never discard a guard or start Docker just to clear an error.

**Failed activation.** Keep the service and socket from starting unexpectedly. Inspect unit overrides, the journal, storage and the effective daemon file. `daemon.json.original` saves the first existing administrator file. `daemon-was-absent` records original absence. `daemon.json.previous` saves the bytes immediately before a replacement, which could themselves be a deferred change. Compare `sha256sum /etc/docker/daemon.json` to `daemon-target` and `systemctl show docker -p InvocationID` to `restart-from` under the protected host directory. Never infer that the previous file is safe to start. Docker Kit performs no second restart or automatic rollback.

After correcting the cause, validate the intended file with the actual unit flags, verify the backing stores, storage identity and mounts independently, and authorize a native start only when safe. For a matching target and verified new invocation, rerun repair or finish the original incomplete install. An interrupted publication, restored older file or inconsistent marker pair requires manual review. Preserve copies of both the host directory and daemon settings. Restore a known matching snapshot or reconcile the intended on-disk and active settings under administrator control. Only after independently proving that no staged change remains should the administrator archive both obsolete activation markers together outside the active directory. Never remove ownership, package or startup-guard evidence to force a retry.
