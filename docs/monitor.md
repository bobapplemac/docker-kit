# docker-monitor

Paths below assume the default `stack_root: /opt` in `/etc/docker-kit.yaml`. A different validated root changes discovery and stack paths without moving data. Install the complete toolkit, including Python 3 and python3-yaml. See [shared checks](checks.md).

`docker-monitor health` checks expected Compose services and optionally pushes to Uptime Kuma. `docker-monitor status` shows the same checks without pushing or updating saved expectations. Run them as root on Debian 13 with the Docker CLI, Compose plugin, `jq`, and `util-linux` with network namespace access. Push delivery also uses `curl` and CA certificates.

Install with the [Quick Start](../README.md#quick-start) or run directly from a trusted checkout.

```bash
sudo docker-monitor status
```

Trusted [ignored stacks](../standards/settings.md) drop out of automatic health discovery, remembered expectations on the next health run and new update scans. An explicit `health.expected_stacks` selection still requests health checks. Review pusher filters when retiring a project. A pusher that explicitly requires a missing service or container still reports a missing target. An empty selection remains DOWN. The outdated view uses the last saved scan. Invalid or untrusted preferences never remove a stack from inspection.

Health and status use the shared Compose model checks in [checks.py](checks.md). Validation warnings appear in the local report and do not affect service health or Kuma status. Use [lint](lint.md) to review stack layout and storage.

## Backup health

Check `sudo docker-backup status` for recorded operations and `sudo docker-backup list` for actual manifests. Health cycles evaluate backup outcomes and notify through the existing monitor path. Status inspects without saving transitions. A remaining restore marker reports an incomplete recovery even with no Compose file.

For each enrolled stack and applicable destination the [inheritable thresholds](../standards/backup.md#settings) default to 48 hours since successful capture, 45 days for retained verification evidence, seven days for prune and seven days for image GC. Set an individual duration to zero to disable that age check. Known failures, partial results, interruptions and damaged or unavailable repositories remain actionable. Use local and host defaults under `monitor.backup` and `defaults.monitor.backup` respectively. The host's top-level monitor service settings remain separate.

The next health cycle checks local outcomes, including failures at omitted targets and orphan observations from maintenance. The monitor emits changes and recoveries, while Push monitors still receive scheduled heartbeats. Manifest summaries are cached for up to ten minutes and refreshed on changes to applicable results. Verification uses actual manifest timestamps, including those of required images. Missing evidence and an unreachable destination need separate investigation. A failed scan cannot prove recovery. Inspect the underlying repository before acting.

Health can keep last-observed image IDs and original observation times for enrolled deployments. Absence does not erase them. Monitoring is optional for capture and never runs a backup or infers scheduling from cron. Align freshness with the [actual jobs](backup-restore.md#scheduling).

## Expected services

Health inspection includes [declared storage prerequisites](checks.md). Check mounts, links and canaries before investigating a missing storage observation. Monitoring never creates markers or uses saved setup progress or lint waivers as evidence of availability.

- The monitor renders each canonical `/opt/<stack>/compose.yaml` and its conventional override through Compose in an isolated network namespace. The project name must match its stack directory. It matches containers by project, service, working directory, and Compose file labels, including stopped containers.
- Services in active Compose profiles are expected. An inactive service is checked when matching containers exist. An undeployed inactive profile is optional. Set `COMPOSE_PROFILES` in the stack's `.env` when the host normally enables profiles. Declare persistent replica counts with `scale` or `deploy.replicas`. An unexpected replica count is DOWN. Declare zero replicas or use a monitor exclusion for deliberately disabled services. [Compose profiles](https://docs.docker.com/compose/how-tos/profiles)
- A healthy running container is UP. Running without a healthcheck counts as process liveness. A running container in Docker's `starting` health state counts as UP during the configured grace period, measured from its start time. Set `startup_grace_seconds` from 0 to 900. The default is 120. Unhealthy, restarting, paused, dead, stopped, and missing expected containers are DOWN.
- Dependencies required to complete successfully are treated as jobs. List other one-shot services in `jobs` as `stack/service`. A successful completed job is ignored. A failed or missing expected job is DOWN. Ad hoc `docker compose run` containers and standalone Docker containers are outside the inventory.
- Health runs remember discovered project names in `/var/lib/docker-kit/monitor/health-expected.json`. A remembered project with a missing Compose file stays DOWN. Use `expected_stacks` for stacks that should exist even on the first run and a stack exclusion to retire a project. A Docker inventory failure is DOWN for all pushers. Compose discovery failures are DOWN within scope. Empty selections report DOWN.

## Configure Kuma pushes

Create a Push monitor in Kuma for each destination. Use its URL through the token and omit the query string. Use HTTPS with a trusted certificate. Plain HTTP is accepted for `127.0.0.1`. The monitor URL-encodes the status and message and requires Kuma's success response. It keeps tokens out of curl arguments and monitor output. [Kuma push API](https://github.com/louislam/uptime-kuma/wiki/Internal-API)

Put these settings under `monitor:` in root-owned `/etc/docker-kit.yaml` with mode `0600` or `0400`. The JSON examples below show just the monitor mapping, also accepted directly as a private YAML or JSON file via `--config FILE`. When the default file is absent, the monitor checks local health without push destinations.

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
* * * * * root /usr/local/bin/docker-monitor health >/dev/null
```

Start with a three-minute Kuma Push interval for the minute schedule. Discovery and push requests use timeouts, and overlapping health runs are rejected. A backup pause or other planned stop counts as downtime when it overlaps a check. Configure maintenance windows in Kuma.

## Disposable VM acceptance

On a fresh disposable Debian 13 VM with Docker Kit's regular profile, install `busybox-static`, `cron`, and `python3-socketio` for the fixture. Pull `louislam/uptime-kuma:2` and run `sudo tests/monitor-vm.sh --disposable-vm` from the checkout. The fixture starts Kuma on loopback port 3002, creates temporary Push monitors, checks actual recorded heartbeats, and exercises minute cron. [Kuma installation](https://github.com/louislam/uptime-kuma/wiki/%F0%9F%94%A7-How-to-Install)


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
17 */6 * * * root /usr/local/bin/docker-monitor updates
```

Registry checks use a separate lock. A health pusher can set `"include_updates": true` to include a count from the fresh cache for matching deployed containers. If no usable snapshot matches the deployed images, the push reports update information as unavailable. Update results do not affect UP or DOWN, and health never contacts registries.

### Registry VM acceptance

On a fresh disposable Debian 13 amd64 VM with Docker Kit's regular profile, install `docker-registry`, `busybox-static`, `python3`, and `apache2-utils`. Run `sudo tests/monitor-updates-vm.sh --disposable-vm` from the checkout. The suite publishes fixture images to a real loopback registry, changes the amd64 and arm64 manifests independently, and checks the running Compose replicas before and after a manual pull and redeploy. It checks request deduplication, Docker login reuse, cache results while the registry is offline, stale and error results, and a health push while a real registry request is blocked.


## Suggest newer version tags

Install `skopeo` to opt into release discovery. Add a `versions` object under `updates`. It queries the repository's tags over verified HTTPS and uses the invoking user's registry credentials. Buildx verifies the selected platform manifest. The existing same-tag report runs independently of release discovery. [Skopeo tag listing](https://github.com/podman-container-tools/skopeo/blob/main/docs/skopeo-list-tags.1.md)

```json
{
  "updates": {
    "versions": {
      "policy": "same-minor",
      "repositories": ["docker.io/library/nextcloud"],
      "variants": ["apache"]
    }
  }
}
```

- `same-minor` suggests higher patch releases. `same-major` also considers newer minor releases. `latest-stable` can suggest a newer major release.
- The monitor compares numeric `MAJOR.MINOR.PATCH` components and preserves the deployed tag's optional `v` prefix. For tags like `32.0.3-apache`, list the suffix `apache` in `variants`. Candidates must use that exact suffix. The default considers suffix-free stable tags. Digest-pinned references stay in the skipped category. [Semantic Versioning](https://semver.org/)
- `repositories` optionally limits discovery to fully qualified repositories. An omitted or empty list allows discovery for all registry-proven numeric tags. The monitor checks up to 12 newer candidate tags for the deployed platform. When the highest tag only supports another platform, it continues through the compatible candidates.
- `updates` and `outdated` display a `SUGGEST` entry with the candidate tag. A failed tag lookup is reported separately, and the current same-tag result stays in the cache. Review the application's upgrade path before using a suggestion. See the [development roadmap](development/roadmap.md).

## Send update notifications by email

Install `msmtp` and add an `email` object under `updates`. The SMTP account can use STARTTLS on port 587 or implicit TLS on port 465, with certificate verification enabled. Set `port` for a different submission port and `ca_file` for a private CA. System trust is the default. [msmtp TLS and authentication settings](https://marlam.de/msmtp/msmtp.html)

```json
{
  "updates": {
    "email": {
      "enabled": true,
      "mode": "on-change",
      "host": "smtp.example.com",
      "tls": "starttls",
      "from": "docker-kit@example.com",
      "recipients": ["ops@example.com"],
      "username": "docker-kit@example.com",
      "password_file": "/etc/docker-kit-smtp-password"
    }
  }
}
```

Store the password on one line in a regular root-owned file with mode `0600` or `0400`. You can instead set `password` in the protected configuration. Omit both credentials for a relay that permits unauthenticated submission over TLS. Enable notifications explicitly with `enabled: true`. Notifications use the `updates` schedule.

- `on-change` sends newly outstanding same-tag updates and version suggestions. Replicas of a Compose service sharing the same deployed image and target are grouped. A newly observed target or a new workload can produce another email.
- `daily` and `weekly` send a digest of outstanding changes on the first eligible check after 24 hours or seven days since delivery. `always` sends the outstanding report at every check. All modes send only when there is something to report.
- `exclude` optionally accepts arrays named `images`, `stacks`, and `services`. Use image references as displayed by `updates`, exact stack names, and `stack/service` pairs. These exclusions apply to notifications. The reports still show the affected images.
- The message identifies the host, workload, deployed image and suggested target. Review a target with the included Buildx inspection command.

Registry results are cached before SMTP delivery. A failed send returns nonzero and leaves the changes eligible for retry. Successful delivery is tracked in the root-only `/var/lib/docker-kit/monitor/email-delivered.json`. A successful SMTP submission followed by an interruption before the local state write can result in a retry. Passwords and raw SMTP responses stay out of monitor output.

### SMTP and version VM acceptance

On a fresh disposable Debian 13 amd64 VM with the regular profile, install `docker-registry`, `busybox-static`, `python3-aiosmtpd`, `msmtp`, `skopeo`, `openssl`, and `apache2-utils`. Run `sudo tests/monitor-notify-vm.sh --disposable-vm` from the checkout. The fixture uses a local hostname, temporary CA, authenticated TLS registry, and loopback SMTP receiver. It checks actual messages, certificate rejection, retry after SMTP rejection, replica grouping, digest and version changes, and version filtering across prefix, suffix, numeric policy and platform.
