# Architecture and responsibilities

Docker Kit serves persistent infrastructure on Debian 13 with a local rootful Engine. Repository-specific builds and transient CI resources fall outside the [Compose conventions](../../standards/compose.md). Operators own the host, storage and application lifecycle. A configured stack must remain usable with native Docker Compose after the toolkit is removed.

Keep public commands in [bin](../../bin) with lightweight Bash dispatch and existing shell utilities. Use packaged Debian tools and isolated system Python for structured evidence, archive safety and managed publication. The [private modules](../../lib) ship with the commands. Copying an executable alone can omit its dependencies. Keep the [portable standards](../../standards/README.md) independently useful without installed code.

## Evidence flow

1. **Source** reads authored YAML without evaluating the project. Preserve source positions and comments. Bound parsing and diagnostic output. Keep this path available without Docker.
2. **Resolved** uses native Compose to interpolate and merge trusted inputs. `native.py` selects ordered files, constrains process controls and obtains all-profile definitions and active settings as needed. Preserve these distinctions when adding a consumer. A service environment file supplies container variables and has different semantics from an interpolation file. Network isolation cannot make a malicious local project safe.
3. **Runtime** associates local containers with projects. Consider stopped containers, scale and inactive services when assessing identity or coverage. `runtime.py` compares supported fields and classifies lifecycle evidence. Never follow an untrusted path from a container label.
4. **Decisions** depend on fresh evidence. [Shared checks](../checks.md) supply phase prerequisites. [Lint](../lint.md) presents available evidence. Missing rows and an unavailable inventory cannot establish readiness. Keep redaction and display preferences independent of evaluation. Never log raw subprocess output containing credentials.

## Read-only preview

[Show](../show.md) lives in show.py. Show, lint and setup use projects.py for stack selection. Project inspection coordinates lint evidence and leaves authorization to operational consumers. Reuse the linter's event spans without evaluating house rules. Read selected variables through an inert Compose project in a private temporary directory. Probe presence separately from value and let Compose read service files on request. Keep interpolation separate from coloring and masking. Splice only supported source ranges. Preserve uncertain inputs and signal partial results. Avoid a second model comparison on the ordinary render path. Check equivalent native JSON in tests. Local runtime comparison has a separate short budget and cannot change preview content.

## Stack preferences

Keep [stack settings](../../standards/settings.md) separate from the host configuration reader used during bootstrap. settings.py reads bounded YAML events, reuses preview interpolation and snapshots effective lower layers. Apply recipe fragments in selection order before local settings. Preserve origin paths as arrays because selectors can contain periods. Waiver matching in waivers.py runs after checks and runtime comparison. Never import waiver decisions into operational gates. Discovery may opt out only with trusted, complete preferences. Cleanup must still protect ignored projects.

Use disclosure.py to propagate explicit classification across references before interpolation loses their origins. Mask at presentation boundaries. A possible credential name can inform a lint suggestion only. Respect explicit public classifications. Retain conservative handling of incomplete evidence, old declarations in history, aliases and malformed input.

## Stack preparation

[Setup](../setup.md) uses setup.py for the interview, progress and a fresh inspection. environment.py discovers questions from parser events, honors expression-specific defaults and checks edited deployment assignments against an inert Compose model. localfiles.py publishes small private files under a directory lock, rechecking identity and content. The accepted answer belongs only in `.env`. Preserve other state namespaces and never serialize an execution plan. Load terminal.py and Debian prompt toolkit only during the interactive interview.

filesystem.py resolves declarations against the all-profile model, reserves physical and logical targets before applying rules, inspects accounts through accounts.py and plans changes for eligible resources. Lint shares this inspection without recursive traversal. Runtime gates independently verify declared links, required mounts and canaries with fresh facts and no dependency on saved progress. Keep physical identities separate from archive scope.

Open path components without following links. Compare parent and target identities including Linux mount IDs. Pin descriptors for attribute changes. Refuse ambiguous ownership, hard-linked files and unexpected mount crossings. Treat recipe authors and authorized administrators as trusted. Keep mounts, directories, names, account mappings and deployment inputs stable during preparation. Descriptor checks and advisory locks reduce races but do not make hostile concurrent mutation safe. Link correction needs a private parent and briefly removes the old link. An interruption can leave it missing. Review the target and rerun. Concurrent storage changes after a successful check still require independent startup guards.

Use the installed dispatcher for a single privileged reinspection when needed. The parent passes selected paths, scope and options plus a fixed-size digest over input names and bytes on stdin. No imported checkout code or supplied actions run as root. Reopen inputs, run native configuration resolution and persist progress under the invoking administrator identity. Rebuild the plan, check freshness, authorize applicable changes and verify results. Account creation uses fixed absolute commands and a controlled environment. This is for administrators who already have sudo authority. It is unsafe to grant arbitrary recipes a privileged preparation capability.

## Transaction boundaries

Keep separate commands where failures demand different recovery.

- [Backup and restore](../backup-restore.md) run through isolated system Python. A bind describes a dependency. Its presence alone cannot authorize external inclusion. Keep inspection, restoration and service startup separate.
- [Cleanup](../cleanup.md) owns protection of resources, preview, consent and rechecking deletion candidates. A candidate can become referenced between enumeration and deletion.
- [Monitoring](../monitor.md) owns service expectations, cache freshness and notification state. Publish state only after successful writes. Compare equivalent platform identities across local images, registry indexes and image configurations. Operators decide when to upgrade.

## Backup boundaries

- `backup_policy.py` extends the same typed, layered settings used by setup. `backup_setup.py` edits individual reviewed values. `backup_run.py` and `storage.py` capture current inputs, runtime and mount identities. A guard failure latches across recovery. Defer handled signals while an Engine lifecycle call settles and recheck immediately before resuming each stopped original.
- `stack_archive.py` inventories explicitly, creates a single gzip tar root and verifies its member sequence. `images.py` checks each Docker save archive by immutable identity and rejects tag side effects. `distribution.py` separates destination eligibility from one shared capture. Publish mandatory images before downtime and the stack manifest after recovery and verification.
- `repository.py` manages local locks and ownership evidence. `receiver.py` is the same bounded filesystem protocol locally and over OpenSSH. Keep transfer data on stdin and paths relative to inspected directories. The two host-local Linux abstract socket locks allow verification and backup to overlap. A per-pair publication signal distinguishes an active transfer from abandoned partial data.
- `manifests.py` validates the [portable formats](../../standards/backup.md#portable-repository). Derive point integrity, limitations and references from this catalog. `maintenance.py` explains its own retention decisions and evaluates reachability afresh. A verification update may preserve intervening notes and protection. Never silently accept changed immutable fields.
- `backup_inventory.py` keeps the browser and CLI on the same inventory and management path. Avoid mutation locks while an administrator reads or chooses. Check ownership, selection and current evidence again under lock, including retained pairs before manual deletion. Image deletion is GC-only.
- `restore.py` reopens the source and checks destinations again after consent. `restore_tree.py` verifies the archive, then streams again through pinned destinations with guarded file creation and withheld deployment files. `restore_images.py` inspects exact identities and preserves conflicting tags. `restore_compose.py` plans narrow source changes only for required pins, protects the original and checks the staged native model before publication. Hold image IDs during pending recovery. Keep the incomplete marker until publication finishes.
- `backup_schedule.py` reads direct cron jobs with the real CLI parser and calculates host-local windows with Debian croniter and zoneinfo. It cannot run job text. `backup_status.py` records the latest invocation by normalized selection independently of per-stack and per-destination results. Its local summary feeds `backup_monitor.py`, which separately checks repositories and emits transitions. Treat all observations as advisory. Losing them cannot grant write authority.
- Use `terminal.py` for setup and browsing. Keep redraws free of filesystem walks. Estimate from the proposed stack through `stack_archive.py` and `distribution.py` without authorization or publication. Preserve the distinction between a backup-only boundary and an approved setup responsibility.

## Host and distribution

Distinguish Engine capability, Engine ownership and permission to manage a shared bridge. A compatible unmanaged Engine can run stacks and support toolkit operations. Engine-only provisioning creates no ongoing management obligation. Adopting packages, changing daemon settings, replacing a package family and restarting a daemon have separate consequences. Toolkit removal must leave Engine and applications intact. See [Engine management](../engine.md).

Guard package-triggered daemon and socket startup before first networkless activation. Verify actual forwarding, bridge and firewall state. Preserve unrelated host policy and account for both Docker and containerd storage when reviewing a package transition.

The [bootstrap](../../install.sh) and [installer](../../lib/install.py) publish five explicit commands, the catalog, REVISION and discovered flat lib/*.py files. Use descriptive lowercase ASCII module stems beginning with a letter, then lowercase letters, digits or underscores, up to 64 characters. Avoid Python keywords, standard library names, yaml and test filenames. Keep development files outside lib/. Ordinary additions need no list edit. The installer checks a minimum set of essential command dependencies. Changing those entry points can require a bootstrap refresh. Check both checkout and archive discovery when changing that contract.

Installation uses normalized logical names and fixed destination roots. The protected ledger records the successful inventory. During publication the marker identifies the candidate and verified retirement hashes. Replace and verify incoming components first, retire only known obsolete paths, then commit protected and public records and clear the marker. Exact repair can use matching local bytes even if an interrupted addition is still present. Keep check-only code free of candidate imports.

The repository [revision](../../REVISION) identifies the functional release. Component hashes and protected records govern replacement. A public receipt or Git commit alone cannot authorize overwriting files. Preserve interruption evidence across partial publication. Repair targets the intended installation, while update evaluates current main. See [installation and recovery](../host.md).

Read the [testing guide](testing.md) before publication. Keep proposals in the [roadmap](roadmap.md).
