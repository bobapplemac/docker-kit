# Docker Kit inspection

Use `docker-kit lint` after installation or `./bin/docker-kit lint` from a trusted checkout. Source inspection uses Debian python3 and python3-yaml. Install with the [main bootstrap](host.md). No privileged escalation is automatic.

```text
docker-kit lint [STACK|PATH | --host] [--source | --resolved | --runtime]
                [--project NAME] [--profile NAME ...] [--override FILE ...]
                [--env-file FILE] [--for backup|restore|monitor]
                [-v] [-s] [--plain] [--format text|json | -j]
                [--redact | --unredacted]
```

| Invocation | Evidence |
|---|---|
| `docker-kit lint` | Current conventional definition, otherwise host inventory. No parent walk. A bad local file never falls back to the host. |
| `docker-kit lint .` | Current directory only. Select interactively among ambiguous bases, otherwise specify the file. |
| `docker-kit lint nextcloud` | Named stack under the configured root even if a local directory has that name |
| `docker-kit lint ./nextcloud` | Explicit local directory. Absolute paths work too. Bare .yaml and .yml select files. |
| `docker-kit lint --source -sj compose.yaml` | Deterministic offline authoring. No Docker, .env or deployment access. A bare stack or --host needs host settings for discovery. |
| `docker-kit lint --resolved --profile admin --override prod.yaml ./web` | Trusted native resolution, active profile and explicit layer |
| `docker-kit lint --runtime nextcloud` | Also require local container inventory, including stopped containers |
| `docker-kit lint --host -v --redact` | Summary and annotated stack reports. Use -j for structured inventory. |
| `docker-kit lint nextcloud --for backup` | Focus the exit decision on backup prerequisites. Restore and monitor are also supported. |

Recognize exactly compose.yaml, compose.yml, docker-compose.yaml and docker-compose.yml. Operations still select canonical compose.yaml only. `--project` is an expectation, never a native -p override. No arbitrary checkout-directory identity requirement.

## Evidence boundaries

Automatic inspection uses owner-controlled installed inputs. For an ordinary checkout it asks before invoking Compose on a terminal and otherwise reports the skipped layer. Use --source for untrusted input. Explicit resolution is a trust decision. Never pass an unreviewed project to privileged Compose. Readable regular source only, no stdin or remote input. Local includes, extends, providers, dynamic environment paths and ambiguous references may yield incomplete coverage. Network isolation cannot confine local file access.

Native config runs with selected files, a private Docker configuration, minimal environment, network namespace and dummy socket. No build, pull, hook or registry lookup. Missing namespaces or plugin support produce diagnostics. The base directory sets native relative paths. One conventional override is detected automatically, or repeat --override in order with distinct basenames. Explicit relative arguments use invocation cwd. Source checks apply to fragments without requiring a project name or canonical fragment filename. Native findings without unique origins have no caret.

The selected interpolation file is local .env or an explicit --env-file. Compose controls interpolation. The all-profile definition pass preserves env_file references, with a separate active render for service environments and profiles. Repeat --profile or quote '*' to include all profiles. Inactive services can still require interpolation. A second native comparison checks a limited set of safe shell settings such as TAG, PORT and VERSION. Other referenced inputs are reported conservatively. Dynamic references, indirect dotenv dependencies and template usage cannot be exhaustively inferred. No environment value or native error text is copied into the report.

Host discovery examines immediate stack directories and local container labels. Never follow a path from a container label. Health reflects observed container state. Drift covers project paths, service membership, volumes, binds and a subset of explicit hostname, name, environment and restart settings. A zero count applies only to inspected fields. Image contents, deep network, resource and command equivalence remain deferred. An inaccessible socket or blocked comparison cannot prove agreement.

[Readiness](checks.md) covers inspectable prerequisites, never future mount identity, capacity, archive safety or approval. A different configuration scope may leave readiness unknown. A checkout is outside canonical operational scope. Runtime and operational evidence never authorizes another command. The operator must rerun the actual operation.

Use compact output to find the first issue and `--verbose` to understand it. The rule ID, line and column refer to the authored file. A clean result means the selected **source** checks completed with no findings. An absent environment, bind source or Docker image is outside source-only scope. Review changes, rerun lint and use native Compose with trusted inputs before deployment. Lint never rewrites a file. A lint report, success code or future waiver cannot authorize backup, restoration, setup, cleanup, monitoring or repair.

[Clean output](../tests/fixtures/lint/beacon.txt) · [Multi-service input](../tests/fixtures/lint/gateway/compose.yaml) · [Compact](../tests/fixtures/lint/gateway/compact.txt) · [Verbose](../tests/fixtures/lint/gateway/verbose.txt) · [JSON](../tests/fixtures/lint/gateway/report.json)

## Presentation and disclosure

| Output | Without an explicit disclosure option |
|---|---|
| Compact | One line per finding with no excerpts |
| Verbose to any destination | **UNREDACTED**, including nearby source, comments and credentials |
| JSON, including a terminal | Redacted |

`--redact` and `--unredacted` override these defaults. Compact output still omits excerpts. Explicit unredacted JSON or verbose output can disclose secrets and nearby comments. Never use it for a shared terminal, recording, automated logging or external agent without reviewing the content. A TTY can be recorded. An unredacted excerpt is source, never a resolved secret from .env.

Redaction is **best effort**. Review even redacted reports before sharing externally. Use non-sensitive filenames and identifiers. The display normally preserves variable names, safe references, hosts, images, addresses, mounts and ordinary settings. It masks likely credentials by key and value, including credential defaults, embedded URL credentials, token patterns and private keys. Comments, scripts, multiline bodies and unparseable input receive conservative treatment. Unusual names or encodings can evade detection. A replacement can hide the entire value. No raw parser exception is printed.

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
| 0 | Completed successfully, including ordinary warnings | Use counts to distinguish clean from warnings. |

A shell can capture both the status and the complete document. Use a caller-owned private directory outside the project for redirected reports.

```sh
rc=0
./bin/docker-kit lint --source --strict --json ./compose.yaml > "$scratch/lint.json" || rc=$?
jq -e --argjson rc "$rc" '.schema == "docker-kit.lint/1" and .exitCode == $rc' "$scratch/lint.json" || exit 2
exit "$rc"
```

Valid invocations emit one UTF-8 report on stdout, including failed input reads. Usage errors, launch failures and unexpected fatal errors may have only a short stderr diagnostic. Treat missing, partial or unrecognized output as a failed inspection.

### JSON contract

- `schema` is docker-kit.lint/1. `standard` identifies the workshop baseline and `ruleset` the selected subset, source-2. `scope` records template stage, logical input basename, nullable expectedProject and declaredProject (literal name when known, withheld for unsafe identifiers). Top-level `strict` records exit policy. `redacted` records presentation. `coverage.source` is complete, partial, blocked by invalid input, or failed. Explicit source lint leaves native and runtime not_requested. Integrated reports add coverage, scope, prerequisites, readiness and available runtime facts. Host JSON uses docker-kit.host/1 with stack reports, unmanaged workload inventory and selection errors.
- `findings` follows source order, unlocated last, then domain, rule, subcheck and semantic target for ties. Each entry has a domain (source, inspection or standard), nullable rule, stable check, raw result, severity, evidence, target, location, optional related spans, message, observed, expected, why, action and snippet. An unavailable detail is null. Result deviation means warning, invalid or failed means error, unknown has null severity. Missing evidence limits only the affected check. A warning may have an ambiguous target.
- Stable identity within a caller-selected project combines domain, rule, check, evidence and target. Targets use service and property where relevant. Known items use a key or port tuple rather than a list index. Ambiguous targets are marked. Do not persist permissions based on ambiguous targets, line numbers or human wording.
- Positions use one-based Unicode code points and an exclusive end. Quotes count. Ignore an initial BOM. A CRLF pair counts as one line break. Related positions identify the original declaration, ordering reference, earlier separator boundary or first short port style. Only locations refer to source coordinates. Sanitized excerpts can differ in length.
- `summary` includes errors, warnings, unknown, info and waived, with zeroes. Waived is reserved. Informational findings are neutral. `exitCode` matches the process status. Source reports omit timestamps and absolute input paths. Host inventory includes the configured root. There is no waiver, metadata validation or setup implementation in this release.

### Scope and limits

See [source conventions](../standards/compose.md#7-compose-source-conventions) and the [59-ID coverage index](../standards/rules.json). Six families have partial source coverage. The inspection table separately defines mandatory phases. CORE-02 and FMT-03 are tested read-only invariants. Outside means no verdict. A complete inspection never claims passes for unimplemented rules.

- The parser keeps duplicate keys and original positions without constructing YAML objects. Explicit duplicates in the same mapping block ordinary checks. Includes, extends, merges and opaque aliases can leave evidence unknown. Lint does not expand a graph or guess inherited ordering. Unclassified service keys suspend spacing across them. Known properties still have relative order. Multidocument input is incomplete. Novel syntax may need a native check.
- Source order uses a longest already-ordered subsequence. A displaced property receives one move hint. Recheck gaps after moving it. Comments directly attached to the next key stay with it. Unclear boundaries and block scalar endings are skipped. Flow collections have no blank-line requirement inside them. Indentation checks exclude ambiguous continuations. Legal indentless lists get a house-style warning.
- `image: postgres:${VERSION}` declares a tag position. A whole `${IMAGE}` can leave tag evidence unknown. No variable is evaluated. Ordinary missing deployment inputs alone never cause exit 3 in source mode. Literal references and numeric port syntax are checked conservatively. Lint cannot certify Docker image grammar or intended network behavior.
- The source-2 catalog retains all IDs. FMT-01 adds anchor, alias and merge-key warnings. A merge absorbs its direct alias warning. FMT-05 adds leading-blank, header-gap, trailing-space, separator-space and property-gap. ID-02 adds name-style. CFG-01 adds label-mapping and label-quoted-value. NET-04 adds consistent-quoting, using the first recognized short form as a comparison point. The catalog supplies both ordering tables and the allowed standards subchecks.
- A variable registry leaves a literal final component inspectable. A variable host port does not hide a missing protocol on a literal target. A parameterized published field can prevent a stable item selector without changing the result. A whole variable short form can still be unknown. List-style environment earns one mapping warning. Labels with interpolated list keys are exempt.
- The input budget is 2 MiB, 100,000 parser events, 128 collection levels and 1,024 aliases. Each source inspection has a ten-second alarm. Host discovery accepts up to 4,096 root entries and 128 projects. Each Docker call allows 30 seconds and up to 8 MiB on stdout. Reserve one of 500 finding slots for a limit error. A conservative 1 MiB source diagnostic budget includes room for excerpts independent of disclosure. Limit failures return 2. A diagnostic prefix is never a completed report.
- For an external agent, share a reviewed redacted report and the matching standard. Request a small diff that preserves application behavior, comments, interpolation, paths and port bindings. Review and recheck with the same selection. No automatic upload or execution.

## Verification

Run `python3 -B tests/test_lint.py` from the checkout, or append `C1`, `C2`, `C3` or `C4` for an increment. The suite uses synthetic fixtures and local pseudo-terminals. The beacon fixture reflects a small shared bridge deployment. Gateway mixes proxy, loopback publication, database, configuration and healthcheck conventions. The seed fixture exercises one-shot dependencies, a shared image version, literal arguments and multiline content. [Gallery](../standards/examples/gallery/compose.yaml) and [relay](../standards/examples/relay/compose.yaml) are strict-clean examples. Compare [legacy relay](../tests/fixtures/lint/relay-legacy/compose.yaml), [proxy](../tests/fixtures/lint/proxy/compose.yaml) and [reuse](../tests/fixtures/lint/reuse/compose.yaml) for drift, synthetic sensitive values and inherited fields. All examples use synthetic data. Native validation and deployment review remain separate.

Run `python3 -B -m unittest discover -s tests` locally. Set KIT_NATIVE_TESTS=1 to include isolated Compose integration. Run tests/validate-vm.sh --disposable-vm only inside a disposable Debian guest.
