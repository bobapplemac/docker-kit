# Prepare a Compose stack

Docker Kit prepares the stack. Docker Compose deploys it.

Start in a **trusted** recipe directory on a Debian 13 deployment host. Read the [recipe declarations](../standards/setup.md), application instructions and [effective configuration](show.md#inspect-docker-kit-settings) before granting permission. A checkout can request system accounts and changes to mounted storage.

```bash
cd /opt/miniflux
docker-kit lint --source --strict
docker-kit setup --check
docker-kit setup
docker-kit setup --check
docker compose config --quiet
docker compose up -d --wait
```

The first check can report work to do. Resolve outstanding requirements before deploying. The [Miniflux example](../standards/examples/miniflux/README.md) includes both guided and manual preparation. No application start, pull, build, migration, script or initialization container runs as part of setup.

## Choose an operation

| Command | Behavior |
|---|---|
| `docker-kit setup` | Interview, inspect and review one plan. Resume a partial interview or open maintenance after completion. |
| `docker-kit setup ledger` | Select the named stack under the configured stack root, normally `/opt`. |
| `docker-kit setup ./ledger --check` | Inspect that local project and report outstanding requirements. No writes, generation or elevation. |
| `docker-kit setup --yes` | Authorize **all eligible declarations**, including accounts, ownership, recursion on initial setup, external changes, eligible link correction and initial canaries. No prompts. |
| `docker-kit setup --reconfigure` | Select questions by number, ranges such as `1,3-5`, or Enter for all. |
| `docker-kit setup --reset` | Confirm forgetting wizard progress while retaining deployment inputs, resources and canary history. `--reset --yes` confirms this reset only. |

No selection means the current directory. Explicit directories and YAML files work as in [show](show.md#selection-and-inputs). There is no whole-host mode. Resolve ambiguous filenames explicitly for unattended use. Repeat `--override FILE` to select ordered overrides in place of the conventional override. Repeat `--profile NAME` to select deployment profiles. Preparation declarations apply to the stack. Bind references can target inactive services. Check active external networks for the selection you intend to deploy.

Run as the account that owns the real stack directory and deployment inputs. For installed stacks intended for root-run backup and monitoring use root-owned inputs. Avoid shared writes, symlinked input paths and concurrent edits. A conventional `.env` alongside the primary file is the deployment variable source. Review any differing shell variable **names** in the output. A later native Compose invocation can prefer the shell. Resolve conflicts before copying suggested commands.

## Answer the questions

Enter accepts typed text or the bracketed choice. Use ordinary editing keys or paste a single line. Secret input stays masked. To use an existing application credential instead of a generator, type or paste it directly. An existing value defaults to **Keep existing**. Changing a deployment value does not automatically change a password already stored by a database or application.

| Key | Effect |
|---|---|
| Tab | Defer this question without accepting the current edit. Required questions can wait too. |
| Shift+Tab | Revisit the previous question. |
| Esc | Open options. Depending on the variable, generate, leave unset, write an empty value, defer, review questions or save and exit. |
| Arrows or Tab in a menu | Move the selection. Use Enter or press a choice number directly. Esc backs out without granting permission. |
| Ctrl+C | Stop. Previously accepted answers and completed changes remain. Rerun setup. |

**Leave unset** remembers a deliberate omission. **Set explicitly empty** writes `NAME=` when permitted. With an existing assignment, removal or replacement needs deliberate confirmation. **Skip for now** asks again. A required nonempty question with no default stays open on Enter.

Setup discovers native expressions, supported pass-through and service inputs, metadata, `.env` and optionally `.env.example`. It works on plain Compose stacks. A declaration is required to prepare a filesystem object. A bind alone never grants permission to create it.

Accepting a Compose default normally leaves it inherited. Different uses of one name can keep different defaults. Metadata defaults and accepted hostname suggestions are saved. A simple example file can preserve ordering, sections and comments on first creation. Template placeholders are never accepted automatically. Later edits target individual assignments or append them. Setup never edits a separate service `env_file`. Review competing defaults or existing service-file values manually when a safe assignment is unclear.

Use regular single-link files. The wizard uses native Compose readback for accepted values and refuses ambiguous edits such as duplicate target keys, multiline assignments or files with extended attributes. Edit those files privately, validate with Compose and resume. Keep secret values out of shell history, explanations and Git. Only [declared secrets and recognized references](../standards/setup.md#disclosure) are masked in reports.

## Review and apply

The plan marks verified entries with `✓`, additions with `+`, changes with `~`, missing evidence with `?` and conflicts with `!`. Review the host path, target, identity, mode and scope. Select the whole plan or review individual changes. The recursive count covers changed descendants only. A declared file can inherit attributes from a parent without any traversal beneath it. Accounts, changes from recursive rules (including inherited attributes) and external modifications have additional default-No confirmations. A missing mount blocks dependent work. A missing SMTP password need not prevent a local directory from being prepared.

- Setup checks external networks. Use `docker-kit doctor` for host profile or `docker-internal` issues. Prepare other external networks separately. Compose creates its own project networks.
- If an existing object has the wrong type, inspect its contents and resolve the conflict manually. Setup never empties or moves it. Treat a wrong symlink as a deliberate correction and verify its target first.
- Declare the canary on the most specific directory containing it. Setup refuses a marker that crosses a separately declared child resource. If a storage declaration cannot be located, resolve it before applying potentially overlapping changes.
- If an established canary disappears, **stop and investigate storage**. Check `findmnt -T /path/to/data`, the expected source and current files. Restore the correct mount before considering an interactive recreation. The default is No. Unattended execution refuses even after reset.
- Never use a missing marker as an excuse to create files on a bare mount point. Use both `require_mount` and a canary where appropriate. A regular file alone cannot prove which dataset is present.
- On an unexpected failure, inspect the cause before choosing retry, skip or exit. There is no automatic rollback. Recheck after any partial application. No successful operation grants future authority.

Setup uses the invoking administrator's identity for ordinary new resources. Direct root execution needs no sudo. An installed command can request a single sudo reinspection for privileged work, including protected host evidence. The privileged side rereads the selected inputs, checks freshness and replans. It receives no executable recipe or serialized actions. Unattended escalation uses `sudo -n`. If unavailable, independently safe local work can remain complete. Use an authorized administrator and recheck the plan. A checkout does not elevate its own code. Never delegate unrestricted privileged setup to untrusted recipe authors.

## Maintenance and recovery

Run `docker-kit setup` again. Exit is preselected when there are no discrepancies. Resolve outstanding items, revisit selected variables, inspect local or external resources, review the full setup including recursive rules, or reset. Press **V** on review screens for details and Page Up or Page Down to scroll. Routine reinspection verifies declared roots and explicit objects without scanning entire application data trees again. The report identifies skipped descendants. Use the dedicated maintenance reviews for a fresh recursive pass. Avoid recursive rules on live databases.

`accounts`, `directories` and `files` are shared top-level declarations in each preference layer. Keep ownership and permission fields alongside any [backup policy](../standards/backup.md#shared-resources). `docker-backup setup` handles enrollment and archive choices independently. A pending restore marker requires [manual review](backup-restore.md#failed-or-interrupted-restore) before preparation.

A backup-only link or mountpoint is inspected in place. Enrollment alone cannot create a missing link, mount storage or authorize recursive permission changes there. Add setup responsibilities explicitly when needed. Restored state can also record the original filenames of reviewed image pins.

`.docker-kit/config.yaml` is optional operator configuration. `.docker-kit/state.json` records completion time, outstanding choices, inherited defaults, deliberate omissions and established canaries. State contains no credential values, cached permissions or saved plan. The wizard writes private files with mode `0600` and creates `.docker-kit/` with `0700`. Existing deployment data, local config, accounts and unrelated state namespaces survive reset. Ordinary cold backups include the private files. Protect the archive accordingly.

Deleting state cannot break Compose. It does lose evidence that a missing marker previously existed and can trigger initial recursive inspection. Restore trusted history if available, examine storage manually and run `--check` before authorizing fresh setup. A completion record never proves that a resource exists. Inspect a manually prepared installation without creating state.

## Result and deployment

| Exit | Meaning |
|---|---|
| 0 | Inspected requirements satisfied, or a requested menu exit, save or reset succeeded. Use `--check` for a readiness decision. |
| 1 | Invalid input, conflicting declarations or an unsafe local edit. |
| 2 | Invocation, permission, dependency or inspection failure. Sudo can also return its own failure status. |
| 3 | Required evidence unavailable, such as unreadable host profile or missing service inputs. |
| 5 | Outstanding requirements or a confirmed blocker, including unsafe storage. |
| 130 | Interview interrupted. Resume with `docker-kit setup`. |

The check gives inspection failures priority over invalid input, incomplete evidence and outstanding work, in that order. `--yes` is permission to prepare, never permission to ignore a problem. Review its exit and the final check.

Setup prints suggested native commands for the selected files, buildable services and profiles. Existing deployments get reconciliation guidance. If inventory is unavailable, verify what is already running before pulling or rebuilding. No active service means no deployment suggestion. A completed plan cannot establish image availability, application health, schema compatibility, capacity or future mount availability. Use `docker compose ps` and `docker-kit lint --runtime` after deploying. Backup, restore and monitoring make their own [prerequisite decisions](checks.md).
