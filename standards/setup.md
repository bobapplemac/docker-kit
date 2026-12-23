# Preparing a reusable Compose recipe

Keep application topology, images, ports and native initialization visible in [Compose](compose.md). Keep deployment-specific values in `.env`. Optional declarations tell a human or Docker Kit what the host needs before deployment. A recipe must remain usable with ordinary Docker Compose. Document manual preparation even when the wizard can perform every step.

## Recipe layout

```text
nextcloud/
  compose.yaml
  README.md
  .gitignore
  .env.example
  .env
  .docker-kit/
    config.yaml
    state.json
  nextcloud/
    build/Dockerfile
    html/
    ncdata -> /mnt/ncdata
    storage -> /mnt/Storage
    servername.conf
  postgres/
    data/
    initdb/00-settings.sql
```

Track the recipe, supporting files, manual instructions and an optional safe example. Ignore `.env`, `.docker-kit/`, private material, application data and local links. Keep deployment state out of configuration. Do not copy a complete list of Compose variables into a second file just to satisfy a convention.

Prefer `x-docker-kit` after `name`. Placing it last after `services` is equally valid. Use the same schema in local and host [configuration layers](settings.md). Empty mappings declare resources. Null and boolean shorthand do not. Lists, executable hooks, templated keys and arbitrary account options do not belong in setup metadata. Compact and expanded YAML are equivalent.

## Example declaration

This fragment illustrates host preparation. Check image-specific IDs, existing users and mount paths on the actual host. The [Miniflux](examples/miniflux/README.md) and [Ledger](examples/ledger/README.md) recipes are complete deployments.

```yaml
x-docker-kit:
  environment:
    DOCKER_HOSTNAME: {}
    NEXTCLOUD_DOMAIN:
      description: "Public Nextcloud domain"
      required: true
    POSTGRES_PASSWORD: {generate: "hex:32"}
    NCDATA_PATH: {default: "/mnt/ncdata"}
    SMTP_PASSWORD: {secret: true}
  directories:
    ./nextcloud/html: {owner: "33", mode: "0755"}
    ./nextcloud/ncdata:
      symlink: "${NCDATA_PATH}"
      require_mount: true
      canary: ".ncdata"
    ./postgres/data: {owner: "999", mode: "0700"}
    ./postgres/initdb: {mode: "0755", file_mode: "0644"}
  files:
    ./nextcloud/servername.conf: {mode: "0644"}
```

## Deployment variables

Use ordinary application variable names. No process controls such as `HOME`, `PATH` or `DOCKER_HOST`. A variable can be discovered without a declaration. Declare extra application inputs explicitly, including variables for a service that consumes `.env` via `env_file`. Declaring a variable does not inject it into a container.

| Property | Contract |
|---|---|
| `description` | Optional short help text. The variable name identifies the question. |
| `required` | Literal boolean. True requires a nonempty deployment value. False cannot relax a native requirement. |
| `secret` | Literal boolean. True masks the variable. False explicitly classifies it as public. |
| `default` | String suggestion for a missing value. Quote numbers and boolean-looking strings. Accepted metadata defaults become actual `.env` assignments. |
| `generate` | One of `hex:32`, `base64:32`, `base64url:32` or `uuid`, with a byte length of 1–256 for the first three. Use an appropriate length for the application. UUIDs are version 4. |

Generation uses random **source bytes**. Hex doubles that length. Standard Base64 retains padding and URL-safe Base64 omits it. Generation implies required and secret unless explicitly overridden. For example `INSTANCE_ID: {generate: uuid, secret: false}` makes the identifier public. Do not combine `generate` and `default`, even by inheritance. Choose a representation suitable for the consumer, especially in URLs. Administrators can always supply a compatible value instead. Existing credentials must never be silently replaced.

Native expressions retain their meaning. `${KEY?message}` requires presence, `${KEY:?message}` also rejects empty, `${KEY-default}` falls back only on absence and `${KEY:-default}` also falls back on empty. An ordinary `${KEY}` alone does not make a value mandatory. Multiple defaults can intentionally differ. Keep them in Compose.

An explicit answer wins over an existing assignment. For missing values respect native defaults before Docker Kit suggestions, then context such as the actual `DOCKER_HOSTNAME`, then a simple `.env.example` suggestion. An accepted native default normally stays inherited. A generator offers a value when appropriate. Resolve competing requirements deliberately. Never auto-activate template placeholders. Keep deployment interpolation separate from service-level `env_file` contents. Setup writes only the primary `.env`.

## Disclosure

Classify credentials explicitly. A generator is secret by default. Declared secrets and recognized references to them are masked in previews, diagnostic context, configuration and JSON unless the operator chooses `--show-secrets`. This applies to pipes and files too. For example, a URL containing `${POSTGRES_PASSWORD}` is concealed as a whole when that variable is classified. Variable names and ordinary structure remain useful. Keep names, descriptions, paths, comments, waiver explanations and identifiers free of sensitive data.

**Unclassified values can appear in full.** A name like `PASSWORD` can trigger an advisory classification warning. That heuristic never controls masking. Docker Kit cannot recognize an unrelated literal copy of a credential. Only declare `secret: false` deliberately. Review output before sharing. Native Docker commands, container inspection and backups can still expose secrets.

## Directories and files

Use `directories` and `files`, keyed by a host path such as `./data` or by a [bind reference](#bind-references). A declaration like `./data: {}` prepares a missing directory. New local files start empty. Distribute real configuration and seed data with the recipe. Existing content stays intact. A wrong type requires manual resolution, even for an empty object.

| Attribute | Scope |
|---|---|
| `owner` | The declared target. Use quoted identities as below. |
| `mode` | The declared target. Quote four-digit octal modes such as `"0750"`. |
| `symlink` | A stack-local link to an existing directory or file of the declared type. Attributes apply to that verified target. |
| `require_mount` | True requires an actual mount at the target. A path requires membership on that specific mounted filesystem. |
| `canary` | Directory only. A relative path to an ordinary regular file on that storage. |
| `recursive_owner` | Directory only. True extends its declared owner to descendants. Requires `owner`. |
| `directory_mode` | Directory only. Sets descendant directory permissions. |
| `file_mode` | Directory only. Sets descendant regular-file permissions. |

| Owner | Intended change |
|---|---|
| `"999"` | UID and GID 999, even without host names |
| `"999:1000"` | Different numeric user and group |
| `"999:"` or `":999"` | Only UID or only GID |
| `"ignition"` | Named user and identically named group |
| `"ignition:operators"` | Explicit named user and group |
| `"${PUID}:${PGID}"` | Resolve both identities from deployment inputs |

New directories default to `0755` and files to `0644`, owned by the invoking administrator. Existing targets retain unspecified attributes. Missing stack-local parents receive ordinary defaults or applicable explicit rules. Restrictive child properties never propagate upward. A more specific declaration overrides individual inherited attributes. Keep recursive rules for reviewed seed trees. A populated application's directory can contain millions of files with intentionally different modes. Routine reinspection skips recursive contents after preparation. Explicit maintenance can review them again.

## Bind references

```yaml
directories:
  "postgres:/var/lib/postgresql/data": {owner: "999"}
files:
  "postgres:/docker-entrypoint-initdb.d/00-settings.sql": {mode: "0644"}
```

Use the service **key** and absolute container target. Prefer direct stack-relative host paths when clearer. A reference is equally compliant and is useful when the source is parameterized. Native Compose resolves short or long syntax, overrides and profiles. An exact match wins, otherwise use the deepest containing bind. An intervening volume, config, secret or tmpfs cannot be silently skipped. Container read-only access does not prohibit host preparation. Use one authoritative declaration per resolved object. Ambiguity, duplicate objects, traversal, unresolved input and secret-derived host paths prevent preparation.

## External storage

Use an existing dedicated data location. A link target can be absolute or relative to the link's parent. A matching link stays in place. Correct an incorrect link only after checking the intended target. A missing external target, wrong object type, unexpected link, hard-linked file, special file or unclassified recursive mount boundary requires investigation. A link is never permission to follow arbitrary further links. Host configuration, other deployments and private administrative paths are unsuitable targets.

Use `require_mount: true` when the target itself is mounted. For `/mnt/library/media` on a filesystem mounted at `/mnt/library` use `require_mount: "/mnt/library"`. Bind mounts count and a nested mount has its own identity. A directory on the ordinary root filesystem can legitimately omit the requirement. The administrator mounts storage. Setup verifies it.

A canary such as `.online` can be an existing file created with `touch`. Its contents are irrelevant. Use a path without traversal or symlinks. On first preparation, verify the storage before accepting or creating it. An established marker going missing requires investigation and deliberate interactive recovery. Keep the private history across resets. A marker detects absence, not authenticity. Also consider a [read-only native file bind](compose.md#external-data-and-backups) with `create_host_path: false` to protect starts outside Docker Kit.

Explicit external permissions or recursive changes need extra care. Run with writers idle and inspect the exact plan. A storage prerequisite never opts a dataset into backup. Declare [backup coverage](backup.md#shared-resources) on the same directory or file when appropriate. A preserved link or mountpoint expects an existing object of that type. Use `symlink` to specify an actual link target if setup should create a missing link. Set `require_mount` explicitly before materializing contents that depend on an external filesystem. A missing mount must be restored by the administrator.

## Dedicated accounts

```yaml
accounts:
  ignition: {uid: 2003}
  worker: {uid: 2010, gid: 2011}
directories:
  ./worker: {owner: "worker", mode: "0750"}
```

Use a fixed positive UID. The optional GID defaults to that UID. The group uses the same name. A new system user has a locked password, a non-login shell, no created home, `/nonexistent` as its home path and no added supplementary memberships. A matching dedicated group may be reused. Check both numeric IDs and names on the host. Conflicts, privileged identities and unsuitable existing accounts require manual review. Reset, stack removal and toolkit removal leave accounts in place.

Use numeric ownership alone when adequate. No host account is required just because a container uses a particular UID. Never repurpose a host login or change a shared group's membership to satisfy a recipe.
