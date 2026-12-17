# Compose source lint

Run `bin/docker-kit lint` from a trusted checkout on Debian 13 with `python3` and `python3-yaml`. There is no installation step for the checkout command. The installed toolkit does not yet include the Python helper. No sudo, Docker, daemon, Compose plugin or local credentials are needed.

```text
docker-kit lint [--project NAME] [-v] [-s] [--plain] [--format text|json | -j]
                [--redact | --unredacted] [--] [FILE]
```

```sh
./bin/docker-kit lint
./bin/docker-kit lint --project beacon ./recipes/web/compose.yaml
./bin/docker-kit lint --verbose --redact tests/fixtures/lint/gateway/compose.yaml
./bin/docker-kit lint tests/fixtures/lint/partial/compose.yaml --json
./bin/docker-kit lint -sj tests/fixtures/lint/gateway/compose.yaml
```

With no FILE, the sole input is compose.yaml in the current directory. Select a regular UTF-8 file, never a FIFO, URL, stdin or final symlink. You control parent directory selection. No parent search, directory discovery, .env, host environment substitution, file includes, Docker, network or Git access. `--project` supplies the intended explicit name for comparison (up to 128 lowercase letters, digits, hyphens or underscores, starting with a letter or digit). No inferred checkout name or project override.

Use compact output to find the first issue and `--verbose` to understand it. The rule ID, line and column refer to the authored file. A clean result means the selected **source** checks completed with no findings. An absent environment, bind source or Docker image is outside that scope. Review changes, rerun lint and use native Compose with trusted inputs before deployment. Lint never rewrites a file. A lint report, success code or future waiver cannot authorize backup, restoration, setup, cleanup, monitoring or repair.

[Clean output](../tests/fixtures/lint/beacon/compact.txt) · [Multi-service input](../tests/fixtures/lint/gateway/compose.yaml) · [Compact](../tests/fixtures/lint/gateway/compact.txt) · [Verbose](../tests/fixtures/lint/gateway/verbose.txt) · [JSON](../tests/fixtures/lint/gateway/report.json)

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
| 4 | Strict mode with active warnings after complete inspection | Review the warnings. |
| 0 | Completed successfully, including ordinary warnings | Use counts to distinguish clean from warnings. |

A shell can capture both the status and the complete document. Use a caller-owned private directory outside the project for redirected reports.

```sh
rc=0
./bin/docker-kit lint --strict --json ./compose.yaml > "$scratch/lint.json" || rc=$?
jq -e --argjson rc "$rc" '.schema == "docker-kit.lint/1" and .exitCode == $rc' "$scratch/lint.json" || exit 2
exit "$rc"
```

Valid invocations emit one UTF-8 report on stdout, including failed input reads. Usage errors, launch failures and unexpected fatal errors may have only a short stderr diagnostic. Treat missing, partial or unrecognized output as a failed inspection.

### JSON contract

- `schema` is docker-kit.lint/1. `standard` identifies the workshop baseline and `ruleset` the selected subset, source-2. `scope` records template stage, logical input basename, nullable expectedProject and declaredProject (literal name when known, withheld for unsafe identifiers). Top-level `strict` records exit policy. `redacted` records presentation. `coverage.source` is complete, partial, blocked by invalid input, or failed. Native and runtime are always not_requested here.
- `findings` follows source order, unlocated last, then domain, rule, subcheck and semantic target for ties. Each entry has a domain (source, inspection or standard), nullable rule, stable check, raw result, severity, evidence, target, location, optional related spans, message, observed, expected, why, action and snippet. An unavailable detail is null. Result deviation means warning, invalid or failed means error, unknown has null severity. Missing evidence limits only the affected check. A warning may have an ambiguous target.
- Stable identity within a caller-selected project combines domain, rule, check, evidence and target. Targets use service and property where relevant. Known items use a key or port tuple rather than a list index. Ambiguous targets are marked. Do not persist permissions based on ambiguous targets, line numbers or human wording.
- Positions use one-based Unicode code points and an exclusive end. Quotes count. Ignore an initial BOM. A CRLF pair counts as one line break. Related positions identify the original declaration, ordering reference, earlier separator boundary or first short port style. Only locations refer to source coordinates. Sanitized excerpts can differ in length.
- `summary` includes errors, warnings, unknown, info and waived, with zeroes. Info and waived are reserved. `exitCode` matches the process status. No timestamps or host-specific absolute paths. There is no waiver, metadata validation or setup implementation in this release.

### Scope and limits

See [source conventions](specification.md#7-compose-source-conventions) and the [59-ID coverage index](rules.json). Six families have partial source coverage. CORE-02 and FMT-03 are tested read-only invariants. Outside means no verdict. A complete inspection never claims passes for unimplemented rules.

- The parser keeps duplicate keys and original positions without constructing YAML objects. Explicit duplicates in the same mapping block ordinary checks. Includes, extends, merges and opaque aliases can leave evidence unknown. Lint does not expand a graph or guess inherited ordering. Unclassified service keys suspend spacing across them. Known properties still have relative order. Multidocument input is incomplete. Novel syntax may need a native check.
- Source order uses a longest already-ordered subsequence. A displaced property receives one move hint. Recheck gaps after moving it. Comments directly attached to the next key stay with it. Unclear boundaries and block scalar endings are skipped. Flow collections have no blank-line requirement inside them. Indentation checks exclude ambiguous continuations. Legal indentless lists get a house-style warning.
- `image: postgres:${VERSION}` declares a tag position. A whole `${IMAGE}` can leave tag evidence unknown. No variable is evaluated. Ordinary missing deployment inputs alone never cause exit 3. Literal references and numeric port syntax are checked conservatively. Lint cannot certify Docker image grammar or intended network behavior.
- The source-2 catalog retains all IDs. FMT-01 adds anchor, alias and merge-key warnings. A merge absorbs its direct alias warning. FMT-05 adds leading-blank, header-gap, trailing-space, separator-space and property-gap. ID-02 adds name-style. CFG-01 adds label-mapping and label-quoted-value. NET-04 adds consistent-quoting, using the first recognized short form as a comparison point. The catalog supplies both ordering tables and the allowed standards subchecks.
- A variable registry leaves a literal final component inspectable. A variable host port does not hide a missing protocol on a literal target. A parameterized published field can prevent a stable item selector without changing the result. A whole variable short form can still be unknown. List-style environment earns one mapping warning. Labels with interpolated list keys are exempt.
- The input budget is 2 MiB, 100,000 parser events, 128 collection levels and 1,024 aliases. Inspection has a ten-second alarm. Reserve one of 500 finding slots for a limit error. A conservative 1 MiB report budget includes room for excerpts independent of disclosure. Limit failures return 2. A diagnostic prefix is never a completed report.
- For an external agent, share a reviewed redacted report and the matching standard. Request a small diff that preserves application behavior, comments, interpolation, paths and port bindings. Review and recheck with the same selection. No automatic upload or execution.

## Verification

Run `python3 -B tests/test_lint.py` from the checkout, or append `C1`, `C2`, `C3` or `C4` for an increment. The suite uses synthetic fixtures and local pseudo-terminals. The beacon fixture reflects a small shared bridge deployment. Gateway mixes proxy, loopback publication, database, configuration and healthcheck conventions. The seed fixture exercises one-shot dependencies, a shared image version, literal arguments and multiline content. [Gallery](../tests/fixtures/lint/gallery/compose.yaml) and [relay](../tests/fixtures/lint/relay/compose.yaml) are strict-clean examples. Compare [legacy relay](../tests/fixtures/lint/relay-legacy/compose.yaml), [proxy](../tests/fixtures/lint/proxy/compose.yaml) and [reuse](../tests/fixtures/lint/reuse/compose.yaml) for drift, synthetic sensitive values and inherited fields. All examples use synthetic data. Native validation and deployment review remain separate.

The checkout lint tests run independently of native validation. Retain [validation](host.md#validate-compose-stacks) for installed and resolved checks pending the separate native integration milestone.
