# docker-kit show · approved direction after D

Design only. Authorize separately after native project selection. The default read-only preview interpolates the authored recipe. Preserve headers, comments, order, whitespace, relative paths, quote style and compact YAML wherever practical. Deployment continues directly from Compose. Use native `docker compose config` for the resolved model. Do not add a model switch.

```text
docker-kit show [--plain] [--redact | --unredacted]
docker-kit show --settings [--verbose]
```

Send only YAML to stdout, without a heading or footer. On interactive terminals use restrained YAML highlighting with distinct substituted and unresolved values. Disable automatic color for pipes, files and `--plain`. Default to unredacted in all destinations. Before unredacted output emit on stderr

```text
docker-kit: Unredacted output may contain credentials.
Use --redact to conceal them.
```

Reuse [lint's best-effort credential policy](lint.md#presentation-and-disclosure). Review before sharing. Keep control sanitization independent. Never forward arbitrary parser or subprocess messages. If a substitution lacks trustworthy evidence, keep the expression, distinguish it visually where possible, explain it briefly on stderr and return 3. In redacted mode conceal sensitive defaults even in unresolved expressions. Preserve independently proven portions. Avoid displaying a misleading preview if structural composition defeats reliable source mapping. Distinguish invalid source (1), invocation or inspection failure (2) and incomplete evidence (3).

After metadata implementation, `--settings` should annotate effective YAML with the winning source beside each setting. Verbose adds inheritance history, resets and withdrawals. Carry provenance through evaluation. Account for profiles in both views.

### Example · one trusted source

The recipe and local environment contain only synthetic data. The short example omits application hardening for clarity.

```yaml
name: pantry
services:
  pantry:
    image: nginx:${TAG:-stable} # pin deliberately
    environment:
      TZ: "${ZONE:-${FALLBACK:-UTC}}"
      SITE: "${SITE}"
      TOKEN: "${TOKEN:?supply locally}"
    volumes: ["./site:/usr/share/nginx/html:ro"]
```

```dotenv
TAG=1.28-alpine
FALLBACK=Europe/Paris
SITE=first
TOKEN=synthetic-token
```

Illustrative stdout with synthetic inputs

```yaml
name: pantry
services:
  pantry:
    image: nginx:1.28-alpine # pin deliberately
    environment:
      TZ: "Europe/Paris"
      SITE: "first"
      TOKEN: "synthetic-token"
    volumes: ["./site:/usr/share/nginx/html:ro"]
```

With unknown SITE, preserve `SITE: "${SITE}"` if the other values remain provable. Report the unresolved location on stderr and exit 3. With redaction, replace the literal token with a concealed value.

## Alternatives and smallest useful experiment

| Approach | Retained properties | Risk and decision |
|---|---|---|
| Native config only | Effective merged structure under the chosen native inputs | Lowest cost and the right baseline. Loses source layout. Worth using today. |
| Shell substitution, dotenv library, regex replacements | Simple text can look close | Reject. Empty vs unset, dollars, quoting, per-file scope and nested expressions are too easy to get wrong. Never source a project file or execute substitutions. |
| Map native results to authored scalar spans | Preserves unchanged text, grouping, spacing and comments. Straightforward for direct image and ordinary mapping values. | **Recommended first slice.** Match an explicit scalar at a unique unchanged semantic path, with no alias, type conversion, merge or normalization ambiguity. Decline complex fields until verified. |
| Native interpolation through a throwaway x-* extension | Can recover interpolation before short syntax becomes a normalized structure. | Promising experiment for ports and binds. It adds another native selection, introduces a synthetic file and can change semantics. Require equivalence evidence and a strict capability gate. |
| YAML round-trip loader or full rendering language | Can regenerate a plausible file | Reject. Costs a second representation, changes presentation and invites deployment from generated files. |

1. **Select and bound.** Characterize exactly which native inputs an ordinary invocation uses, including cwd, project directory, implicit and explicit files, permitted environment names, profiles and CLI version. Use the same inputs on every pass. Pin explicit paths and reject changing or unsupported sources. Require a trusted checkout before any native call. Detect unsupported external references from source first. A dummy socket alone cannot prevent arbitrary file reads or remote fetches. Restrict filesystem scope, network access, time and private buffers. Fail closed if isolation for the requested features is unavailable.
2. **Resolve privately.** Obtain the authoritative config in memory from the actual CLI. Never log raw stdout, stderr or environment. Separate service `env_file` values from interpolation inputs. For source preview, do not inline a referenced service env file as if it were authored in Compose. Preserve the reference, explain any exclusions, and leave the full model to native Compose.
3. **Associate spans.** Use original byte offsets and scalar style. Never scan comments for dollar signs. Ignore keys even if they contain dollars. Preserve unmodified source exactly. For a proven one-to-one value, try the original quote style first. If necessary use a double-quoted scalar with valid YAML escapes. Reject results that would change parsing, e.g. plain `a: b # note`, a newline, boolean or leading-zero string without suitable quoting. Avoid rewriting entire collections, anchors or multiline scripts. Do not treat a safely quoted YAML scalar as protection against Compose interpreting dollar signs again.
4. **Verify before display.** Compare typed scalar intent and native normalized JSON of the source and an in-memory candidate with identical project identity, input precedence and relative path base. If stdin changes the base, first verify an unchanged source control pass. Withhold affected substitutions on instability, missing inputs, unsupported tags or unexplained differences. Refuse the preview if the uncertainty cannot be localized. Equality alone cannot establish fidelity of comments, provenance, secret handling, actual container values or inactive branches. Check preserved ranges and ambiguous origins separately. Keep candidate bytes private and ephemeral. Apply redaction only after evidence and eligibility are determined.
5. **Expand cautiously.** For a reviewed short mapping, test a companion extension on stdin containing only uniquely numbered, safely quoted source scalar strings. Compare the unaugmented model with the augmented model minus that one unique extension. Reject collisions or changes. Exclude dollar-bearing outputs, anchors, additional profiles, merges, include, extends and multiple-file provenance at first. A second native call is justified only where a simple field mapping fails. Never run candidate configuration or require generated files.

## Evidence

Tested on this Debian workstation with Docker Compose v5.8.1, synthetic files, clean `env -i`, explicit paths, dummy Engine socket `unix:///dev/null` and config-only calls. No VM, deployment, production data or registry needed. These are version-specific observations. They do not establish compatibility with other plugins.

| Experiment | Actual observation and consequence |
|---|---|
| `config` and JSON | Comments and anchors disappeared. The original service key order changed, a default network appeared and a relative bind became absolute. Quoted 002 remained a string. Use resolved data for semantics. |
| Combined `--no-normalize --no-path-resolution --no-env-resolution` | Kept ./site and the env file reference. Still expanded short ports and binds, reordered properties and flattened aliases. Adding `--no-interpolate` retained expressions but did not restore authored layout. |
| Environment selection | A shell value beat a value in the second explicit env file. That file beat the first. An included module picked up its own .env tag v3. Service env_file supplied FROM_FILE to ordinary config and not to the no-env-resolution run. |
| Operators and quoting | Empty input yielded fallback with `:-` and empty with `-`. A nested default selected Europe/Paris. The `:?` expression failed when the required token was missing. Error output included the authored message. Single-quoted, double-quoted and plain **Compose YAML** values all resolved SITE to first on this plugin. Do not transfer dotenv single-quote rules to YAML source. |
| Dollars and values | `$$HOME` appeared doubled in config. A literal dotenv price of `$5` became `$$5` in both JSON and YAML. Do not blindly collapse double dollars. A value containing a colon and hash acquired quotes on output. Container process bytes were not tested. |
| Anchors and overrides | The merged TZ appeared under the service and its extension. A second file replaced DOUBLE with changed. There was no trustworthy unique source edit for all effective fields. |
| `config --environment` and `--variables` | Environment output included HOME and the synthetic token. Variables listed required status and nested defaults. Neither is a safe public report or a position map. |
| Additional static extension via `-f compose.yaml -f -` | Native JSON exposed the interpolated string 127.0.0.1:8080:80/tcp, preserved 002 and null as strings and expanded a multiline example. Both price and HOME still had doubled dollars. This was a manual compatibility probe, not an implementation. |
| Hand-authored preview comparison | The simple original and manually filled example above produced equal sorted native JSON with the same project selection. This proves feasibility for that example only. |

Docker documents [config options and canonical rendering](https://docs.docker.com/reference/cli/docker/compose/config/), [interpolation input precedence](https://docs.docker.com/compose/how-tos/environment-variables/variable-interpolation/) and [per-file interpolation, value-only substitution and dollar escaping](https://docs.docker.com/reference/compose-file/interpolation/). The distinction between [anchor expansion](https://docs.docker.com/reference/compose-file/fragments/), [includes](https://docs.docker.com/reference/compose-file/include/) and [Compose merging](https://docs.docker.com/reference/compose-file/merge/) argues against one global string replacement pass.
