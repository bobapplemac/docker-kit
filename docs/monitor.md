# docker-monitor

Paths below assume the default `stack_root: /opt` in `/etc/docker-kit.yaml`. A different validated root changes discovery and stack paths without moving data. Install the complete toolkit, including Python 3 and python3-yaml. See [shared checks](checks.md).

`docker-monitor health` checks expected Compose services and optionally pushes to Uptime Kuma. `docker-monitor status` shows the same checks without pushing or updating saved expectations. Run them as root on Debian 13 with the Docker CLI, Compose plugin, `jq`, and `util-linux` with network namespace access. Push delivery also uses `curl` and CA certificates.

Install with the [Quick Start](../README.md#quick-start) or run directly from a trusted checkout.

```bash
sudo docker-monitor status
```

Trusted [ignored stacks](../standards/settings.md) drop out of automatic health discovery, remembered expectations on the next health run and new update scans. An explicit `health.expected_stacks` selection still requests health checks. Review pusher filters when retiring a project. A pusher that explicitly requires a missing service or container still reports a missing target. An empty selection remains DOWN. The outdated view uses the last saved scan. Invalid or untrusted preferences never remove a stack from inspection.

Health and status use the shared Compose model checks in [checks.py](checks.md). Validation warnings appear in the local report and do not affect service health or Kuma status. Use [lint](lint.md) to review stack layout and storage.

If the daemon is stopped, the socket cannot be verified or inventory is incomplete, health reports **one host outage**. Individual missing-service checks pause for that sample. An explicit pusher selection still gets a DOWN heartbeat for the host outage. Pushes continue at their configured cadence. The local health job emits one alert on transition and one recovery message when inventory returns. Independent backup and configuration problems remain visible. Status leaves this transition state alone. Updates keep their previous cache on inventory failure.

On a [networkless host](networkless.md#repair-authorization), a missing authorization socket or failed unit also produces one host outage. Monitoring avoids known plugin retries and sends no authorization test requests. Use doctor to diagnose an outage.

## Backup health

Run `sudo docker-backup status -v` to review starts, results and the recognized jobs. Use `sudo docker-backup list` for a live repository inventory. `docker-monitor health` records expectations and reports changes through the existing notification path. `docker-monitor status` inspects without advancing that baseline. Neither command runs backup jobs.

### Did the job start?

The only source of automatic expectations is [`/etc/cron.d/docker-kit-backup`](backup-restore.md#scheduling). Keep commands direct. For example, these three entries are independently recognized.

```cron
0 2 * * * root docker-backup --all
15 */6 * * * root /usr/local/bin/docker-backup --tag critical --target primary >> /var/log/backup.log 2>&1
0 9 * * 0 root docker-backup verify --older-than 30d
```

The monitor reads jobs as data. It never executes them. It recognizes `root` entries for backup, prune, GC and verification, including `prune --gc`. Use names, absolute stack paths, tags or `--all` for captures. Use ordinary five-field numeric expressions, ranges, lists, wildcard or range steps, single three-letter month or weekday names, or calendar aliases such as `@daily`. Comments, blanks and environment assignments set no expectations. Wrappers, pipelines, variables, relative stack paths, `@reboot`, shell programs and other unsupported entries are informational. A monitored command can still fail to run. Check cron itself and its logs.

The clock is the host's `/etc/localtime`. Two restricted day fields match either day. For ordinary daylight-saving changes, fixed-time jobs in a skipped interval fall due immediately after the jump and execute once in a repeated interval. Wildcard minute or hour jobs follow the displayed clock. See Debian [cron(8)](https://manpages.debian.org/trixie/cron/cron.8.en.html) and [crontab(5)](https://manpages.debian.org/trixie/cron/crontab.5.en.html). Docker Kit cannot reconstruct clock changes, daemon outages or schedule edits that it never observed.

Allow five minutes by default from the expected start. Set [`monitor.backup.grace_period`](../standards/backup.md#settings) in stack settings for named jobs. Use `defaults.monitor.backup.grace_period` for the host and batches. Zero makes the check due immediately. A batch has one start, regardless of queue length or when a stack was enrolled. A manual invocation with matching operation, selectors and meaningful options counts. Order of repeated names, verbosity, public notes and ordinary trailing redirection do not affect matching. Prefer repeating the exact selection. A preview never counts.

Only occurrences after the first observed job definition are due. After monitor downtime the latest elapsed window is checked. New or changed jobs get a new baseline. Removing or commenting a job drops that expectation. The whole file disappearing after it has been seen raises a separate warning. Leave the file with an explanatory comment to deliberately disable every job. An unreadable file cannot clear a known miss. No matching schedule is informational. No age-based backup or maintenance alarms are generated.

### Did the operation succeed?

Failures, degraded destinations, interruptions and lock contention remain actionable even if a previous run succeeded or the command was manual. A matching start resolves a missed-start condition independently of the result. Inspect the reason before retrying. The managed entry point may refuse to start during a toolkit upgrade before recording is possible. Check cron logs in that case. There is no automatic retry.

A full verification can clear narrower failed checks it covers. An age-limited pass can clear a known repair in the same scope when it actually rechecks the failed bytes. Skipping recent archives cannot establish recovery for unknown work or all narrower checks. If an earlier issue remains, repeat the individual check or run `sudo docker-backup verify --target NAME` without an age limit. A prior interruption, disappearance or failure of the storage itself requires investigation.

The monitor emits alerts on changes and notices on recovery. Push monitors continue to receive scheduled heartbeats. Repository evidence can be cached for ten minutes and is refreshed when applicable results change. Incomplete restoration markers, integrity failures, unreadable policy and unavailable repositories are actionable. Retaining an unmanaged point alone is informational. Monitoring does not rehash payloads. Inspect actual verification times in `docker-backup list -v`.

Health can keep last-observed image IDs and original observation times for enrolled deployments. Absence does not erase them. Monitoring is optional for capture. It never establishes storage safety or permission to delete. A partial capture and incomplete image coverage on the latest deployed point remain actionable. A newer historical or files-only capture cannot establish recovery. Repository damage is assessed independently. No persistent configuration drift alert is added.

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
