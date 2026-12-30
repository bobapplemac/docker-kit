# docker-kit show

Read a trusted Compose recipe with its deployment values in place. From a stack directory, run `docker-kit show`. The preview preserves comments, ordering, paths, short syntax and inactive profiles. It never starts services or writes to the stack. Use [lint](lint.md) for diagnostics and `docker compose config` for Docker's normalized model. Always deploy from the original files.

**Only declared secrets and recognized references are masked.** A reference can conceal an entire scalar, including a connection string. Mark deployment variables in [environment metadata](../standards/setup.md#disclosure). A password-like name alone provides no protection. Unclassified literals, comments, commands and unrelated copies can be visible in full. Review the result before sharing. Use `--show-secrets` only in a private session. Pipes and files follow the same policy. The notice goes to stderr.

```bash
cd /opt/nextcloud
docker-kit show
docker-kit show nextcloud --verbose
docker-kit show --config -v
docker-kit show ./compose.yaml --override compose.test.yaml --env-file .env.test
docker-kit show --expand --no-runtime
docker-kit show --color=always | less -R
```

## Inspect Docker Kit settings

Run `docker-kit show --config` to see authored effective [stack preferences](../standards/settings.md) in YAML. Origin comments identify the winning source. Withdrawn selectors can appear as comments alone. With no preferences the result is `{}`. Add `-v` for built-ins on stdout and the declaration history on stderr. Use `--plain` for undecorated YAML or `docker-kit lint --json` for a structured assessment. No Engine comparison runs in this view. `--expand` belongs only to Compose preview.

Use the same file selection and deployment environment as preview. An invalid setting returns 1, an inspection failure 2 and incomplete inputs 3. Correct bad selectors reported alongside partial output. A missing value cannot be replaced by a guessed waiver. The ordinary preview consults preferences for disclosure. When it cannot trust the classification, it can withhold the preview. Setup declarations in the configuration view describe policy. Use `docker-kit setup --check` to see actual requirements and resolved targets.

## Selection and inputs

No selection or `.` means this directory only. A bare name uses [stack_root](host.md). Use `./nextcloud` for a local directory, an absolute path for another directory or a YAML filename for a file. Choose among ambiguous conventional definitions interactively or pass an explicit filename. There is no host fallback.

A conventional base also selects one conventional local override. Repeated `--override FILE` options replace automatic selection in the given order. CLI file paths are relative to the calling directory. Relative binds, builds and service files remain relative to the primary project directory. Changing directories can change what a relative path means.

The interpolation file defaults to `.env` beside the primary file. `--env-file FILE` replaces it. An absent optional service file contributes no values and can be omitted during expansion without invoking Compose. The selected deployment inputs win over the caller's shell. A warning names differing referenced shell variables without printing their values. Empty differs from missing. Both `$NAME` and `${NAME}` work in values, including single-quoted strings. Defaults, alternatives and required forms can nest. Comments and mapping keys are left alone. Literal dollars remain escaped as `$$` where Compose needs that spelling. Quoting may change to keep values like `00123` strings.

Static recipes and ordinary defaults without an environment file work with just the toolkit. Reading deployment values uses the local Docker CLI, Compose plugin and isolated network namespace, without Engine access. Follow the [resolved inspection trust rules](lint.md). Use regular files and a real project directory owned by the invoking account without group or other write access. Review the project before reading local inputs. Never run as root just to preview a stranger's recipe. Docker Kit declines unsafe control variables and ambiguous paths. It never sources shell code.

Service `env_file` entries normally remain visible. `--expand` asks Compose to combine reviewed local files in order. Later files win and explicit service environment entries take precedence. Source comments identify additions. A missing optional file contributes nothing. A missing required file leaves the references in place. Use ordinary single-line assignments and block environment mappings. Aliases, complex formats, comments on removed declarations and dynamic or external paths can prevent expansion. Mounted application files and secret contents are never inserted.

## Reading the result

Stdout contains the preview alone. `-v` or `--verbose` sends inputs, variable use sites and available assignment lines to stderr. A repeated scalar override names its final source once. Verbose output lists superseded interpolation uses separately when consolidation succeeds. Compose still needs required inputs even for replaced values. Use `--plain` for undecorated YAML. Terminals highlight keys in cyan, supplied values in green, defaults in yellow, unresolved expressions in bold red and provenance and masking in magenta. Pipes, files, dumb terminals and `NO_COLOR` disable automatic highlighting. `--color=always` forces it. Neither color nor verbosity changes disclosure.

For a running conventional stack directly under the configured root, a brief local check can warn about confirmed drift. It uses matching project labels, active services and the shared runtime comparisons. It skips alternate inputs, inaccessible Engines, slow checks and incomplete previews. Silence proves nothing about deployment state. Drift never changes the YAML or exit status. Use `--no-runtime` to skip Engine access and `docker-kit lint --runtime` for a full assessment. Only confirmed differences on ordinary running members qualify. Slow or sensitive image lookups can be omitted within the shared time budget. No deployed value enters the preview.

## Limits and exits

| Exit | Meaning |
|---|---|
| 0 | Preview complete within the supported scope. This does not validate Docker's schema or operational readiness. |
| 1 | Invalid source such as malformed YAML or duplicate keys. No preview. |
| 2 | Invocation, selection, dependency or inspection failure, including resource limits. No preview. |
| 3 | Incomplete synthesis. Read stderr before interpreting the output. |

Missing expressions stay visible while independent substitutions proceed. If the selected environment cannot be read reliably, its expressions remain unresolved. Block scalars, tagged or anchored values and external composition can require manual review. The preview does not follow includes or extends. For overrides, ordinary block service scalars, environment and label mappings and distinct literal short port additions are supported. Complex composition, new services or uncertain attribution can produce separate labeled YAML documents. Review each source and use native Compose for the effective merge.

The command prepares output in memory before writing. Limits include 2 MiB per source, 4 MiB combined, eight override layers and 12 seconds for synthesis. Terminal controls may be escaped. The preview is for reading. It is neither an installation input nor a substitute for backups.
