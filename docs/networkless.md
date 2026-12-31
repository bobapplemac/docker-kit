# Networkless Docker

Choose this profile for **trusted workloads** on a Debian 13 infrastructure host with administrator-managed networking. It keeps Docker from setting up a default bridge, port translation, forwarding or firewall rules and rejects requests for managed container networking. An application using `host` can reach the host network. If you give it privileges such as `NET_ADMIN` it can change that network. You remain responsible for listeners, access controls and privileged software.

Choose [regular Docker](engine.md) for ordinary bridge networks, container DNS, port publication, shared namespaces or Swarm. Profiles cannot be switched in place.

## Start clean

Take a recoverable host snapshot. Arrange console access on a hypervisor. Verify working mounts, existing routes, host and guest connectivity, firewall rules and forwarding settings. Check custom units, boot scripts, maintenance automation and any separate container runtimes. Use an existing OS with **no Docker or containerd installation or history**. A missing storage mount can hide an old installation. The installer refuses uncertain state.

From a trusted checkout, preview and then apply one installation choice.

```bash
sudo ./install.sh --with-engine --profile networkless --dry-run
sudo ./install.sh --with-engine --profile networkless
sudo docker-kit doctor --check
```

To install just Docker, substitute `--engine-only` for `--with-engine`. Both upstream and recommended settings include enforcement. The [curl bootstrap](host.md#install-on-debian-13) takes the same options after `bash -s --`. Detected Proxmox VE defaults to networkless. Regular networking there requires typing `regular` on a terminal after reviewing the consequences. If detection is inconclusive, resolve it before enabling ordinary networking. Tools-only installation remains available.

Commissioning checks the default storage roots, mounts, runtime processes, service masks, direct local launchers, existing configuration and `docker0`. It protects the service and activation socket during package installation. It then verifies the authorization files, service configuration, effective worker responses and restricted daemon file before first start. It checks the running Engine before reporting success.

**Leave old storage intact.** A previous restrictive installation, including r22–r24, lacks mandatory authorization. Updating the tools will surface this condition in doctor and leave the Engine alone. Plan a clean replacement host or a separately reviewed rebuild. Inventory dependencies, verify independent backups, reproduce the network and storage prerequisites and restore application data and images. Use [restore](backup-restore.md) and review each stack before activating it. Never copy historical Docker or containerd metadata into the commissioned roots. Docker can restore old networks and restart workloads internally before checking authorization.

## Run workloads

```bash
docker run --rm --network none busybox:1.37 ls /sys/class/net
docker run --rm --network host busybox:1.37 ip route
```

For Compose give **every** service, including jobs and optional profiles, an explicit mode. Omit `ports`, `networks` and links. Check for collisions and restrict bind addresses in the application itself. Omit the usual `host.docker.internal:host-gateway` entry. Without a default bridge Docker may have no gateway address to substitute. In host mode a service can reach a host listener on loopback.

```yaml
name: tools

services:
  tools:
    image: busybox:1.37
    command: ["ip", "route"]

    network_mode: host


  tools-check:
    image: busybox:1.37
    command: ["ls", "/sys/class/net"]

    network_mode: none
```

Requests to create networks or attach containers are rejected before execution. This includes implicit Compose networks, bridge, macvlan, ipvlan, external networks and `container:` or `service:` sharing. Network listing, inspection, disconnect and removal are available subject to Docker's own constraints. Ordinary image, local volume and container operations remain available. Swarm writes, managed plugin changes, checkpoint imports and unknown write operations are outside the supported API.

Authorization applies to each request. A rejected Compose project can leave volumes or containers from earlier requests. Check `docker compose ps -a` and `docker volume ls` before retrying. Preserve data. Use `docker-kit lint STACK --resolved` on trusted installed files for advance warning. Source-only lint makes no host claim. A waiver cannot enable deployment or satisfy restore-start checks.

## Build images

Choose the network for `RUN` separately from the final service. Default execution can fail with `network bridge not found`. Prefer the integrated builder.

```bash
docker build --network=none .
docker build --network=host .
```

```yaml
services:
  compiler:
    build:
      context: .
      network: host

    network_mode: none
```

- The build networking choice covers supported execution steps. Image pulls, remote contexts, caches and other build inputs can still use the network. `none` alone cannot establish an offline supply chain.
- Docker Kit uses Docker's [authorization interface](https://docs.docker.com/engine/extend/plugins_authorization/). Internal BuildKit operations and upgraded sessions are outside per-step REST authorization. An implicit build can succeed if no step needs a network. The legacy HTTP build route requires a tar request and an explicit mode.
- A separate Buildx `docker-container` worker must itself be created with an explicit network, for example `docker buildx create --driver docker-container --driver-opt network=none --name isolated`. Its ability to acquire inputs may then be limited. Treat a privileged worker and its execution policy as administrator-managed software. Remote builders follow their own hosts' policies.

## Check the host

Use `sudo docker-kit doctor --check` or `sudo docker-kit engine doctor --json`. Doctor distinguishes management, file integrity, store identity, startup and reload controls, worker responsiveness and actual live authorization. It sends synthetic write decisions only to the worker. On a running Engine it expects an ordinary version GET to succeed and a marked version GET to be denied by this plugin. This can leave an expected denial in the Docker journal. No diagnostic network is created. Monitoring uses ordinary inventory and reports a missing authorization service as one host incident.

Without the toolkit, inspect the following as root. Verify mount identities and unit overrides first. The checksum list is local integrity evidence. Trust the host and the installation source.

```bash
systemctl status docker.service docker.socket docker-kit-networkless.{socket,service}
systemctl cat docker.service docker-kit-networkless.{socket,service}
journalctl -b -u docker.service -u docker-kit-networkless.socket -u docker-kit-networkless.service
sha256sum -c /var/lib/docker-kit-networkless/SHA256SUMS
```

Only if Docker is already running and responding, check `docker info --format '{{json .Plugins.Authorization}}'` for `["docker-kit-networkless"]` and `docker network ls` for just `host` and `none`. Ordinary Docker commands may activate a stopped daemon. Compare `ip -br link`, `bridge link`, `ip -br addr`, both families of `ip route show table all` and `ip rule`, forwarding sysctls, `iptables-save`, `ip6tables-save` and `nft list ruleset` against the administrator's baseline. Recheck after reboot and after package upgrades. Confirm actual management and guest traffic.

## Repair authorization

**Docker API requests may fail or stall while running applications continue.** Check the host directly. Leave a functioning Engine running. Never remove authorization from the daemon file as an outage workaround. Avoid logging secrets in request URLs and build arguments. Docker itself can log rejected requests.

1. Verify the preceding checks. If only a process failed, allow systemd to restart it. After resolving a rate limit or an unavailable listener, use the following host-side commands with intact files and normal unit dependencies.

   ```bash
   sudo systemctl reset-failed docker-kit-networkless.socket docker-kit-networkless.service
   sudo systemctl restart docker-kit-networkless.socket docker-kit-networkless.service
   sudo /usr/bin/python3 -IB /usr/local/libexec/docker-kit-networkless.py --preflight
   ```

2. For missing files or an interrupted component update, use `sudo docker-kit doctor --repair` with intact tools, or the bootstrap independently of the Docker API and toolkit. The latter uses the current main revision. Its preview lists file changes only. Applying verifies the worker and may rebind its socket even with no file changes. From a trusted checkout use `sudo ./install.sh --repair-networkless --dry-run` and then apply without `--dry-run`.

   ```bash
   curl -fsSL https://raw.githubusercontent.com/bobapplemac/docker-kit/main/install.sh | bash -s -- --repair-networkless --dry-run
   curl -fsSL https://raw.githubusercontent.com/bobapplemac/docker-kit/main/install.sh | bash -s -- --repair-networkless
   ```

   Review and preserve local edits before deliberately using `--replace-modified`. Repair may restart the authorization units, temporarily interrupting API requests. It does not start Docker, remove authorization, replace storage identities or rewrite the daemon configuration. Verify the running Engine separately. If the toolkit updated but component publication failed, resolve the cause and repeat the update or use the bootstrap.
3. If storage identity, installation records, daemon settings or service configuration are uncertain, preserve the records. Reconcile mounts and restore known-good matching files from the host backup. Never invent a new receipt. Keep stopped workloads down until the [Engine recovery checks](engine.md#recovery) pass. Verify authorization and review actual resources before repeating failed operations.

For an interrupted **initial** networkless installation, preserve `block-start`, unit drop-ins and setup records. Review `dpkg --audit`, the journal and both storage roots. Do not retry as a new installation or remove the guards to force startup. Restore a known-good pre-install host snapshot or complete a reviewed native recovery. Component repair alone cannot establish a clean initial installation.

## Ownership and limits

The authorization component ships in Docker Kit and belongs to the selected Engine profile. Its standalone program in `/usr/local/libexec/docker-kit-networkless.py` uses Debian's system Python. Keep the socket and service under `/etc/systemd/system`, both `docker.service.d` drop-ins, the protected `/var/lib/docker-kit-networkless` records and the restricted daemon configuration together. The five public tools can all be absent.

- Use normal APT upgrades. The supported path uses rootful Docker CE with its standard systemd units, default storage locations and the default firewall backend. No package pin or permanent APT hook is required. Recheck after updates. Future upstream behavior can change.
- Toolkit uninstall, purge and [release](engine.md#release-management) retain enforcement. Reinstalling the tools leaves an independent Engine independent. To adopt a healthy previously commissioned Engine, select the installer's Engine review and confirm the networkless plan or preview `sudo docker-kit engine install --profile networkless --dry-run` and then repeat without `--dry-run`. This requires matching enforcement evidence and active authorization. Review logging changes and activation separately.
- [Managed package removal](engine.md#package-removal) retires the worker and authorization registration after removing Docker. It retains application data and the six restrictive daemon settings. A subsequent native package installation would **lack enforcement**. Plan a clean transition. Native package removal outside Docker Kit leaves local policy files for the administrator to review.
- Use the supplied systemd startup path and `systemctl reload docker.service` for supported reloads. Verify the resulting state. A direct SIGHUP, manually launched daemon, replacement service definitions, loss of both drop-ins, custom boot scripts, copied store contents or privileged host changes can bypass these checks. Keep local systemd overrides and storage stable during maintenance. The guards cannot establish the history of bytes copied into an unchanged directory.
- Docker Kit disables the default bridge (`bridge: none`) and sets `iptables`, `ip6tables`, `ip-forward`, `ip-masq` and `userland-proxy` to false. It configures `authorization-plugins` with `docker-kit-networkless`. It does not flush existing firewall rules, disable administrator forwarding or configure Docker's native nftables backend. Keep independent firewall and network administration in place.
