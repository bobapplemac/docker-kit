# Shared Compose prerequisites

[Lint](lint.md) reports which prerequisites it could inspect. Each operation obtains fresh evidence before acting. A warning can block one phase and remain advisory in another. Never use a saved lint report, display filter, waiver or cache to authorize work.

## What each phase requires

The [catalog](../standards/rules.json) records mandatory phases in `inspection.required_by`. The following checks accumulate across applicable rows.

| Phase | Evidence |
|---|---|
| All | Resolved project matches the installed stack and defines services (`project`, `services`). |
| Monitor | Active services and valid replica counts (`active-services`). Health, job state and notifications are evaluated separately. |
| Backup and both restore phases | Bind or tmpfs storage, no inherited volumes, normalized bind paths and stack-local configuration inputs (`volumes-from`, `mount-type`, `bind-location`, `input-location`). |
| Monitor, backup and restore-start | Verify [declared storage](../standards/setup.md#external-storage) including symlink targets, required mounts and canaries (`declared-storage`). |
| Backup and restore-start | Required paths exist (`bind-available`, `input-available`). Optional service environment files are exempt. |
| Restore-start | On networkless hosts, use host or disconnected networking without published ports (`networkless`). |
| Backup | Check the mount table for nested filesystems and bind mounts (`nested-mount`). Require running, exited or created states (`runtime-state`). Match project container paths, ordered Compose files and services against all profiles (`runtime-path`, `runtime-service`). |
| Backup | Compare deployed bind sources, targets and access, recognize config and secret targets, reject unsupported mounts and check availability (`runtime-type`, `runtime-bind`, `runtime-extra`, `runtime-location`, `runtime-available`). |

Setup status and retained wizard decisions grant no permissions. An otherwise manually prepared stack can pass without wizard state. A direct external application bind is supported and excluded from the archive. The exclusion produces a warning without an acknowledgement prompt or persisted decision. Protect its data separately. Verify host resources and external links. An existing directory alone cannot prove that its intended filesystem is mounted. Specify required mounts explicitly. Missing ordinary health checks and shared alias advice do not independently block these phases.

A backup can be **ready with limitations** when all mandatory rows pass and only supplementary runtime comparisons are incomplete. This label belongs to inspection. The command evaluates the actual mandatory rows again, reports missing supplementary coverage and asks separately about confirmed eligible drift. A missing mandatory observation can never produce limited readiness.

## What the commands still check

[Backup](backup-restore.md) requires separate approval for confirmed material configuration drift. Interactive approval defaults to no. Unattended use requires `--allow-drift` for these differences. This permission lasts one run and cannot override the table above, storage topology, archive boundaries, capacity, size approval or recovery checks. Keep other writers idle.

Restore-stage can accept missing bind targets for a files-only recovery. Before startup, restore also checks links, networks, images and required mounts. It resolves the published files again at the destination. A failure there leaves files for review. Cleanup has its own resource protection and immediate deletion rechecks.

## Changing a prerequisite

[checks.py](../lib/checks.py) consumes caller-owned evidence. A failed mandatory row blocks the phase. Missing or unknown mandatory results prevent approval even when there are no visible findings. A successful empty inventory differs from an unavailable one.

Add the subcheck and its phases to the catalog, implement the raw observation and test success, failure and missing evidence in [test_checks.py](../tests/test_checks.py). Review the full inspection table before updating `REQUIREMENTS`, the SHA-256 of Python's `json.dumps(table, sort_keys=True).encode()`. This detects incompatible copies. Installation integrity is checked separately. See [engineering tests](development/testing.md).
