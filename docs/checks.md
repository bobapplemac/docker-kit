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
| Restore-start | On [networkless hosts](networkless.md), explicitly use `host` or `none` without network attachments, links or published ports (`networkless`). Build network guidance is advisory. |
| Backup | Check required resource types, archive boundaries and the mount table for nested filesystems and bind mounts (`nested-mount`). Unreviewed safe defaults (`storage-policy`) are advisory. Require running, exited or created states (`runtime-state`). Match project container paths, ordered Compose files and services against all profiles (`runtime-path`, `runtime-service`). |
| Backup | Compare deployed bind sources, targets and access, recognize config and secret targets, reject unsupported mounts and check availability (`runtime-type`, `runtime-bind`, `runtime-extra`, `runtime-location`, `runtime-available`). |
| Backup | Keep classified values out of project, image and storage identifiers (`backup-identifiers`). Require live agreement for running bind mounts (`live-storage`). |
| Cold backup | Confirm original running IDs, restart eligibility and shared namespace ownership (`cold-restart`). Allow running transient and auto-remove tasks to finish first. |

Setup status and retained wizard decisions grant no permissions. An otherwise manually prepared stack can pass without wizard state. A direct external application bind is supported and excluded from the archive. The warning and manifest entry require no acknowledgement. A stack-local link or mount has an independent [storage policy](../standards/backup.md#shared-resources). Protect its data separately. Verify host resources and external links. An existing directory alone cannot prove that its intended filesystem is mounted. Specify required mounts explicitly. Missing ordinary health checks and shared alias advice do not independently block these phases.

A backup can be **ready with limitations** when all mandatory rows pass and only supplementary runtime comparisons are incomplete. This label belongs to inspection. The command evaluates the actual mandatory rows again, reports missing supplementary coverage and reports ordinary configuration drift without requiring approval. A missing mandatory observation can never produce limited readiness.

## What the commands still check

[Backup](backup-restore.md) checks enrollment where applicable, ownership, protected paths, capacity, size, live deployment membership and storage. Missing local images limit recovery options but do not independently prevent capture. Lint never probes destinations, inventories backup libraries, exports images or calculates the archive size. Cold eligibility uses the configured mode in lint. A forced cold capture independently enforces cold requirements.

### Live bind identity

Run as root on the local Linux Docker host. For every running member, including replicas and manually enabled profiles, the current host source must agree with the object mounted at its container target. This covers read-only and writable directories, regular files, file-backed configs and secrets, declared canaries, nested mount boundaries and archive exclusions. Already stopped members still require host-side evidence.

Docker Kit checks the process against the Engine inventory, its Docker cgroup on cgroup v2, a PID handle, process start time, private mount namespace and root. It compares file type, device, inode, available birth evidence and backing mount roots through pinned descriptors. Each namespace uses its own mount table and generation evidence. Docker Kit neither runs commands in containers nor reads file contents to establish identity.

An in-place edit keeps the same object. A rename over a file, a redirected symlink or a replacement directory or mount may leave a container on the old object. **Stop and investigate a mismatch.** Compare the source and target with `docker inspect`, the host mount with `findmnt -T` and the intended application data. Preserve any diverged live data before reconciling the deployment. A restart can switch it to a different object. A matching canary name alone is insufficient.

Restricted procfs, a missing PID, an unrecognized cgroup, inaccessible mount or generation evidence, or a symlink within a container target path can prevent verification. Use a direct target and check the mount namespace on the Docker host. Host-side symlinks retain their normal storage checks. Docker Kit does not certify application reloads, remote storage availability or the safety of concurrent administration. Leave deployments and mounts stable throughout capture. Linux 6.8 or later is required for unique mount generations. An external socket or device bind needs a stable object identity. Docker Kit does not open the endpoint or certify the service or device behind it. Device mappings are outside bind comparison. Supported persistent file data is limited to regular files and directories with their declared links and mount policies.

Restore-stage and restore-start describe deployment prerequisites in inspection. `docker-restore` recovers files and selected images independently of installed-stack readiness. It validates the manifest, archive, targets and any image or tag changes and never deploys. Its postcheck helps an operator reconcile the restored stack. A remaining restore marker blocks setup and backup and is reported by lint and monitoring. Cleanup has its own resource protection and immediate deletion rechecks.

## Engine maintenance

Before changing a running Engine, Docker Kit checks the local daemon process and effective service arguments, storage configuration, open metadata files and live container inventory. This includes standalone containers and stacks outside the configured root. It compares host objects and nested mounts with running bind mounts and ordinary local volumes using the live bind checks above. Stopped members still need available host sources. Custom volume drivers, unresolved process evidence, unsupported storage settings or an ambiguous switch between overlay2 and the containerd image store require native review.

The check runs again after confirmation. During Debian package replacement Docker Kit also compares a temporary record of host objects and mount identities before releasing first-start protection. These checks do not freeze the host. Keep workload definitions, mounts, files, packages and service configuration stable throughout maintenance and until any deferred activation. Recheck storage before a later native restart. There is no automatic application migration or guarantee that a workload will accept changed infrastructure. Resolve mismatches while the original live data is still accessible.

A commissioned networkless Engine retains its authorization worker independently of management. Inspect component and root identities, service guards, worker decisions and live denial separately. Never create a network to test enforcement. A failed authorization service can prevent inventory entirely. Use [host-side repair](networkless.md#repair-authorization) before any operation requiring live evidence.

## Changing a prerequisite

[checks.py](../lib/checks.py) consumes caller-owned evidence. A failed mandatory row blocks the phase. Missing or unknown mandatory results prevent approval even when there are no visible findings. A successful empty inventory differs from an unavailable one.

Add the subcheck and its phases to the catalog, implement the raw observation and test success, failure and missing evidence in [test_checks.py](../tests/test_checks.py). Review the full inspection table before updating `REQUIREMENTS`, the SHA-256 of Python's `json.dumps(table, sort_keys=True).encode()`. This detects incompatible copies. Installation integrity is checked separately. See [engineering tests](development/testing.md).
