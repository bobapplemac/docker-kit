# docker-monitor

`docker-monitor health` checks expected Compose services and optionally pushes to Uptime Kuma. `docker-monitor status` shows the same checks without pushing or updating saved expectations. Run them as root on Debian 13 with the Docker CLI, Compose plugin, `jq`, and `util-linux` with network namespace access. Push delivery also uses `curl` and CA certificates.

Install with the [Quick Start](../README.md#quick-start) or from a checkout.

```bash
sudo install -m 0755 bin/docker-monitor /usr/local/sbin/docker-monitor
sudo docker-monitor status
```

## Expected services

- The monitor renders each canonical `/opt/<stack>/compose.yaml` through Compose in an isolated network namespace. The project name must match its stack directory. It matches containers by project, service, working directory, and Compose file labels, including stopped containers.
- Services in active Compose profiles are expected. Set `COMPOSE_PROFILES` in the stack's `.env` when the host normally enables profiles. Declare persistent replica counts with `scale` or `deploy.replicas`. An unexpected replica count is DOWN. Declare zero replicas or use a monitor exclusion for deliberately disabled services. [Compose profiles](https://docs.docker.com/compose/how-tos/profiles)
- A healthy running container is UP. Running without a healthcheck counts as process liveness. A running container in Docker's `starting` health state counts as UP during the configured grace period, measured from its start time. Set `startup_grace_seconds` from 0 to 900. The default is 120. Unhealthy, restarting, paused, dead, stopped, and missing expected containers are DOWN.
- List one-shot services in `jobs` as `stack/service`. A successful completed job is ignored. A failed or missing expected job is DOWN. Ad hoc `docker compose run` containers and standalone Docker containers are outside the inventory.
- Health runs remember discovered project names in `/var/lib/docker-kit/monitor/health-expected.json`. A remembered project with a missing Compose file stays DOWN. Use `expected_stacks` for stacks that should exist even on the first run and a stack exclusion to retire a project. A Docker inventory failure is DOWN for all pushers. Compose discovery failures are DOWN within scope. Empty selections report DOWN.

## Configure Kuma pushes

Create a Push monitor in Kuma for each destination. Use its URL through the token and omit the query string. Use HTTPS with a trusted certificate. Plain HTTP is accepted for `127.0.0.1`. The monitor URL-encodes the status and message and requires Kuma's success response. It keeps tokens out of curl arguments and monitor output. [Kuma push API](https://github.com/louislam/uptime-kuma/wiki/Internal-API)

Save `/etc/docker-kit/monitor.json` as a root-owned regular file with mode `0600` or `0400`. Use `--config FILE` to select another file. When the default file is absent, the monitor checks local health without push destinations.

```json
{
  "health": {
    "startup_grace_seconds": 120,
    "expected_stacks": ["nextcloud"],
    "jobs": ["nextcloud/init"],
    "exclude": {"stacks": ["testing"]},
    "pushers": [
      {"name": "docker-host", "url": "https://kuma.example.com/api/push/HOST_TOKEN"},
      {
        "name": "nextcloud-db",
        "url": "https://kuma.example.com/api/push/DB_TOKEN",
        "include": {"services": ["nextcloud/postgres"]}
      }
    ]
  }
}
```

Each `include` or `exclude` accepts `stacks`, `services`, and `containers` arrays. Use exact stack names, `stack/service` pairs, and exact Docker container names. An empty or omitted include selects all expected checks. Exclusions take precedence and can apply globally or to a single pusher. Use stable service selectors for scaled services or containers whose names may change. Multiple pushers can cover the same service.

```bash
sudo docker-monitor status
sudo docker-monitor health
```

A failed push is reported by its configured name. Other pushers are still attempted. The commands return nonzero for unhealthy checks, discovery failures, or push failures. Use `status` for container-level details.

## Schedule health checks

With Debian cron installed and running, add this line to a root-owned mode-`0644` file at `/etc/cron.d/docker-kit-health` after verifying a manual run.

```cron
* * * * * root /usr/local/sbin/docker-monitor health >/dev/null
```

Start with a three-minute Kuma Push interval for the minute schedule. Discovery and push requests use timeouts, and overlapping health runs are rejected. A backup pause or other planned stop counts as downtime when it overlaps a check. Configure maintenance windows in Kuma.

## Disposable VM acceptance

On a fresh disposable Debian 13 VM with Docker Kit's regular profile, install `busybox-static`, `cron`, and `python3-socketio` for the fixture. Pull `louislam/uptime-kuma:2` and run `sudo tests/monitor-vm.sh --disposable-vm` from the checkout. The fixture starts Kuma on loopback port 3002, creates temporary Push monitors, checks actual recorded heartbeats, and exercises minute cron. [Kuma installation](https://github.com/louislam/uptime-kuma/wiki/%F0%9F%94%A7-How-to-Install)

Milestone 4 passed on Debian 13 amd64 with Docker Engine 29.10.2, Compose 5.8.1, and Uptime Kuma 2.5.13. The VM suite covered startup grace, liveness, unhealthy and restarting containers, paused and stopped containers, lost replicas and projects, and one-shot jobs. It checked scoped results, Docker and Compose discovery failures, failed endpoint isolation, URL-encoded messages recorded by Kuma, token redaction, and overlap locking. A minute cron invocation delivered the expected UP heartbeat. The streamed bootstrap was also tested with a local archive fixture.

## Check registry updates

```bash
sudo docker-monitor updates
sudo docker-monitor outdated
```

`updates` checks the tags used by running Docker containers, including standalone containers. It reads registry metadata through Docker Buildx and uses the credentials of the account running it. For private images, run `docker login` as that account. The Docker Kit regular installer includes Buildx. [Buildx registry inspection](https://docs.docker.com/reference/cli/docker/buildx/imagetools/inspect/)

The check compares the registry tag's Linux platform image with the image actually deployed in each container. It resolves OCI indexes for the deployed architecture and variant, then compares the platform manifest or image configuration. Changing a different architecture in the index leaves the deployed result current. Pulling a replacement tag leaves the original container outdated until it is recreated with the replacement. Docker's image ID and registry manifest digest can identify different objects. [Docker image inspection schema](https://docs.docker.com/reference/api/engine/version/v1.57/schemas/ImageInspect/)

Each tag is resolved once per run, with platform results shared by containers that use that tag. `UPDATE` means the same tag points to a different image for the deployed platform. It does not imply a newer version number. Pinned images and local images without evidence of a registry manifest are skipped. A short single-manifest name can be ambiguous on Docker's containerd image store. Use a qualified reference such as `docker.io/library/example:tag` to make the registry explicit. When the deployed manifest can no longer be found in the repository, the monitor reports unconfirmed provenance. Registry access, rate-limit, network, and platform errors are reported separately from current images where the registry response identifies them.

`outdated` reads the last snapshot at `/var/lib/docker-kit/monitor/updates.json` without using Docker or the network. The cache is root-only and replaced atomically. It contains the UTC check time, expiry, per-container status, and available digests. Missing, stale, and error results return nonzero. Available updates alone leave the exit status successful. A failed Docker inventory leaves any previous snapshot available.

The optional `updates` section lives alongside `health` in the same config. The default checks running containers and treats the snapshot as fresh for 12 hours. Set `include_stopped` to include stopped containers. Set `max_age_seconds` from 60 to 604800 to adjust cache freshness.

```json
{
  "updates": {
    "include_stopped": false,
    "max_age_seconds": 43200
  }
}
```

For a six-hour update schedule, put a line like this in a separate root-owned cron file.

```cron
17 */6 * * * root /usr/local/sbin/docker-monitor updates
```

Registry checks use a separate lock. A health pusher can set `"include_updates": true` to include a count from the fresh cache for matching deployed containers. If no usable snapshot matches the deployed images, the push reports update information as unavailable. Update results do not affect UP or DOWN, and health never contacts registries.

### Registry VM acceptance

On a fresh disposable Debian 13 amd64 VM with Docker Kit's regular profile, install `docker-registry`, `busybox-static`, `python3`, and `apache2-utils`. Run `sudo tests/monitor-updates-vm.sh --disposable-vm` from the checkout. The suite publishes fixture images to a real loopback registry, changes the amd64 and arm64 manifests independently, and checks the running Compose replicas before and after a manual pull and redeploy. It checks request deduplication, Docker login reuse, cache results while the registry is offline, stale and error results, and a health push while a real registry request is blocked.

Milestone 5a passed on Debian 13 amd64 with Docker Engine 29.10.2, Buildx 0.39.1, and Docker Distribution 2.8.3. The amd64 replicas remained current after the arm64 manifest changed. Both showed an update when the amd64 image changed and stayed outdated after a manual pull. Redeploying cleared the update. Cache reads and health pushes completed while a registry refresh held its lock and waited on the registry. The real-Kuma and minute-cron health suite also passed with the updated command.

## Later registry and notification features

Newer-version discovery, pinned-version suggestions, and upstream checks for local builds remain future work. See the [upgrade contract](upgrade.md) for version policies.

Optional SMTP (e.g. msmtp) with server, port, TLS mode, username/password or password_file, sender and recipients. Root-only config, no credentials in output; validate certs. Default on-change notifications for new outstanding target identity; optional daily/weekly digest, always or disabled. Failed sends must not mark notification delivered. Cache remains useful with email disabled. Include host, stack/service, current reference and available update, suggested manual commands. Explicit excludes for images/services/stacks. No need for SMTP dependency if disabled.
