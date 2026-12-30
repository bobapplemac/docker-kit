# Backup policy and portable recovery formats

Use this reference to review storage decisions, interpret a repository and implement compatible readers. For commands, restore decisions and manual recovery see the [operator guide](../docs/backup-restore.md).

## Settings

[Configuration layering](settings.md) applies equally to `backup` and `monitor.backup`. Put these below host `defaults`, recipe `x-docker-kit` or directly in `.docker-kit/config.yaml`. Use sparse overrides. Mappings merge, lists replace and omission inherits. Host `monitor` configures the monitoring service separately. Explicit operation flags have the highest priority and do not rewrite settings. Check the result with `docker-kit show --config -v`. No configuration can claim repository ownership on its own.

The following host example illustrates the built-in policy with two destinations added. The built-in destination mapping is empty. Customize the host directory and review mounting and permissions before initialization.

```yaml
stack_root: /opt
defaults:
  backup:
    enabled: false
    mode: cold
    targets: [default]
    tags: []
    max_size: 5G
    staging:
      path: /var/tmp/docker-backup
      min_free_space: 2G
    compression:
      level: 3
      threads: auto
      nice: 10
    destinations:
      primary:
        path: /mnt/backups/host01
        require_mount: /mnt/backups
        min_free_space: 5%
        default: true
      offsite:
        ssh: vault
        path: /srv/backups/host01
        min_free_space: 2G
        default: true
    retention:
      keep_last: 3
      keep_hourly: 0
      keep_daily: 7
      keep_weekly: 4
      keep_monthly: 3
      keep_yearly: 0
  monitor:
    backup:
      grace_period: 5m
```

| Property | Meaning |
|---|---|
| `enabled` | Boolean enrollment in automatic selection. Prefer enabling individual stacks. |
| `mode` | `cold` for the whole stack, or a deliberate persistent `hot` choice. |
| `targets` | Nonempty list of names. `default` selects flagged destinations. `all` must stand alone. |
| `tags` | Unique lowercase kebab-case strings. A stack with no tags still participates in `--all`. |
| `max_size` | Positive uncompressed file-data authorization. Examples include `5G`, `512MiB` or a byte count. Suffixes are binary. |
| `staging` | Dedicated local `path`, optional `require_mount` and `min_free_space`. |
| `destinations.NAME` | Literal absolute `path`, optional `ssh` alias, `require_mount`, `min_free_space` and boolean `default`. Omitted default participation means false. |
| `min_free_space` | Bytes or a whole percentage of total filesystem capacity, rounded up. Defaults to 2 GiB. Zero disables only this reserve. |
| `require_mount` | `true` for the path itself or the exact absolute containing mount. Omit for ordinary unmounted directories. |
| `compression` | pigz `level` 1–9, positive integer `threads` or `auto` (half the available logical processors rounded down, minimum one), `nice` 0–19 applied only to compression. |
| `retention` | Nonnegative integer counts. See [retention](#retention). |
| `monitor.backup.grace_period` | Allow a scheduled invocation this long to start (default `5m`). Use `s`, `m`, `h`, `d` or `w`. Zero means due immediately. |

Tag and destination names match `^[a-z0-9]+(-[a-z0-9]+)*$`. Only destination names reserve `all` and `default`. Quote strings resembling numbers or booleans. Paths have no interpolation, traversal or trailing slash. Use the SSH alias separately from its path. Recheck inherited aliases and mount requirements when changing paths.

### Shared resources

An example recipe fragment declares a local database and an externally stored dataset.

```yaml
x-docker-kit:
  environment:
    DATA_PATH: {required: true}
  directories:
    ./postgres/data: {owner: "999", mode: "0700"}
    ./app/data:
      symlink: "${DATA_PATH}"
      require_mount: /mnt/library
      canary: .online
  files:
    ./app/server.conf: {mode: "0644"}
```

An installation can then include the external data deliberately in its private settings.

```yaml
backup:
  enabled: true
  tags: [daily, critical]
  targets: [default]
  max_size: 500G
directories:
  ./app/data: {backup: contents}
```

Use the same [resource keys](setup.md) for preparation and backup. `"postgres:/var/lib/postgresql/data"` names a container target by service key. Do not declare another key resolving to the same resource. Adding `backup` preserves preparation semantics. A minimal installation policy can retain existing boundaries without authorizing setup to create their targets.

```yaml
directories:
  ./sessions:
    backup: symlink
  ./media:
    backup: mountpoint
```

`backup: symlink` expects a link. Without a target, preparation cannot create a missing link. `backup: mountpoint` requires a real mount. An absent mount must never become an ordinary directory. `backup: contents` includes data and does not by itself assert that the path must be mounted. Declare required identity and canary separately. The backup wizard needs explicit permission to introduce shared preparation properties.

An ordinary file or directory includes its contents. A symlink normally preserves only the link. A direct mounted file or directory normally becomes an empty placeholder unless that could simulate a known canary. Use `contents` explicitly to materialize an external link target or mounted subtree. Review its full size. This decision covers the target filesystem, leaving further mounts and links independently classified. Incidental links remain links. Direct external binds stay outside the archive. Shared prerequisites still apply to excluded storage.

## Retention

For each eligible stack and destination, order successful points by descending UTC start time. Use the maintenance host's local calendar. Apply last, hourly, daily, weekly, monthly and yearly in that order. Each later rule selects the newest point in each older uncovered period. Skip empty periods and consume earlier buckets through their boundaries, even when an ISO Monday week crosses a year. Repeated local hours during daylight saving fallback occupy one hourly bucket. See the [PBS pruning reference](https://pbs.proxmox.com/docs/maintenance.html#pruning) and [PVE backup guide](https://pve.proxmox.com/pve-docs/chapter-vzdump.html).

Zero skips a rule. All zero keeps everything. Protected and future points are retained outside quota selection. Preserve a successful point and the last confirmed image-bearing deployment even through long periods of files-only backups. An orphan, invalid policy, failed archive or failed image dependency cannot authorize deletion. Every retained image reference counts for GC. Reachability must be provable from the current inventory. Newer image-incomplete captures MUST NOT displace the last complete deployment through automatic pruning. Preserve the latest observed deployment, the latest confirmed IDs and the last complete, verified complete and fully covered verified points where available.

## Portable repository

```text
/mnt/backups/host01/
  .docker-kit.json
  images/
    <64 lowercase hexadecimal digits>.json
    <64 lowercase hexadecimal digits>.tar.gz
  stacks/
    ledger/
      ledger-20261223-070000Z.json
      ledger-20261223-070000Z.tar.gz
```

All metadata is UTF-8 JSON. Writers sort keys, use two-space indentation and a final newline. Use unique keys and bounded files (2 MiB per metadata file). Preserve unknown optional fields during edits. Treat an unsupported schema, wrong name, invalid structure or orphaned half of a pair as requiring investigation. A breaking change requires a new schema identifier. The toolkit revision is informational. Never derive write authority from metadata alone.

### Destination marker

```json
{
  "hostname": "host01",
  "schema": "docker-kit.destination/1",
  "uuid": "02368193-7b7b-4fb5-95a9-c6977febcb73"
}
```

The UUID is generated per initialization. Writes require the corresponding host-side record, marker, path and current mount checks. Do not copy an example marker into a repository. Independent recovery only needs the selected trusted recovery files.

### Shared pair fields

- `schema` selects `docker-kit.backup/1` or `docker-kit.image/1`. `docker_kit_revision` is the integer revision. `hostname` identifies the source. `timezone` records its zone. Authoritative UTC timestamps have second precision, for example `2026-12-23T07:00:00Z`. Companion local timestamps carry the UTC offset.
- `archive.filename` is the canonical sibling basename. Require the exact expected name, never a path from the manifest. `archive.size` is compressed bytes and `archive.sha256` is the full lowercase hexadecimal digest of those bytes. Validate length and checksum before trusting contents. A pair becomes visible for recovery when its manifest has been published.
- `verification` records UTC `last_attempt`, `last_success` when available, `result` (`passed`, `failed` or `interrupted`) and an optional sanitized `reason`. Never infer a successful verification from a missing record. Failure preserves the previous success. Interruption does not clear a known failure. Successful verification clears the failure reason. Verification is independent per pair and destination.

### Recovery point integrity

Compute this view within one destination. Require the stack pair and each image whose stack entry says `archived: true`. Keep artifact identities and independent results. Never persist an aggregate verdict that can go stale when a shared image changes.

| First applicable condition | Report |
|---|---|
| A required artifact cannot be located | Incomplete |
| A required artifact has known damage, a recorded failure or a conflicting platform | Failed |
| Current successful evidence is missing for any required component | Unverified |
| All required artifacts passed | Verified. Oldest verification is the earliest last success among the required components. |

A shared image may have been verified before the stack archive was created. The aggregate time describes the age of the evidence. Each component retains its own check times.

Report absent optional image bytes separately as unavailable. An incompatible platform can be a valid archive for another deployment. Preserve known damage independently, including when a later capture cannot claim that image. Mark missing images, unidentified replicas, files-only, historical, mixed-replica or unobserved coverage explicitly. A verified archive may still be a limited recovery point. No checksum proves application recovery. Use [inventory and verification](../docs/backup-restore.md#browse-and-manage-points) to inspect components, references, ages and affected stacks.

### Stack manifest

The base name is `<stack>-YYYYMMDD-HHMMSSZ` using `started`. The tar root is `<stack>/`. The archive is directly extractable. A stack manifest is a summary with no per-file inventory or environment dump.

| Field | v1 interpretation |
|---|---|
| `stack`, `stack_path` | Stack name and original absolute path. Require a safe explicit destination for relocation. |
| `started`, `started_local`, `completed`, `completed_local`, `duration_seconds` | Start and completion of this copy, with integer elapsed seconds. |
| `mode`, `protected`, `note`, `tags` | Hot or cold, boolean deletion protection, optional operator text and selection tags. Protection and note may be edited per destination. |
| `archive.uncompressed_size` | Included regular file bytes. Hardlink data counts once. Excludes tar headers and image artifacts. |
| `compose` | Effective `project`, ordered stack-relative `files`, selected `profiles` and `drift`. Boolean drift reports observed differences or supported agreement. JSON null means inconclusive. |
| `excluded_binds` | Direct external sources outside the stack archive. |
| `storage` | Map by `./relative/path` of significant resources. An empty map is valid. |
| `services` | Service key to configured `image` (possibly null), `build` boolean and `replicas`. Optional `unidentified` records observed members without a trustworthy image ID. Historical-only services can have `historical_only: true`. |
| `images` | Map by full `sha256:…` ID to boolean `archived` and applicable `platform`, `selected_manifest`, `repository_digests`, `created` and `image_size`. Current unarchived IDs require an explicit `limitation`. Historical evidence may lack bytes. |

A storage record contains `type` (`contents`, `symlink` or `mountpoint`), `backup` (the chosen policy), `size` in file bytes and observed `kind` (`directory` or `file`) where required. It can include original link `target` or mount `source`, `services`, `require_mount`, `canary` and `omitted: true` for a withheld mount placeholder. Nested resource totals can overlap. Never sum arbitrary storage rows or use an original path as automatic permission to write.

A replica records `number` (nullable), `name`, creation-time `image`, immutable `image_id`, pre-capture `state`, available `exit_code`, `source` and observation time `observed`. A source of `container` identifies direct evidence. `monitor` and `manifest` retain historical observation time. An empty replica list makes no deployment claim. Mixed IDs within one service must be reconciled manually. Members in `unidentified` use the same observation fields without an `image_id`. Do not invent IDs or reuse an old observation as current evidence.

Always attempt to preserve every identifiable deployed image. A stack point can record `archived: false` for `unavailable`, `export`, `transfer`, `capacity`, `unverified`, `damaged` or `platform`. Missing optional bytes do not invalidate a successful stack verification. Never reinterpret an `archived: true` dependency as optional because its bytes are missing. Derive `complete`, `incomplete`, `historical` or `files_only` coverage separately for each destination. Complete describes the observed identities at capture. It cannot establish service completeness or future restorability.

These are additive v1 fields. Existing archives require no conversion. Use r22 or later for inventory, restore and maintenance of new limited points. Earlier readers may refuse or misunderstand those records. Preserve unknown optional fields on updates.

### Image manifest

`image_id` is the full native SHA-256 ID. Only its 64 lowercase hex digits appear in library filenames. `repository_digests` lists exact registry references. `platform` records OS, architecture and optional variant. `created` and `image_size` come from image inspection. `archived` and `archived_local` are timestamps here. Stack image entries use the same word for a boolean presence claim at capture time. Optional `selected_manifest` identifies the selected OCI or Docker platform manifest by SHA-256 digest. When present, validate the selection as well as the parent ID. An older library without this field can supply evidence through its archive descriptors. Oversized registry digest lists may be omitted, leaving no registry fallback.

Each image tarball is a gzip-compressed Docker image save by immutable ID. Readers must check identity, platform, digest, structure and absence of implicit tag changes before loading. A registry digest, local image ID and compressed archive SHA-256 serve different purposes. Derive tag history, current references and counts from retained stack manifests. The library alone cannot establish which service used an image.
