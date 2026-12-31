# Testing and publication

Start in a clean trusted checkout on Debian with Bash, GNU utilities, util-linux, jq, Python 3, python3-yaml, python3-prompt-toolkit, python3-croniter, acl, pigz and ShellCheck. Use the repository runner as an ordinary user. It is not installed on hosts.

```bash
./tests/run.sh
./tests/run.sh --offline
./tests/run.sh --native
```

Default and offline are identical. They run Bash syntax, ShellCheck, unittest discovery and recovery injection without Docker. Native includes the offline checks with native test cases enabled. It requires /usr/bin/docker, the Compose plugin and isolated network namespaces. No running daemon is needed. Explicit native requests fail if the plugin or required isolation is unavailable. The runner stops at a failed suite and returns nonzero. Individual suites remain runnable as follows.

```bash
for script in install.sh bin/docker-* tests/*.sh; do bash -n "$script" || exit 1; done
shellcheck install.sh bin/docker-* tests/*.sh
python3 -B -m unittest discover -s tests
bash tests/backup-recovery.sh
git diff --check
```

Expect successful exits. Investigate skipped tests separately. Recovery fixtures substitute inventory and simulate changes between starts. Keep intentional deviations in [fixtures](../../tests/fixtures) and working examples in [standards](../../standards/examples). Run `bin/docker-kit lint --source --strict --json FILE` on each example and review the findings. Require zero exit status. Review redaction before sharing any report.

Run `KIT_NATIVE_TESTS=1 python3 -B tests/test_show.py -v` with a local Compose plugin and usable isolated network namespaces. Compare native models under the same directory, interpolation file and all profiles for both the original sources and a plain preview. Use synthetic inputs only. Test redirected, terminal and redacted output separately. In a disposable VM verify that removed overrides warn on stderr without changing the saved preview, then repeat with `--no-runtime`.

Run `KIT_NATIVE_TESTS=1 python3 -B tests/test_terminal.py -v` with the Debian terminal library. Actual pseudo-terminals exercise paste masking, deferred questions, interruption and resumption, range selection, resize, maintenance, reset, enrollment and read-only repository navigation. Check unchanged terminal attributes and inspect real screens in a disposable guest. The native fixture driver refuses deployment or privileged execution. Compare default disclosure with `--show-secrets` using only synthetic inputs.

## Integration

Use disposable Debian 13 systemd guests with snapshots. The VM scripts can install packages, change host networking, stop services and remove resources. Run only in the intended isolated guest. Do not use a live host or share its Docker socket. Start each independent scenario from the specified baseline. Check script preconditions, image tags and registry access before the run.

Select one scenario per guest. `--integration` runs that scenario alone. `--all` combines the native tier and that scenario on compatible images. Neither switch grants permission to change the current machine. Supply the explicit disposable VM designation only as root inside a dedicated guest. A VM check cannot establish that a production VM is safe. Use a local default Docker context, no endpoint overrides and no forwarded sockets.

```bash
sudo ./tests/run.sh --integration --disposable-vm bootstrap
sudo ./tests/run.sh --all --disposable-vm drift
```

Use `--help` for the scenario list. Bootstrap requires a clean machine without Docker and cannot be combined with the native tier. Run monitoring on an empty stack root with no previous monitor state. Registry scenarios require docker-registry, apache2-utils, BusyBox static and Buildx. Use fresh snapshots between scenarios. For remote backup use [the separate two-VM script](../../tests/backup-remote-vm.sh), a native SSH alias, dedicated key authentication, pinned SSH host keys, system Python 3 on the receiver and independent protected storage. Run host provisioning separately with the specific profile and baseline below.

| Baseline | Test inside the guest | What to verify |
|---|---|---|
| Fresh Debian | `sudo tests/bootstrap-vm.sh --disposable-vm` | Checkout and streamed bootstrap, interruption recovery, local edits, exact repair and removal |
| Independent official CE 29, default containerd store, no toolkit or daemon file, BusyBox 1.37 image and Debian python3-pexpect | `sudo tests/run.sh --integration --disposable-vm engine-safety` | Standalone file, directory and mount changes, missing evidence, adoption, altered APT removal, extra runtime users, armed socket and monitoring recovery |
| Separate unused official CE 29 guest with BusyBox 1.37 cached and no toolkit, workloads, host YAML or daemon file | `sudo tests/run.sh --integration --disposable-vm engine-management` | Exercise grants independently, simulate route conflicts, replace a bridge, defer and activate settings, release management and confirm a case-sensitive discovery reset |
| Unused guest freshly installed with `./install.sh --with-engine --profile networkless` and `docker pull busybox:1.37` | `sudo tests/run.sh --integration --disposable-vm networkless` | Explicit networking, independent build advice, waived restore blockers, missing worker, host alerts, repair, reload, release, purge and deliberate re-adoption |
| Fresh clone for each profile or adoption scenario | `sudo tests/host-vm.sh --disposable-vm regular` | Repeatability and service state. Repeat separately with the other scenarios in [host-vm.sh](../../tests/host-vm.sh). |
| Compose plugin and working namespace isolation | `KIT_NATIVE_TESTS=1 python3 -B -m unittest discover -s tests` | Real interpolation and controlled input selection |
| Idle regular Engine without running containers or monitor history, installed host file, local busybox:1.37 and unused /srv/kit-settings-proof | `sudo tests/settings-vm.sh --disposable-vm` | Custom discovery root, ignored inventory, explicit archive, blocked storage, drift and monitoring |
| Regular Engine and local test images | `sudo tests/validate-vm.sh --disposable-vm` | Inventory, coverage and phase decisions |
| Idle regular Engine, BusyBox 1.37 and unused /opt/kit-setup-proof | `sudo tests/setup-vm.sh --disposable-vm` | Same-filesystem bind and nested mount refusal, established canary loss, native startup, backup inclusion, guarded recovery, files-only restore without startup and verified link history |
| Regular Engine, docker-internal and local busybox:1.37 | `sudo tests/consistency-vm.sh --disposable-vm` | Overrides across consumers, advisory drift, external storage exclusion, original IDs and restored settings |
| Regular Engine with Buildx, busybox-static, local busybox:1.37, pigz and unused /opt/kit-drift-test and /opt/kit-image-proof | `sudo tests/drift-vm.sh --disposable-vm` | Removed overrides, tag changes, equivalent references, locally rebuilt named and generated images, original IDs, image-only capacity, transfer and export failures, selected destination reuse, corruption and limited restore |
| Regular Engine, docker-internal, OpenSSL, jq, curl, available port 18080 and unused /opt/miniflux | `sudo tests/miniflux-vm.sh --disposable-vm` | Native deployment, HTTP, database, network boundaries, restart, backup and restore |
| Rootful Linux Engine, cgroup v2, readable procfs, pigz, BusyBox 1.37 and unused /opt/kit-live-proof | `sudo tests/backup-scope-vm.sh --disposable-vm` | Size and archive boundaries, partial stop, outside restart, live bind identity, canary and mount changes, stale replicas, shared namespace ordering and hot postchecks |
| Regular Engine, docker-internal, busybox-static, acl, attr, pigz and separate staging capacity | `sudo tests/backup-vm.sh --disposable-vm` | Cold, hot, replicas, profiles, original IDs, pressure, image recovery, hardlinks, ACLs, binary attributes and mappings |
| Regular Engine, BusyBox static, local busybox:1.37 and unused /opt/kit-restore-proof | `sudo tests/restore-vm.sh --disposable-vm` | Conflicting tag, build, override, pristine originals, shell conflicts, ordinary startup, real termination signal, withheld files and cleanup protection |
| Two Debian guests with dedicated SSH alias and synthetic data | `sudo tests/backup-remote-vm.sh --disposable-vms vault` | Interrupted remote upload, independent publication, streamed recovery, protection, notes, verification and exact deletion |

For the live storage cases record full original IDs and start times before and after. Instrument stop and start requests and count new repository entries. Redirect a symlink, swap a directory, atomically replace individual files and remount a different source with a valid canary. Require refusal with zero lifecycle requests and no recovery point. Verify in-place edits and stable storage as positive controls. Simulate unavailable process evidence separately from actual namespace tests.

Repeat image tests on both the default containerd store and classic overlay2 where available. Compare the service reference, container image ID, local ID and any selected child before and after a pull or rebuild. Confirm inspection leaves IDs, tags, running state and local registry request counts unchanged. Check the original running set after backup and confirm that incomplete image coverage is visible independently of archive verification. Try restoring a previous revision’s point on an empty Engine and distinguish a missing image from damaged archive bytes. Never use a Compose dry run as an offline safety check.

Use the [recovery drill](../backup-restore.md#restore-one-recovery-point). Check dry-run nonmutation, protected points, maintenance locks, last confirmed deployments, loss of canaries and zero attempted unsafe starts. Verify rows in PostgreSQL after offline restore of Miniflux and check HTTP through Caddy. Exercise the published tools-only upgrade from the prior version, repair missing dependencies and modules, verify receipt hashes, then remove the toolkit while keeping the application operable. Test SMB and MooseFS identity, ACLs, remounts, large datasets, recovery time and actual free-space accounting separately on representative storage.

Also follow the acceptance sections for [cleanup](../cleanup.md) and [monitoring](../monitor.md). Remote backup needs separate disposable sender and receiver guests. For each canonical example, prepare documented inputs, run `docker compose config --quiet` in its directory and check representative applications through native Compose. Record image retrieval failures separately from configuration and runtime results.

For [networkless installations](../networkless.md) capture link, address, VLAN, route, rule, forwarding, listener and firewall evidence before, during and after activation and reboot. Include independent traffic checks. Exercise interruption during APT, an ordinary Engine upgrade, both clean and conflicting roots, socket activation, a running witness through authorization failure, stopped-Engine repair and a damaged reload. Check direct REST, Compose overrides and partial resources, BuildKit steps and builder workers separately. Repeat on disposable Proxmox infrastructure with a live guest where possible. For adoption compare storage roots, images, mounts, container identities and running states. Test native workload operation after toolkit removal. On failure save reviewed evidence outside the repository, diagnose the first failed check and revert the guest before a fresh attempt.

### Repository and schedule drills

- Create two stacks sharing an image. Change one byte of its archived copy only in a disposable repository. Verify the impact on both points, earlier check times and pruning. Restore the original bytes and recheck. Compare `verify --dry-run` with a real run. Exercise note changes, protection, a mistyped stack name and last-point deletion. Confirm another destination and all shared images survive. Compare a pipe with a real terminal.
- Use a separate guest with no test stack on it to restore a trusted r19 point offline. Exercise an absent tag, matching tag and conflicting tag. Compare the original bytes, deployment file order, image IDs and application data before and after removing the toolkit. Test an absent mandatory mount, incomplete marker and interrupted recovery before relying on cleanup.
- In an isolated guest enable Debian cron, use a short test period and check actual starts against `docker-backup status -v`. Force operation lock contention before stack selection. Check the failure, notification suppression and recovery on equivalent manual execution. Edit and comment the job. Exercise baseline, downtime, edits, multiple jobs, missed starts and daylight-saving cases in `test_backup_schedule.py`.
- For upgrades, start with the published r19 package list. Test the installed updater followed by diagnosis and repair as well as a fresh current bootstrap. Confirm `python3-croniter`, all managed hashes, removal protections, retained configuration and ordinary native operation.

## Preparation acceptance

Repeat the [Miniflux example](../../standards/examples/miniflux/README.md) from a fresh clone. Compare manual and guided setup. Verify no containers exist before native deployment. Inspect private permissions and a clean Git status. Verify HTTP, database identity, native restart, backup, restore, state and continued operation after toolkit removal. In an isolated guest compare root, a passwordless sudo administrator and a user without escalation. Test a new dedicated system user, pre-existing matching group, UID collision, partial work on refusal and retained identities. Repeat the public bootstrap and upgrade path on clean guests, including terminal dependency checks and receipt comparison.

### Native initialization evidence

On Debian 13.8 with Engine 29.10.2 and Compose v5.8.1, a local fixture image held seed files at `/factory`. Mounting `./data` there hid the original files during [pre_start](https://docs.docker.com/reference/compose-file/services/#pre_start). An initializer failure prevented application startup. A retry attempted initialization again. A `volumes: !override` entry exposed a second path in the resolved configuration, but the created container retained the obstructing bind too.

With seed content also available outside the bind, initialization succeeded before the main process. An unchanged running service did not repeat the hook. Forced recreation repeated it, preserving operator changes through an explicit completion check. A dedicated one-shot service mounting only `/target` could copy from the original `/factory` and release a dependent via `service_completed_successfully`. Prefer the latter when the image contains a single obscured seed path. Check actual mounts and lifecycle on every supported target. Keep copying and success markers in the recipe.

## Publish a coherent installation

1. Check the [development instructions](../../AGENTS.md). Increment [REVISION](../../REVISION) once per separately published functional change. Group related unpublished changes together. Documentation alone may retain the revision. Record meaningful changes in the [changelog](../../CHANGELOG.md).
2. Check all five utilities with `--help` and `--version` in both checkout and installed form without root, network or Engine access. Confirm identical revisions. Test edits under unchanged revisions and upstream documentation-only changes independently.
3. Check relative Markdown links, catalog identifiers and removed command references. After committing, fetch the current base and run `python3 -B tests/revision.py origin/main` and `git diff --check origin/main...HEAD` before pushing. Resolve failures before publication.
4. For authorized publication use a fast-forward and verify local and remote commits, clean status and installed behavior from the published bootstrap. Record guest versions, commands, actual outcomes, limitations and remaining risks. Keep transcripts, VM materials and review packages outside Git.
