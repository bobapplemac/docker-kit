# docker-monitor

One user-facing monitoring command with two independently scheduled modes. No separate docker-updates command. Monitor observes and reports; never pulls, rebuilds, edits or restarts containers. One small config file with independent health and updates sections. No daemon or internal scheduler.

## Health (first implementation)

`docker-monitor health` runs every minute via cron. `docker-monitor status` provides human-readable status. Use Docker CLI inspection and Compose labels; push to Kuma with curl, bounded timeout and URL-encoded msg/status. Default one pusher for all expected persistent Compose containers on host. Support optional include/exclude by stack, stable stack/service selector, or container name; multiple overlapping pushers permitted. Running with no healthcheck counts as UP (process liveness only); running healthy UP; unhealthy, restarting, paused, dead, unexpected exit or missing expected service DOWN. Starting can have a bounded configurable grace period (suggested 120s); successful one-shot jobs ignored, failed expected jobs handled explicitly. Report Docker or discovery failures as failures, not a healthy empty host.

Do not only inspect `docker ps`: it misses stopped and removed containers. First pass discover `/opt/*/compose.yaml`, render service definitions, correlate Compose labels and expected persistent services. Document profiles, intentionally disabled services, replicas and one-shot handling; allow explicit exclusions. If full expected-state discovery is deferred, make missing-container blind spots explicit and add tests before calling it complete. Previously expected stacks disappearing should not silently become UP; a small expectation file may be added if needed, not a database. No maintenance lock integration with backup: actual downtime is actual downtime. Kuma owns its maintenance windows and tolerance (suggested three-minute timeout for one-minute pushes). Do not pretend planned outages are UP. No suppression in toolkit.

Push status and compact human-readable message; update status is informational only and does not affect health. No arbitrary structured Kuma metadata assumption. Protect push URL/token, avoid logging secrets, verify TLS, handle transport failure with nonzero status. Multiple pushers should be attempted independently. Use flock to avoid overlapping health runs, separate lock from registry mode. No requirement to contact registries during health checks.

Example config (illustrative, schema can be simplified):
```yaml
health:
  enabled: true
  startup_grace_seconds: 120
  pushers:
    - name: docker-host
      url: "https://kuma.example.com/api/push/REPLACE_ME"
      include: {all: true}
      include_updates: true
    - name: nextcloud-db
      url: "https://kuma.example.com/api/push/REPLACE_ME_TOO"
      include:
        services: [nextcloud/postgres]
  exclude:
    stacks: [testing]
    services: [example/init]
updates:
  enabled: false
  email:
    enabled: false
```

## Registry updates (later milestone)

`docker-monitor updates` checks running containers' upstream image references (optional stopped containers); `docker-monitor outdated` reads cached results without registry requests; optional `all`, test-email and test-kuma. Cron separate from health (suggested every six hours, stagger hosts). Cache simple JSON under /var/lib/docker-kit; atomic writes, timestamps, per-image errors, stale status. No SQL/database framework. Health reads cache only. Unknown/stale update status is not health failure. Report available updates to Kuma msg, e.g. `6/6 running | 2 updates available`; truncate/summarize within actual supported limits.

Start with mutable/same-tag detection using existing registry CLI (evaluate regctl or buildx imagetools; verify authentication and digest semantics). No full image pull. Compare platform-specific remote image identity to actual running container image (not merely current local tag); detect already pulled but not deployed. Handle manifest lists/platforms and local image vs registry digest differences; don't falsely report unrelated architecture updates. Support Docker Hub/GHCR/Quay/LSIO/private OCI registries as validated, reuse appropriate registry auth, distinguish auth/rate limit/network failures from current images. Skip local-only images initially with reason. Later support newer version tags, pinned digests and upstream base images of custom builds; see upgrade contract for version policies. Deduplicate image queries and notifications. No automatic updates.

Optional SMTP (e.g. msmtp) with server, port, TLS mode, username/password or password_file, sender and recipients. Root-only config, no credentials in output; validate certs. Default on-change notifications for new outstanding target identity; optional daily/weekly digest, always or disabled. Failed sends must not mark notification delivered. Cache remains useful with email disabled. Include host, stack/service, current reference and available update, suggested manual commands. Explicit excludes for images/services/stacks. No need for SMTP dependency if disabled.

Cron example (install only configured jobs):
```cron
* * * * * root /usr/local/sbin/docker-monitor health
17 */6 * * * root /usr/local/sbin/docker-monitor updates
```

Acceptance: healthy/unhealthy/no healthcheck/stopped/removed/restarting/missing stack fixtures, explicit exclusions and one-shot handling, multiple pushers, endpoint failure, Docker unavailable, URL encoding and token redaction. Backup outage is reported normally. Registry tests: multiarch, auth/error, same tag changed/current, local pull without redeploy, local custom image, cache freshness and atomicity, dedup and SMTP failure; slow registry check cannot block minute health pings. Use mock endpoints or disposable infrastructure, not live Kuma unless authorized.
