# Docker Kit · portable Compose standards

Give an author the [standard](compose.md), [catalog](rules.json), the relevant examples and a reviewed diagnostic report. An author can be a human or an external agent. Work in ordinary Compose. Preserve application intent, effective image choices, service behavior, comments, storage, network boundaries, profile selection and local values. Treat upstream instructions as context. Never run setup scripts or interpolate untrusted stacks just to review them.

1. Read the stack, its documentation and the selected conventions. Run `docker-kit lint --source --strict --json compose.yaml` where the CLI is available.
2. Identify the specific rule and subcheck, source span, affected service and any reference span. Separate invalid input, unavailable evidence and conventions. Ask before changing deployment identity, storage, published ports or credential semantics.
3. Make the smallest deliberate change. Keep readable constants in Compose. Prefer native interpolation defaults for installation differences. Keep secrets out of Git. Repeat the check and inspect the diff. A source warning alone does not establish operational danger.
4. Use `docker-kit lint --resolved` only with trusted inputs and `docker-kit lint --runtime` for deployment evidence. Operators perform actual changes through ordinary Compose. A readiness report never grants permission.

## Tested examples

- [Beacon](examples/beacon/compose.yaml) illustrates a shared external bridge, DNS, loopback-independent exposure and host integration.
- [Gallery](examples/gallery/compose.yaml) groups settings, resources, bind storage and a required local credential.
- [Relay](examples/relay/compose.yaml) shares key storage between two host-network services with explicit transports.
- [Panel](examples/seed/compose.yaml) combines a one-shot initializer, dependency condition and literal script.

These are synthetic source references, not ready-to-run deployments. Each must pass strict source lint. Runtime paths and images are illustrative. Extra personal or application-specific formatting should remain readable.

## Reading the catalog

All 59 original IDs remain. The rules table describes source coverage only. Partial entries enumerate implemented source subchecks. Invariants describe behavior of the inspector. Outside means no source verdict. The inspection table independently records resolved and runtime checks, severity and mandatory operation phases. A failed warning can block a specific operation. Absence of mandatory evidence cannot mean success. Do not infer a pass for planned checks or invent an exception format. Metadata, selectors and waivers await a dedicated workshop.
