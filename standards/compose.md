# Authoring a Docker Kit Compose stack

## Design principles

Write the file you want to read at 2 a.m. Use ordinary Docker Compose, keep the architecture visible and keep changes reviewable. A person with only Docker, Compose, the project files and the necessary storage should be able to run it. A linter warning identifies a house convention. It is not necessarily a Docker error.

**Must** means a requirement of this standard or a named operation. **Should** sets a default that can have a deliberate exception. **May** means optional. Preserve upstream semantics when adapting an application. Treat downloaded recipes, build contexts, extensions, hooks and scripts as code requiring review.

## Project identity and layout

Declare `name` explicitly. Prefer literal lowercase kebab-case matching `^[a-z0-9]+(-[a-z0-9]+)*$`. A parameterized name is acceptable. The effective installed name must match the directory under the host's configured stack root, normally `/opt/<stack>`. Arbitrary checkout names are fine. Renaming a deployed project can create a second set of resources. Plan it as a migration.

Keep one `compose.yaml` in the stack root. Group service-specific configuration, build files and data beneath descriptive directories. Omit empty directories for stateless services. Keep shared files at the root. A conventional override may be useful for a real local difference. Prefer one readable document when practical. Test the entire input set in the same order used by operations.

Related rules · ID-01, ID-02, FMT-01

## Recipes in Git

Commit ordinary constants, application topology, supporting files and instructions. Exclude `.env`, private credentials, `.docker-kit/` and application data. See the [recipe layout](setup.md#recipe-layout). An optional `.env.example` may illustrate installation choices. Document required paths, ownership, mounts, profile selection, credentials, upgrades and recovery. Avoid turning every scalar into a template. A recipe may be customized by hand.

## File organization and comments

Start with the first key or an optional comment header followed by one blank line. Omit obsolete `version` and the leading document marker. Top-level order is name, x-docker-kit, x-*, networks, volumes, configs, secrets, include, services. Use only populated sections. The optional x-docker-kit section may also appear last after services.

Use LF, exactly one terminating newline, two spaces per block level and no trailing whitespace. Put one empty line between top-level sections and exactly two between services. Prefer the primary application first. An initializer may come before its dependent. Document surprising choices next to the property. Preserve significant whitespace in scalar bodies.

Use compact inline sequences or mappings for short, obvious relationships. Prefer explicit definitions over anchors, aliases and merge keys. Some repetition makes a deployment easier to understand. Keep application-controlled ordering and blank lines inside nested settings where they help the reader.

Related rules · FMT-01, FMT-03, FMT-05

## Service properties

Use the order within each row as well as the group order. Put exactly one blank line between populated groups and none inside a group at the service-property level. Never alphabetize argument lists, mounts, environment entries or ports mechanically.

| Group | Properties in order |
|---|---|
| 1 · Identity, lifecycle and execution | profiles, platform, image, build, pull_policy, container_name, hostname, domainname, restart, stop_signal, stop_grace_period, init, depends_on, working_dir, entrypoint, command, pre_start, post_start, pre_stop |
| 2 · Process and privileges | user, group_add, privileged, cap_add, cap_drop, security_opt, read_only, userns_mode, pid, ipc, sysctls |
| 3 · Configuration | env_file, environment, label_file, labels |
| 4 · Networking | network_mode, networks, extra_hosts, dns, dns_opt, dns_search, ports, expose |
| 5 · Devices and storage | gpus, devices, device_cgroup_rules, volumes, tmpfs, configs, secrets |
| 6 · Operational resources | cpus, mem_limit, mem_reservation, shm_size, pids_limit, ulimits, deploy |
| 7 · Logging | logging |
| 8 · Health | healthcheck |

Unclassified keys interrupt adjacent spacing comparisons only. Leave volume_driver unclassified. Prefer direct service limits for ordinary cases. Nested deploy.resources is equally valid. This table governs presentation only. Check native support before using a property, especially pre_start. Retain useful comments, inline syntax and application-specific multiline values. Do not introduce empty sections to satisfy ordering.

## Containers and hostnames

Prefer stack-qualified service keys such as `ledger-db` matching `container_name`. Use the project name for a single primary service. Omit fixed names when scaling. Choose an explicit hostname suited to the application. Use `hostname: "${DOCKER_HOSTNAME}-db"` to include host identity and supply DOCKER_HOSTNAME in the local .env. Compose does not populate it for you.

Related rules · ID-03, ID-04

## Images and builds

Specify an explicit tag or digest. A deliberate `:latest` counts. A registry port alone does not. Prefer a meaningful upstream version. Preserve image variants when updating. `postgres:${VERSION}` declares a tag position. A whole-image variable needs resolved evidence. Build-only services need no invented reference. Keep the Dockerfile and a small .dockerignore beside the build context. Centralize upstream version arguments when this simplifies updates. Do not put secrets in build arguments or layers.

Check the image defaults before adding or removing `command` or `entrypoint`. An entrypoint override can suppress the image command. Removing it can restore both the executable and its arguments. An empty list and an omitted property need not have the same effect. Compare actual container behavior after a deliberate recreation. The saved reference, deployed immutable ID and locally available selection are distinct. Pulling or rebuilding locally can change the selected image without changing any running container. Compare immutable IDs and relevant platform manifests separately. A tag change can matter even when the IDs agree.

Related rules · IMG-01

## Configuration and secrets

Use environment mappings and quote ordinary strings. Prefer double quotes. Single quotes are fine. Quote label values too. An interpolated label key may need list syntax. Keep variable order meaningful.

```yaml
environment:
  TZ: "America/New_York"
  WORKERS: "${WORKERS:-2}"
  API_TOKEN: "${API_TOKEN:?Supply the deployment token}"
```

An empty string, a missing variable and a bare key are different. Prefer bare keys for deliberate pass-through. Preserve supported null equivalents and check duplicate definitions and YAML typing before converting a list. Keep interpolation inputs in one stack .env where practical. Use service env_file for separate settings when useful. Use application-supported file secrets when available. Process environments, rendered models, logs and backups may reveal credentials. Restrict local file access.

Declare sensitive deployment variables explicitly in [environment metadata](setup.md#disclosure). A generator defaults to secret. A literal secret: false is a deliberate public classification. Only declared secrets and their references are masked.

Related rules · CFG-01, CFG-05

## Networks, DNS and ports

Prefer the external `docker-internal` bridge for ordinary services on a regular host. Declare it once at the top level.

```yaml
networks:
  docker-internal:
    external: true
```

The [host administrator](../docs/engine.md#share-a-network-without-adopting-the-engine) provisions this network independently of Compose. Keep the concrete subnet out of reusable services unless the application needs it. Choose membership deliberately. Peers on a shared bridge can reach listeners even without host port publication. The name `docker-internal` does not set Docker's `internal: true` or create a security boundary. A separate project network is a good choice for a database, administration interface or sensitive application. A proxy can join both networks. A private network alone does not guarantee blocked outbound access. Deliberate project isolation, host networking, disconnected services, namespace sharing and application-specific networks are all legitimate.

For a listener on the shared bridge, qualify its alias with the stack name once. Here is the networking group for a service named `notes-proxy` in project `notes`.

```yaml
networks:
  docker-internal:
    aliases: ["notes-proxy.docker.internal"]
extra_hosts:
  - "host.docker.internal:host-gateway"
```

Use `notes.docker.internal` for the primary endpoint. Keep automatic service names unique across a shared network. Additional intentional aliases are fine. A helper without a listener need not advertise one. The shared-alias check is advisory and cannot infer every listener. Avoid static IPs unless required.

Prefer the host-gateway mapping on compatible bridge services for consistent access to the Docker host. Preserve other host entries. Omit it when unnecessary, unsupported or inappropriate for the trust boundary. Verify the selected gateway, listener and firewall before relying on connectivity. Neither shared bridge membership nor the mapping is a general prerequisite for backup.

Use `ports` for publication and `expose` for internal listener documentation. Include explicit transport protocols. Short entries may be quoted or unquoted. Keep quoting consistent across ports and expose throughout the file. Either quote style counts. Long mappings specify protocol separately. Prefer narrow host bindings such as `"127.0.0.1:8080:80/tcp"`. Group ports logically. Expose does not enforce access control.

On a Docker Kit networkless host explicitly specify `network_mode: host` or `network_mode: none` on every service. Omit networks, shared namespaces, links and port publication. Document host listeners with `expose` or comments and check collisions and firewall policy. Host and disconnected services have no independent bridge alias or guaranteed bridge gateway. For local builds on this profile, also choose `build.network: host` or `build.network: none` for execution steps. Image acquisition is separate. Regular hosts do not require an explicit build network.

On regular hosts a service sharing another service's network namespace depends on that owner's lifecycle. Put listeners' published ports, expose entries, network attachments, aliases and host mappings on the owner. Omit independent hostname, DNS and network configuration on the consumer. Recheck consumers when recreating the owner.

Related rules · NET-01, NET-02, NET-03, NET-04, NET-05, NET-06, NET-07, NET-08

## Storage and permissions

Use stack-relative bind mounts for persistent infrastructure data. Backup and restore require supported storage. Compliant infrastructure MUST NOT use Docker named or anonymous volumes, including volumes implied by image VOLUME declarations. Check the actual mounts. Use tmpfs for disposable data. Create the correct file or directory before deployment and grant only the UID, GID and modes the image requires. Avoid blanket write permission and unnecessary root overrides. An existing container can still use an earlier filesystem object after a host directory, mount, symlink or regular file is replaced. Reconcile live objects and required canaries before backup, including read-only binds and external data outside archive scope.

Direct host resources such as `/etc/localtime` and required devices need deliberate review. Docker socket access is privileged even through a read-only mount.

Use [declarative setup](setup.md) for host preparation. Prefer readable stack-relative host paths or equivalent service-key and container-target references. Restrict recursive permissions to appropriate seed content. Let applications manage their own data after initialization.

Related rules · SET-01, SET-03

## External data and backups

Prefer a stack-local symlink for external application data. Ordinary archives preserve links and exclude their external targets. A direct external application bind is also supported and remains outside ordinary archive scope. Backup warns and records the excluded path without requiring acknowledgement. Arrange separate protection. Required storage evidence still applies. [Storage policy](backup.md#shared-resources) can select `contents` explicitly for a stack-local link or mount. That includes the entire selected target. Further symlinks and nested mounts remain separate decisions. Never infer permission to archive a dataset from a bind declaration. Classified direct mounts, including file mounts and same-filesystem binds, default to empty placeholders. Omit a placeholder if it could masquerade as a canary. Unknown boundaries block capture. Review significant default decisions before relying on them.

Verify storage identity before startup. A directory can remain after its filesystem disappears. Declare [required mounts and canaries](setup.md#external-storage) for independent verification during preparation, backup, recovery, restore-start and monitoring. Consider an existing canary file on the expected filesystem, mounted alongside the application data.

```yaml
volumes:
  - type: bind
    source: /mnt/archive/.online
    target: /run/archive-online
    read_only: true
    bind:
      create_host_path: false
```

In tests with Engine 29.10.2 and Compose v5.8.1, a missing source prevented initial startup and restart of a stopped container. It cannot guarantee continued availability, correct identity or safe daemon restarts. Arrange host mount ordering and restore prerequisites separately.

Related rules · STOR-01, STOR-02, STOR-03, STOR-04, SET-06, BAK-01

## Initialization and dependencies

Use a one-shot service with `restart: "no"` and `condition: service_completed_successfully` when a dependent needs completed initialization. Make the task safe to repeat. Use `service_healthy` only with an effective health check. Startup order alone cannot prove database readiness. Review optional profiles with and without activation.

Give an initializer access to the original seed files. Binding a data directory over the image path can hide them. Copy only when appropriate and write a successful-completion marker **after** initialization succeeds. Keep this logic in the application recipe. A one-shot task may need no independent network, hostname, alias or health probe.

Native [pre_start](https://docs.docker.com/reference/compose-file/services/#pre_start) is useful when seed files remain visible at another path. Test actual mounts on the target versions first. With Compose v5.8.1 and Engine 29.10.2, the initialization container retained an inherited bind even when the configuration preview showed only an override. Prefer a separate one-shot service when the bind would hide the only seed copy.

## Lifecycle and health

Long-running services should have meaningful checks, including suitable inherited image checks. Prefer `restart: unless-stopped` for persistent workloads. A running process alone cannot establish application health. Choose a lightweight local probe that the image actually supplies. Prefer a real readiness endpoint or database utility over a command that always succeeds. Assess dependencies against the intended effective check. Keep actual runtime degradation visible independently. Review manual scaling, stopped members and completed initialization tasks before redeployment.

```yaml
healthcheck:
  test: ["CMD", "curl", "-fsS", "http://127.0.0.1:8080/health"]
  interval: 30s
  timeout: 5s
  retries: 3
  start_period: 30s
```

An administrator may waive the optional health-check convention when a check is unnecessary or impractical. A waiver cannot silence an unhealthy container, satisfy a service_healthy dependency or establish missing operational evidence.

These are starting values for an image containing curl. Tune them to the startup time and service cost. Successful one-shot tasks need no ongoing probe.

Related rules · LIFE-01, HEALTH-01

## Resources and logging

Choose limits based on application behavior. Allow time for graceful database shutdown. Prefer direct service properties for ordinary limits. Use deploy.resources where useful. The recommended managed default for new containers is `json-file` at `20m` × 5. Favor bounded host logging defaults and retain deliberate bounded service overrides. Plan for existing containers to keep their original settings until deliberately recreated.

Related rules · LOG-01

## Validation and deliberate exceptions

Review source first, then local inputs and native `docker compose config --quiet` in a trusted deployment. After deployment inspect `docker compose ps --all` and verify the application. Preserve the original working definition while investigating differences. A change to intended configuration can affect recoverability even when old containers remain healthy. Resolve or explain exceptions. Ordinary configuration drift warns during backup. It never authorizes unsafe storage. No waiver can establish a missing operational prerequisite.

Put optional [stack preferences](settings.md) at the top level under `x-docker-kit`. Use `.docker-kit/config.yaml` beside the primary file for deployment-specific exceptions. Run `docker-kit lint --no-waivers` to review the full set of applicable warnings.

The [catalog](rules.json) distinguishes implementation coverage from editorial guidance. See [tested recipes](README.md) for complete examples.
