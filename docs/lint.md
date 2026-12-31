# Docker Kit inspection

To read a trusted recipe with local values in place, use [docker-kit show](show.md). Only declared secrets and recognized references are masked.

Use `docker-kit lint` after installation or `./bin/docker-kit lint` from a trusted checkout. Source inspection uses Debian python3 and python3-yaml. Install with the [main bootstrap](host.md). No privileged escalation is automatic.

```text
docker-kit lint [STACK|PATH | --host] [--source | --resolved | --runtime]
                [--project NAME] [--profile NAME ...] [--override FILE ...]
                [--env-file FILE] [--for backup|restore|monitor]
                [--waive | --unwaive | --waivers | --no-waivers]
                [-v] [-s] [--plain] [--format text|json | -j]
                [--show-secrets]
```

| Invocation | Evidence |
|---|---|
| `docker-kit lint` | Current conventional definition, otherwise host inventory. No parent walk. A bad local file never falls back to the host. |
| `docker-kit lint .` | Current directory only. Select interactively among ambiguous bases, otherwise specify the file. |
| `docker-kit lint nextcloud` | Named stack under the configured root even if a local directory has that name |
| `docker-kit lint ./nextcloud` | Explicit local directory. Absolute paths work too. Bare .yaml and .yml select files. |
| `docker-kit lint --source -sj compose.yaml` | Deterministic offline authoring. Reads stack preferences without Docker, .env or runtime access. A bare stack or --host needs host settings for discovery. |
| `docker-kit lint --resolved --profile admin --override prod.yaml ./web` | Trusted Compose resolution, active profile and explicit layer |
| `docker-kit lint --runtime nextcloud` | Also require local container inventory, including stopped containers |
| `docker-kit lint --host -v` | Summary and annotated stack reports. Use -j for structured inventory. |
| `docker-kit lint nextcloud --for backup` | Focus the exit decision on backup prerequisites. Restore and monitor are also supported. |

Recognize exactly compose.yaml, compose.yml, docker-compose.yaml and docker-compose.yml. Operations require one compose.yaml and accept one conventional compose.override.yaml, compose.override.yml, docker-compose.override.yaml or docker-compose.override.yml alongside it. They use the base first. Resolve ambiguous inputs before relying on readiness. `--project` is an expectation, never a native -p override. No arbitrary checkout-directory identity requirement.

## Intentional exceptions

Read the [selector and inheritance guide](../standards/settings.md) before broadening an exception. Use `--waivers` for effective exceptions and enforcement grouped by source. Text listings include explanations. Keep private details out of them. Use `-v` for history. JSON always returns the full lint report. `--no-waivers` restores all applicable findings for one inspection. Strict mode ignores waived warnings. With `--for backup`, a storage refusal still wins over strict mode even when the convention is waived.

```sh
docker-kit lint nextcloud --waive
docker-kit lint nextcloud --waivers -v
docker-kit lint nextcloud --unwaive
docker-kit lint nextcloud --no-waivers -sj
```

The two editing commands require an individual stack and interactive input, output and error streams. In a checkout use `--source` for literal settings without deployment resolution. Pick numbers such as `1,3-5`. Review the exact scope, including future matching warnings. Accept the suggested text, edit it (Ctrl-U clears the suggestion), or use N for boolean true. For interpolated reasons edit manually. Empty selection cancels. Save defaults to No. A successful save reruns inspection.

Withdrawal removes a local preference if ordinary inheritance enforces the rule. Otherwise it writes false, including when a broader subcheck would suppress the warning again. Review any more specific exceptions left in effect. The editor only changes `.docker-kit/config.yaml`. Use a regular single-link file owned by the invoking user without group or other writes. Keep other editors idle. The command takes an advisory directory lock, rechecks input bytes and local identity, and publishes by atomic replacement. An unrelated writer ignoring locks can still race a rename. Use simple two-space block mappings and one-line scalar entries. Complex mappings, extended attributes or inheritance directives can require manual edits. Recheck with `show --config -v` before retrying.

A trusted `ignore: true` stack appears separately in host inventory and contributes no aggregate readiness. Its containers are counted once. Invalid settings and untrusted paths cannot cause exclusion. Inspect a stack directly to see its findings. Source-only selection reads only the named base and explicit overrides for checks. Automatic discovery accounts for a conventional override when deciding exclusions.

## Evidence boundaries

On an installed [networkless host](networkless.md), resolved inspection checks runtime mode, attachments, links and published ports (`NET-06/networkless`). Missing or incompatible build networking produces separate advice (`NET-06/networkless-build`). No build runs. A waiver cannot change Engine authorization or restore eligibility. If the host profile is unreadable, review the missing evidence before proceeding. Source inspection and portable recipes make no such host-specific demands.

Automatic inspection uses owner-controlled installed inputs. For an ordinary checkout it asks before invoking Compose on a terminal and otherwise reports the skipped layer. Use --source for untrusted input. Explicit resolution is a trust decision. Never pass an unreviewed project to privileged Compose. Readable regular source only, no stdin or remote input. Local includes, extends, providers, dynamic environment paths and ambiguous references may yield incomplete coverage. Network isolation cannot confine local file access.

Resolved inspection runs Docker Compose config with selected files, a private Docker configuration, minimal environment, network namespace and dummy socket. No build, pull, hook or registry lookup. Missing namespaces or plugin support produce diagnostics. The base directory sets native relative paths. Avoid interpolating HOME and DOCKER_CONFIG because the CLI runs in a private temporary home. One conventional override (compose.override.yaml, compose.override.yml, docker-compose.override.yaml or docker-compose.override.yml) is detected automatically, or repeat --override in order with distinct basenames. Explicit relative arguments use invocation cwd. Source checks apply to fragments without requiring a project name or canonical fragment filename. Resolved findings without unique origins have no caret.

The selected interpolation file is local .env or an explicit --env-file. Compose controls interpolation. The all-profile definition pass preserves env_file references, with a separate active render for service environments and profiles. Repeat --profile or quote '*' to include all profiles. Inactive services can still require interpolation. A second native comparison checks a limited set of safe shell settings such as TAG, PORT, DOCKER_HOSTNAME and VERSION. Local application variables including DOCKER_HOSTNAME, DOCKER_APP and TZ are supported. Docker context, configuration and socket selection, alternate Compose inputs and subprocess controls are restricted. Other referenced inputs are reported conservatively. Dynamic references, indirect dotenv dependencies and template usage cannot be exhaustively inferred. No environment value or native error text is copied into the report.

## Reading a host report

Host discovery examines immediate stack directories and local container labels. It never follows a path from a container label. Stopped containers count toward inventory. Use `--host -v` to expand a row or inspect one stack by name. A question mark marks unavailable or incomplete evidence. A plus after a drift count means the number is a lower bound.

### Health and scale

A process without a health signal is **running**. Docker health signals distinguish starting, healthy and unhealthy containers. Paused containers and mixtures of working and failed, stopped or missing replicas can produce **degraded**. A stack with no containers is undeployed. A normal exit or a common stop signal counts as stopped. An out-of-memory kill, dead container or unexpected nonzero exit counts as failed. Engine status alone cannot always distinguish a deliberate stop from a failure.

A successful task named by a `service_completed_successfully` dependency counts as completed and leaves its dependents' health visible. Other services are treated as persistent by default. HEALTH-01 warns about unhealthy services and confirmed absent or disabled checks, accepts inherited image checks and reports unknown image defaults as information. A confirmed missing check required by `service_healthy` is a configuration error. Ordinary health warnings alone do not block operations. A deployed member can lack a probe while a new definition provides one. Docker Kit compares the supported probe command separately and evaluates dependency validity against the intended configuration. Unhealthy runtime evidence stays visible.

For a process supervised without an optional probe, `HEALTH-01/healthcheck@app: true` in `lint.waivers` acknowledges a missing or explicitly disabled check on service `app`. The host row still says Running. Only active health warnings add the warning marker. Even a rule-wide waiver leaves actual failures, unknown image evidence and required dependency errors visible. Monitoring and readiness use the original evidence. Compare with `docker-kit lint --no-waivers`.

For services in the active model, the comparison counts existing replicas against explicit `scale` or `deploy.replicas`. Stopped replicas still exist. Additional replicas without a declared target may reflect a command-line override. The report shows the observed count and leaves the intended count unknown. Unselected profiles need no deployment. Their existing members are still compared against all-profile definitions, without assuming an active target. A failure to expand optional service environments preserves independently resolved active evidence. Missing required files still matter. One-off and unmatched containers remain visible in inventory with partial coverage.

### Differences and readiness

DRIFT-01 compares hostname, container name, image references and identities, command and entrypoint, environment, probe command, restart policy, network attachments and declared aliases, published port bindings, CPU, memory and PID limits and replica counts. Check the affected replica when a service has several. Environment findings show names only. Additional names require reliable image defaults. Command arguments, health check arguments and environment values stay private. Resolved identifiers, addresses and image references can still be sensitive.

**Which image would the local reference select?** Runtime inspection queries only the local Engine. It never pulls, builds or consults a registry. A changed local tag or rebuilt image can select a different immutable ID while a container continues using the earlier one. That difference alone proves neither a newer application version nor a future recreation. Explicit build names and ordinary Compose `project-service` build names participate. Editing a Dockerfile without rebuilding leaves no new image to compare.

| Evidence | Interpretation |
|---|---|
| `postgres:18` and `docker.io/library/postgres:18` | Equivalent Docker Hub spelling. A source change can still cause recreation. |
| `postgres:latest` changed to `postgres:18` | Reference drift even if the IDs match. |
| Same reference, different immutable IDs | Local identity drift. An index may change while its selected manifest stays the same. |
| Reference missing locally | Availability warning and incomplete identity comparison. A distinct reference change remains visible. |
| Inconclusive lookup or platform selection | Report the limitation. Never infer that a tag is missing from a timeout or access failure. |

No availability warning is needed for an absent inactive member or a service scaled to zero. Present members still contribute evidence. Pinned platform and image index comparisons distinguish Engine IDs from selected manifests. Cross-platform or unknown selection may require manual review. A changed image can limit comparison of individual defaults. Matching defaults remain comparable.

A removed override can change the next deployment. Inherited arguments need reliable defaults from the applicable immutable image. A newly pulled image cannot supply the original container's creation defaults. Generated names use the project, service and replica number. Hostname comparison uses the short container ID for private namespaces and the local hostname for host networking.

On the tested Engine 29.10.2 with Compose v5.8.1, an omitted entrypoint inherits the image entrypoint and an empty list clears it. A nonempty entrypoint suppresses the image command unless arguments are supplied. With no nonempty entrypoint and no command arguments, the Engine used the image command even for an empty command list. Check effective behavior on other versions before relying on empty overrides.

Coverage excludes filesystem contents inside images, registry changes, build inputs, arbitrary Engine defaults, deep network settings and unlisted fields. Shared network namespaces are compared when one owner is identifiable by full container ID. Ambiguous owners and dynamic port ranges limit those comparisons. Other unambiguous ports remain comparable. A clean drift indicator covers the supported fields. A question mark indicates insufficient comparison evidence and a plus sign marks a lower bound. Health remains independent of supplementary drift evidence.

**Deployment considerations** are conditional advice. Compact reports call out possible replica reductions. Use `-v` to see completed initializers that may run again, stopped services that may start, members outside the profile selection, spelling changes and relevant image or platform caveats. These never count as drift, warnings, waiver targets, alerts or operational authority. A native dry run can contact registries and can differ from an actual deployment. Docker Kit does not run one for inspection.

[Readiness](checks.md) covers inspected prerequisites. Project membership, deployment paths, bind sources, targets and access modes are checked independently. Ordinary differences produce a warning and a drift record during backup. Review them before relying on an identical future deployment. Storage and identity failures remain blockers. A checkout or different input selection cannot establish installed readiness. Operations recheck their own inputs, mount identity, capacity, archive safety and approval as applicable.

| Readiness | Interpretation |
|---|---|
| Ready | Mandatory inspection prerequisites passed with no known comparison gaps. |
| Ready with limitations | Mandatory prerequisites passed. Supplementary comparisons are incomplete. Currently these affect backup only. |
| Blocked | At least one confirmed blocker. Other limitations remain visible. |
| Unknown | Required evidence is unavailable or inconclusive. |
| Not applicable | The selected inputs are outside the installed operation scope. |

For example, a service using another container's network namespace can be healthy while its network comparison is unavailable. This alone leaves backup eligible. A missing source for a required bind still blocks backup. A pure source report omits operational readiness.

`STOR-02/storage-policy` prompts review of significant links and nested mounts with safe default coverage. [Backup setup](backup-restore.md) records deliberate choices. An incomplete restore marker remains actionable even if no Compose filename has been published. Inspect the partial data before considering a retry.

Human reports group findings by purpose, preserving source order within each group. Use compact output to find the first issue and `--verbose` to understand it. The rule ID, line and column refer to the authored file. A clean result means the selected **source** checks completed with no findings. An absent environment, bind source or Docker image is outside source-only scope. Review changes, rerun lint and use native Compose with trusted inputs before deployment. Ordinary lint is read-only. A lint report, success code or waiver cannot authorize backup, restoration, setup, cleanup, monitoring or repair.

[Clean output](../tests/fixtures/lint/beacon.txt) · [Multi-service input](../tests/fixtures/lint/gateway/compose.yaml) · [Compact](../tests/fixtures/lint/gateway/compact.txt) · [Verbose](../tests/fixtures/lint/gateway/verbose.txt) · [JSON](../tests/fixtures/lint/gateway/report.json)

## Stack preparation

A trusted resolved inspection can report [setup](setup.md) independently of backup, restore and monitoring. An offline `--source` run never examines deployment values, setup progress, host resources or mount identity. Select `--resolved` to inspect local preparation without Engine access. This cannot verify external networks. Runtime inspection can add that evidence.

| Setup state | Meaning |
|---|---|
| Not started | Outstanding requirements without recorded progress |
| Incomplete | Some setup progress, requirements outstanding |
| Complete | Previously completed, current inspected requirements satisfied |
| Verified | Requirements satisfied without a completion record |
| Attention required | A discrepancy after recorded completion |
| Unknown | Insufficient evidence for a determination |

Use `-v` for affected requirements. Routine lint skips recursive contents. Hosts list applicable setup results per stack. A manually prepared installation can be verified. A missing declared directory on a new recipe does not by itself fail strict inspection. Missing requested native evidence, confirmed invalid inputs and independent operational blockers keep their usual exits. A prior completion record never replaces an actual check. For automation, require both `docker-kit lint --strict` and `docker-kit setup --check`.

`CFG-05` suggests classifying likely secrets. `SET-01` suggests preparation or verification for missing binds, local directories, links and external storage. `SET-03` flags world-writable recursive modes. Review the proposed YAML in verbose or JSON reports. These are advisory, waivable recommendations. A waiver cannot satisfy a declared requirement. Change [configuration](../standards/settings.md) deliberately to withdraw a declaration. `SET-06` records independently enforced [storage evidence](checks.md).

## Presentation and disclosure

Compact text omits excerpts. Verbose text and JSON mask [declared secrets and recognized references](../standards/setup.md#disclosure) by default. Only `--show-secrets` explicitly requests disclosure. Terminal, pipe and file use the same policy. The flag has no effect on policy or exit status. Raw private command arguments and runtime environment values stay out of comparison diagnostics.

**Unclassified credentials can still be visible.** Names and value patterns never determine masking. Explicit `secret: false` suppresses the classification suggestion. A classified reference can hide an entire URL or other scalar. An untrustworthy declaration can withhold wider context. Keep identifiers and explanations public and review any output before sharing. A source-only run sees the selected source files and configuration layers. Pass explicit overrides to include their metadata.

Compact output aligns locations, severities and rule IDs. Verbose adds subchecks, nearby lines, short affected blocks, expected order and advice. A caret marks the primary span, tildes identify a reference and a plus marks missing separation. Long ranges collapse. The original coordinates still apply when clipping, redaction or uncertain display widths preclude a pointer. Controls and direction overrides are escaped even in unredacted output. Only interactive text with a usable TERM gets color. `--plain`, TERM=dumb or the presence of NO_COLOR suppress it. Pipes and files never change disclosure.

## Automation

`--json` equals `--format json`. Use `--verbose` only with text. Use `-h` for help, `-v` for verbose, `-j` for JSON and `-s` for strict. Combine compatible switches such as `-sj`. Conflicting disclosure or format selections are rejected. `--strict` changes only exit policy. In descending priority:

| Exit | Meaning | Response |
|---|---|---|
| 2 | Usage or inspection failure | Fix command selection, permissions, dependency or limits. Treat any partial result as incomplete. |
| 1 | Invalid input | Fix encoding, YAML syntax, empty input, duplicate explicit keys or undefined aliases first. |
| 3 | Incomplete requested evidence | Inspect the affected expression or inherited data with the intended native inputs. |
| 5 | Confirmed blocker for --for | Resolve operation-specific findings. |
| 4 | Strict mode with active warnings after complete inspection | Review the warnings. |
| 0 | Completed successfully, including ordinary warnings and eligible limited readiness | Use counts to distinguish clean from warnings. |

The first matching exit status wins in table order (2, 1, 3, 5, 4, 0). A supplementary limitation alone permits exit 0. A confirmed local absence also produces a warning, so strict mode can return 4. A confirmed host storage failure can preclude a dependent live comparison. The raw prerequisite remains unknown in that case, with the confirmed blocker reported directly. Independent required unknowns still take precedence. A focused operation outside its applicable scope also returns 3. Without `--for`, a blocked readiness row alone does not request exit 5.

A shell can capture both the status and the complete document. Use a caller-owned private directory outside the project for redirected reports.

```sh
rc=0
./bin/docker-kit lint --source --strict --json ./compose.yaml > "$scratch/lint.json" || rc=$?
jq -e --argjson rc "$rc" '.schema == "docker-kit.lint/2" and .exitCode == $rc' "$scratch/lint.json" || exit 2
exit "$rc"
```

Valid invocations emit one UTF-8 report on stdout, including failed input reads. Usage errors, launch failures and unexpected fatal errors may have only a short stderr diagnostic. Treat missing, partial or unrecognized output as a failed inspection.

### JSON contract

- `schema` is docker-kit.lint/2. `standard` identifies the workshop baseline and `ruleset` the selected subset, source-3. `scope` records template stage, logical input basename, nullable expectedProject and declaredProject (literal name when known, withheld for unsafe identifiers). Top-level `strict` records exit policy. `redacted` records presentation. `coverage.source` is complete, partial, blocked by invalid input, or failed. Explicit source lint leaves native and runtime not_requested. Integrated reports add coverage, scope, prerequisites, readiness and available runtime facts. Host JSON uses docker-kit.host/2 with stack reports, unmanaged workload inventory and selection errors.
- Version 2 retains the readiness string map. For backup, restore and monitor values are `ready`, `ready_with_limitations`, `blocked`, `unknown` and `not_applicable`. Integrated reports include `limitations` with service, container, comparison check, reason and affected operations. See `findings[].blocks` for individual operation attribution and `prerequisites` for mandatory evidence. Supplementary gaps use DRIFT-01/coverage and `comparison`. They can make `coverage.runtime` partial without a failed prerequisite or uncertain health.
- Findings with a catalog rule include `reference` with title, repository-relative path, anchor and GitHub URL. Installed URLs use the public receipt commit if its catalog digest matches. Checkouts and missing provenance use main. Links are generated offline. Verbose text displays the corresponding section title.
- The JSON coverage key `native` still denotes Resolved. The runtime object retains `containers`, `changes` (distinct categories) and `health` (now the aggregate status in a one-element list). It adds per-container `inventory`, per-service `services`, `differences` and `differenceCount`. The count includes both material differences and independent path, service and bind discrepancies listed in findings. Only entries with `material: true` in differences represent ordinary configuration drift. Use coverage to qualify counts.
- Runtime diagnostics use DRIFT-01 and HEALTH-01 from the [catalog](../standards/rules.json). Restart, hostname, container_name and environment retain their check names. Replica discrepancies replace the earlier missing check. Operational checks retain their own identifiers. An image difference has a `facts` list (`reference`, `identity`, `manifest` where established), `imageReference` and available `deployedId` and `localId`. An availability limitation uses `comparison: local-image`. The existing diagnostic `reference` remains the standards link. `runtime.considerations` carries service, check, conditional message and compact visibility separately. An unknown scale uses JSON null for expected and missing counts.
- `findings` follows source order, unlocated last, then domain, rule, subcheck and semantic target for ties. Each entry has a domain (source, inspection, settings, standard or an evidence stage), nullable rule, stable check, raw result, severity, evidence, target, location, optional related spans, message, observed, expected, why, action and snippet. An unavailable detail is null. Result deviation means warning, invalid or failed means error, unknown has null severity. Missing evidence limits only the affected check. A warning may have an ambiguous target.
- Stable identity within a caller-selected project combines domain, rule, check, evidence and target. Targets use service and property where relevant. Known items use a key or port tuple rather than a list index. Ambiguous targets are marked. Do not persist permissions based on ambiguous targets, line numbers or human wording.
- Positions use one-based Unicode code points and an exclusive end. Quotes count. Ignore an initial BOM. A CRLF pair counts as one line break. Related positions identify the original declaration, ordering reference, earlier separator boundary or first short port style. Only locations refer to source coordinates. Sanitized excerpts can differ in length.
- `summary` includes errors, warnings, unknown, info and waived, with zeroes. Warnings count active warnings only. Waived counts individual suppressed deviations. Informational findings are neutral. `exitCode` matches the process status. Source reports omit timestamps and absolute input paths. Host inventory includes the configured root. The optional `readiness.setup` uses `not_started`, `incomplete`, `complete`, `verified`, `attention_required` or `unknown`.
- When applicable `setup` includes status and outstanding evidence, with verified rows, variable names, proposed values by name and `descendantsNotInspected` where available. Findings can contain a `suggestion` with a minimal metadata fragment. Check `settings.origins` for provenance. No saved setup history or lint report authorizes privileged work. For planned resources `changes` counts all actions. `descendantChanges` counts changes found during traversal and `recursive` flags a positive count. `inheritedChange` marks a target attribute change inherited from a parent. Lint skips recursive traversal.

- Version 2 adds `disposition` (active or waived) to findings. A matched `waiver` records selector, value and origin even for enforcement or temporary bypass. `waiversDisabled` records the CLI bypass. Filter on disposition before counting active findings. Read `blocks` and `prerequisites` independently.
- `settings` includes effective values, origins, history with path arrays, resolution diagnostics and validity when the source mapping can be inspected. For invalid or incomplete settings, treat values as partial evidence only. Read the diagnostics. Classified references in explanations are masked by default. Missing settings evidence never authorizes suppression. Host `ignored` contains stack names, origins and container names or null if inventory was unavailable.

### Scope and limits

See [source conventions](../standards/compose.md) and the [coverage index](../standards/rules.json). Partial coverage lists the implemented subchecks and includes recommendations requiring resolved evidence. The inspection table separately defines mandatory phases. CORE-02 and FMT-03 are tested read-only invariants. Outside means no verdict. A complete inspection never claims passes for unimplemented rules.

- The parser keeps duplicate keys and original positions without constructing YAML objects. Explicit duplicates in the same mapping block ordinary checks. Includes, extends, merges and opaque aliases can leave evidence unknown. Lint does not expand a graph or guess inherited ordering. Unclassified service keys suspend spacing across them. Known properties still have relative order. Multidocument input is incomplete. Novel syntax may need a native check.
- Source order uses a longest already-ordered subsequence. A displaced property receives one move hint. Recheck gaps after moving it. Comments directly attached to the next key stay with it. Unclear boundaries and block scalar endings are skipped. Flow collections have no blank-line requirement inside them. Indentation checks exclude ambiguous continuations. Legal indentless lists get a house-style warning.
- `image: postgres:${VERSION}` declares a tag position. A whole `${IMAGE}` can leave tag evidence unknown. No variable is evaluated. Ordinary missing deployment inputs alone never cause exit 3 in source mode. Literal references and numeric port syntax are checked conservatively. Lint cannot certify Docker image grammar or intended network behavior.
- The source-3 catalog retains all IDs. FMT-01 adds anchor, alias and merge-key warnings. A merge absorbs its direct alias warning. FMT-05 adds leading-blank, header-gap, trailing-space, separator-space and property-gap. ID-02 adds name-style. CFG-01 adds label-mapping and label-quoted-value. NET-04 adds consistent-quoting, using the first recognized short form as a comparison point. The catalog supplies both ordering tables and the allowed standards subchecks.
- A variable registry leaves a literal final component inspectable. A variable host port does not hide a missing protocol on a literal target. A parameterized published field can prevent a stable item selector without changing the result. A whole variable short form can still be unknown. List-style environment earns one mapping warning. Labels with interpolated list keys are exempt.
- The input budget is 2 MiB, 100,000 parser events, 128 collection levels and 1,024 aliases. Each source inspection has a ten-second alarm. Host discovery accepts up to 4,096 root entries and 128 projects. Each Docker call allows 30 seconds and up to 8 MiB on stdout. Reserve one of 500 finding slots for a limit error. A conservative 1 MiB source diagnostic budget includes room for excerpts independent of disclosure. Limit failures return 2. A diagnostic prefix is never a completed report.
- For an external agent, share a reviewed redacted report and the matching standard. Request a small diff that preserves application behavior, comments, interpolation, paths and port bindings. Review and recheck with the same selection. No automatic upload or execution.

## Verification

Run `python3 -B -m unittest discover -s tests` locally. The [fixtures](../tests/fixtures/lint) exercise source checks and disclosure. See [canonical examples](../standards/examples) for deployment patterns. Set KIT_NATIVE_TESTS=1 to include isolated Compose integration. Run tests/validate-vm.sh --disposable-vm only inside a disposable Debian guest.
