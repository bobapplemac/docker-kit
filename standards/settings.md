# Stack preferences and intentional exceptions

Compose remains the deployment definition. A stack without Docker Kit preferences needs no extra files. To keep an upstream image reference as written, put this in `.docker-kit/config.yaml` beside the primary Compose file.

```yaml
lint:
  waivers:
    IMG-01@caddy: true
```

Use the exact service key. An alias, a hostname and a container name can all differ from that key. The exception affects every matching warning now and later. It never validates the deployment, silences health failures or drift, authorizes an operation or fixes missing evidence.

## Where a preference belongs

Read down the table from highest priority to lowest. Only applicable, explicit command choices take precedence. For instance `lint --no-waivers` bypasses suppressions for one run without changing the saved map.

| Source | Location | Purpose |
|---|---|---|
| Command | Explicit arguments | Temporary selection or bypass |
| Local | `.docker-kit/config.yaml` at the stack root | This installation |
| Recipe | Top-level `x-docker-kit` | A deliberate choice shared by clones |
| Host | `defaults` in `/etc/docker-kit.yaml` | Starting preferences for stacks on this host |
| Built-in | `ignore: false` and an empty waiver mapping | Ordinary discovery and enforcement. See [backup defaults](backup.md#settings) for enrollment, coverage and maintenance. |

The three YAML locations take exactly the same properties. Keep host-only `stack_root` and monitoring service settings at the host root. Inheritable `monitor.backup` belongs inside the preference layer. Keep the local file sparse. Missing, empty and comment-only files are normal. Exclude `.docker-kit/` and `.env` from Git and protect them alongside the application data. Ordinary stack backups include both. The private directory contains operator settings in `config.yaml` and separate machine progress in `state.json` when needed. Use `.env` for deployment variables. Keep generated state and history out of these settings.

This host example sets a default for the exact service key `caddy`.

```yaml
stack_root: /opt

defaults:
  lint:
    waivers:
      IMG-01@caddy: "Keep the upstream tag choice"
```

In a recipe, prefer the extension after `name` and before network declarations. A final extension after `services` is also valid. This fragment deliberately enforces the image convention and accepts implicit transport for Caddy.

```yaml
name: gateway

x-docker-kit:
  lint:
    waivers:
      IMG-01@caddy: false
      NET-04@caddy: "Use the default TCP protocol"
```

Do not put Docker Kit configuration on a service, in labels or in additional sidecars. There is one evolving schema without a version field. Use `ignore` and `lint.waivers` as described here. The [preparation schema](setup.md) defines `environment`, `accounts`, `directories` and `files`. The [backup policy](backup.md) defines `backup` and `monitor.backup` in the same layers. Unknown settings are errors. Review diagnostics before migrating renamed settings.

## Inheritance before matching

Scalars replace earlier values. Mappings merge recursively. An empty mapping introduces a declaration without changing inherited properties. Lists (backup tags and targets) replace the entire inherited list. Omission keeps the inherited value. YAML null, including an unfinished `ignore:`, is invalid.

A standalone `{inherit: builtin}`, `{inherit: host}` or `{inherit: recipe}` selects that earlier **effective** layer at the same path. Use only a lower layer. Host defaults can select builtin, a recipe can also select host, and local preferences can select any of the three. Do not combine `inherit` with siblings. If the selected layer has no such preference, that entry disappears.

For the host and recipe above, this local file restores the host's image exception, removes the recipe's network exception and explicitly opts into discovery.

```yaml
ignore: false
lint:
  waivers:
    IMG-01@caddy: {inherit: host}
    NET-04@caddy: {inherit: builtin}
```

To discard **all** inherited waiver preferences, use this alternative.

```yaml
lint:
  waivers: {inherit: builtin}
```

Selected Compose files contribute in order, base first. Each extension contributes to the same recipe layer. Later declarations replace identical scalar keys. An inheritance directive selects a lower snapshot, even in an override. Docker Kit reads authored mappings to retain this intent and the file and line of each declaration. Docker's normalized model is authoritative for application behavior. Avoid tags, aliases and merge keys in settings. Never assume that a YAML merge or a Compose override tag has Docker Kit reset semantics.

For a local deployment that prepares its own database path, withdraw that exact declaration. Other recipe requirements still apply. A lint waiver never performs this withdrawal.

```yaml
directories:
  ./database/data: {inherit: builtin}
```

## Exact selectors

Use `RULE[/subcheck][@service]`. Read the [catalog](rules.json) and verbose diagnostics for actual names. Use no wildcards, paths, expressions, occurrence numbers or fingerprints. A stack-level finding cannot match a service selector. Resolve each identical selector across layers first. **Then** use the first matching row below, regardless of source layer or YAML order.

| Priority | Selector | Scope |
|---|---|---|
| 1 | `FMT-05/property-order@caddy` | One subcheck on one service |
| 2 | `FMT-05@caddy` | The rule for this service |
| 3 | `FMT-05/property-order` | This subcheck across the stack |
| 4 | `FMT-05` | The entire rule |

`true` waives. A nonblank string waives and explains. `false` enforces, even when a less specific selector would waive. Quoted `"false"` and `"true"` are **explanations** and both waive. Use genuine booleans to express intent. Do not include credentials. Quote strings that might look numeric or otherwise be typed by a YAML reader.

```yaml
lint:
  waivers:
    FMT-05: true
    FMT-05/property-order: false
    FMT-05@caddy: true
    FMT-05/property-order@postgres: true
```

Caddy and Postgres can both depart from property order. Redis must follow property order. Other FMT-05 conventions are waived for all three. If a recipe waives `IMG-01@postgres`, a **local** `IMG-01: false` still leaves Postgres waived. To enforce it, set `IMG-01@postgres: false` locally. Selecting builtin on that entry instead removes it and lets any broader selector decide.

Malformed selectors and unknown rules or subchecks produce unsuppressible warnings. Unused valid exceptions, including absent services, need no action. Invalid values and unresolved explanations cannot grant exceptions. Review all diagnostics before relying on a settings view.

## Deployment values and discovery

Only strings can interpolate. For instance `IMG-01@caddy: "${RATIONALE:-Keep upstream defaults}"` accepts the selected deployment value or uses a default. Keys and selectors are literal. Host waiver explanations are literal. Setup supports deployment expressions in string defaults and applicable resource attributes across all three layers. Write `ignore: false`, never `ignore: "false"` or an expression. A string resolving to the text `false` remains an explanation. Empty or whitespace-only explanations are invalid.

Set `ignore: true` to exclude a trusted stack from automatic host inspection, aggregate readiness, automatic backup selection and automatic monitoring discovery. It stays visible as ignored inventory. Explicit inspection, preview and backup still work, including when run from that directory. Ignoring never authorizes cleanup. A waiver of a storage convention can coexist with a backup refusal. Check the actual operation's prerequisites.

## Inspect before changing

```bash
docker-kit show --config --verbose
docker-kit lint --waivers
docker-kit lint --no-waivers --strict
docker-kit lint --source --strict --json compose.yaml
```

Use trusted deployment inputs to resolve interpolated explanations. Source-only runs never read `.env`. They report missing explanation evidence instead of granting an uncertain exception. Review the effective values, their origins and any explicit withdrawals. Only declared secrets and recognized references are masked. Review output before sharing. Use `--show-secrets` only in private. Ordinary inspection never edits the recipe. To manage local exceptions interactively, use `docker-kit lint --waive` or `docker-kit lint --unwaive`.
