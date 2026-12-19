# Docker Kit Compose standard

## 3. Filesystem and Compose

- STACK-001: Use `<stack_root>/<stack-name>/compose.yaml` for installed infrastructure. The default root is /opt. Lowercase descriptive names; explicit `name:` matching directory is the standard. See section 7 for template inspection. Modern Compose syntax, no obsolete `version:` field. Two-space YAML indentation, readable mapping-style environment variables.
- STACK-002: Single-service stacks SHOULD be flat: compose.yaml, config files, data/ and config/ directly under the stack root. No redundant same-name service directory.
- STACK-003: Multi-service stacks SHOULD put service-specific files, bind-mount directories and Dockerfiles under `<stack_root>/<stack>/<service>/`. No empty directories for stateless services. Keep shared files, local untracked `.env` and README at the stack root. Prefer a safe .env.example listing installation inputs for customizable recipes. It contains no real credentials.
- STORE-001: Infrastructure Compose stacks MUST NOT use named or anonymous Docker volumes. Explicitly bind mount persistent paths, including image-declared VOLUME paths that would otherwise create anonymous volumes. Temporary build-only volumes outside infrastructure scope are fine. Disposable runtime scratch can use container writable layer or tmpfs, never persistent data.
- STORE-002: All application data and host-side config MUST be represented as files/directories inside the stack directory; use bind mounts, preferably relative paths. External storage SHOULD be represented by symlinks inside that directory, not raw `/mnt/...` application paths in Compose. This keeps the stack root canonical even if physical storage is distributed.
- STORE-003: Genuine host resources (e.g. /etc/localtime, /dev devices, /proc, /sys, Docker socket if essential) MAY use direct host paths, with justification. This is not an exception for application data. Docker socket access is privileged even with a read-only bind.
- STORE-004: Document/create all bind sources and symlinks before deploy; document required UID/GID/modes; avoid chmod 777 as a workaround; read-only mounts where appropriate. Prefer long-form binds with `create_host_path: false` for files or where missing paths are dangerous. Verify external filesystems really are mounted, not merely that mountpoint directories exist. Consider boot-time mount ordering since Docker restarts do not rerun setup. Do not silently write to root disk when an external mount is absent.
- STACK-004: Secrets stay out of Git; root-readable `.env` or explicitly mounted secret files as appropriate. Runtime data excluded from source control. Prefer official/upstream images. Image tags chosen intentionally (latest, series, exact versions or digests as appropriate); no mandatory pinning policy. Document backup requirements and graceful shutdown where relevant.

## 4. Networking, identity and ports

- NET-001: Regular hosts SHOULD use one intentionally host-created external bridge named `docker-internal` across most stacks. Compose references `external: true` and `name: docker-internal`; no accidental default project bridges. Extra private networks MAY be used deliberately. Network name does not imply Docker `internal: true`; outbound connectivity normally allowed. Shared network is a trusted application-host segment, not multi-tenant isolation. Avoid static IPs; allow subnet override for LAN/VPN conflicts.
- NET-002: Use an explicit qualified alias on the shared bridge where applicable. A service already named stack-role uses stack-role.docker.internal exactly once. Extra intentional aliases are allowed. Example: `networks: { docker-internal: { aliases: ["litellm-postgres.docker.internal"] } }`. Avoid collisions. Caddy may proxy directly to alias without host port publishing.
- NET-003: Prefer stack-qualified service keys matching container_name. Avoid fixed names where scaling requires generated identities. Choose an explicit compatible hostname, including host, application or service identities. Compose does not populate DOCKER_HOSTNAME automatically.
- NET-004: Listening ports MUST be self-documenting: `ports` when host publication is needed, `expose` otherwise; include `/tcp` or `/udp` where applicable. Prefer `expose` for reverse-proxied backends. `expose` is documentation, not a firewall. Bind published ports narrowly when appropriate. No artificial ports on non-listening services.
- NET-005: Networkless stacks use `network_mode: host` (or `none` if disconnected). No `ports` or bridge attachment. Document listeners using expose or comments. Host addresses/ports must not collide. Host firewall governs access.

## 7. Compose source conventions

The 0.3.0-draft source rules below take precedence over older style guidance. [Coverage](rules.json) identifies the active subset. Earlier host identifiers in sections 3 and 4 are historical cross-references. Use the rule IDs in rules.json for diagnostics. A source warning never authorizes or prevents an operation.

- **ID-02**. Declare the project name explicitly. Prefer a literal lowercase kebab-case name matching `^[a-z0-9]+(-[a-z0-9]+)*$`. Parameterized names are acceptable. Installed project identity should ultimately match the configured stack directory one to one. A checkout need not be named after the installation. Review the effects on existing resources before changing names.
- **IMG-01**. Spell out an image tag or digest. An intentional `:latest` counts, a registry port alone does not. A visible tag slot such as `postgres:${VERSION}` establishes syntax only. A whole interpolated reference needs separate evidence. Build-only services need no invented tag.
- **FMT-01**. Use `compose.yaml`, omit the leading document marker and obsolete version. Order populated sections as name, x-docker-kit, x-*, networks, volumes, configs, secrets, include, services. Leave source order within equivalent extension fragments alone. Prefer the primary application first when there is one. A seed task can precede its dependent. Lint does not guess roles. Prefer explicit definitions over anchors, aliases and merge keys. Repetition can improve readability. Interpolate deployment values where useful.
- **FMT-05**. Use LF with exactly one final newline and two spaces per block level. Separate populated top-level sections and populated logical service groups with one blank line. Leave two blank lines between services. Start on line one. An optional comment header takes one blank line before the first section. Avoid trailing spaces, whitespace-only separators and blank lines within a group. Preserve scalar content and allow blank lines in nested configuration. Omit empty groups. Follow the order of groups **and the order of properties within each row** below. Do not alphabetize application keys, arguments or sequences.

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

- **CFG-01**. Use environment mappings. Quote ordinary string values, preferably with double quotes. Single quotes are fine. Prefer bare keys for pass-through and accept equivalent null spellings. Empty strings are distinct. Keep author grouping and order. Check duplicates, YAML typing and interpolation before converting a list. Use required expressions or useful defaults where appropriate. Prefer mappings and quoted values for labels, allowing lists for interpolated keys.
- **NET-04**. Specify protocols on ports and expose, including expose under host networking. Use consistent quoting across short forms throughout the file. Both quote styles count as quoted. Long port mappings should specify protocol and do not participate in the comparison. Group related ports logically without automatic reordering. Preserve bindings and ranges.
