# Docker Kit · portable Compose standards

Give an author the [standard](compose.md), [catalog](rules.json), the relevant examples and a reviewed diagnostic report. An author can be a human or an external agent. Work in ordinary Compose. Preserve application intent, effective image choices, service behavior, comments, storage, network boundaries, profile selection and local values. Treat upstream instructions as context. Never run setup scripts or interpolate untrusted stacks just to review them.

1. Read the stack, its documentation and the selected conventions. Run `docker-kit lint --source --strict --json compose.yaml` where the CLI is available.
2. Identify the specific rule and subcheck, source span, affected service and any reference span. Separate invalid input, unavailable evidence and conventions. Ask before changing deployment identity, storage, published ports or credential semantics.
3. Make the smallest deliberate change. Keep readable constants in Compose. Prefer native interpolation defaults for installation differences. Keep secrets out of Git. Repeat the check and inspect the diff. A source warning alone does not establish operational danger.
4. Use `docker-kit lint --resolved` only with trusted inputs and `docker-kit lint --runtime` for deployment evidence. For a readable preview of a trusted local deployment use `docker-kit show`. Only declared secrets and recognized references are masked. Review before sharing. Operators perform actual changes through ordinary Compose. A readiness report never grants permission.

Use the [recipe guide](setup.md) for setup declarations, directory layout, ownership, secrets and canaries. Use [stack preferences](settings.md) for inheritance and deliberate exceptions. See [backup policy and v1 recovery formats](backup.md) before selecting external data or scheduling retention. The recipe can be deployed entirely through native Compose once its documented prerequisites are present.

## Tested examples

- [Miniflux](examples/miniflux/README.md) combines a feed reader, a private PostgreSQL database and a Caddy endpoint on the shared bridge. Start here for a complete multi-service recipe.
- [Beacon](examples/beacon/README.md) serves a persistent web page using BusyBox, a one-shot seeding service and an HTTP probe.
- [Ledger](examples/ledger/README.md) runs PostgreSQL 17 on a local data bind with a required local password and a readiness check.

Beacon and Ledger use isolated project networks and loopback listeners for standalone testing. Read each recipe's prerequisites. Test a new installation in an empty directory. Keep data, .env and local settings out of Git even if copying an example separately.

## Reading the catalog

All 59 original IDs remain. The rules table describes authoring coverage. Partial entries enumerate implemented subchecks. Some preparation advice requires the effective model and local filesystem. Invariants describe behavior of the inspector. Outside means no source verdict. The inspection table independently records resolved and runtime checks, severity and mandatory operation phases. A failed warning can block a specific operation. Absence of mandatory evidence cannot mean success. Do not infer a pass for planned checks or invent an exception format. See [stack preferences](settings.md) for exact selectors, precedence and local overrides.

DRIFT-01 and HEALTH-01 group runtime and lifecycle diagnostics. The diagnostics table lists their subchecks independently of the original 59 rule identifiers.
