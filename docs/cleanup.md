# docker-cleanup

Paths below assume the default `stack_root: /opt` in `/etc/docker-kit.yaml`. A different validated root changes discovery and stack paths without moving data. Install the complete toolkit, including Python 3 and python3-yaml. See [shared checks](checks.md).

Check the discovery root in the plan. [Purging the toolkit](host.md#doctor-repair-and-uninstall) resets a custom root to `/opt` on reinstall. Reinstate your settings before cleanup. Protect images for other directories explicitly with `--keep`.

Run `docker-cleanup` manually after verifying an upgrade. It reviews unused images and build cache on the local rootful Docker Engine.

## Install and run

Use Bash, `jq`, the standard Debian `util-linux` and coreutils commands, and a local Docker Engine. Install the Compose plugin for stack protection and the Buildx plugin for cache cleanup. The command runs as root so it can inspect every stack under `/opt`. The [README quick start](../README.md#quick-start) includes `docker-cleanup`. Use the toolkit installer or run directly from a trusted checkout.

```bash
sudo docker-cleanup --dry-run --keep local/my-app:rollback
sudo docker-cleanup --keep local/my-app:rollback
```

The default reviews both images and build cache. Use `--images` or `--build-cache` to review just one. Dry run prints the candidates and their sizes without removing resources. Apply prompts for approval, or accepts `--yes` after you have reviewed the plan. Repeat `--keep IMAGE` for each rollback image you want to protect on that run. Tags, digests, and image IDs are accepted. An unresolved `--keep` reference aborts the plan so a typo cannot silently omit a rollback image.

## What survives cleanup

- An incomplete restore under the stack root blocks image cleanup, even before the Compose file is visible. Pending records in `/var/lib/docker-kit/backup/pending/` protect exact image IDs during manual reconciliation or recovery outside normal discovery. Unreadable evidence stops image cleanup. Preserve those records until the deployment is protected by real containers or discovered Compose inputs, or you have independently retired the recovery. After checking the recorded path, manifest digest and IDs, archive only the corresponding hold outside that directory and review `docker-cleanup --images --dry-run` again. Never clear the directory as routine maintenance.
- Images used by any existing container, including stopped containers, are protected by their actual image ID. The script also protects images resolved from `/opt/<stack>/compose.yaml`, including inactive Compose profiles and stopped stacks with no containers. The same conventional override and local .env selection applies here as in inspection. Resolve conflicting definitions before cleanup. Use `--keep` for images needed by projects outside that layout or by deployment overrides supplied separately. Before showing candidates and again before removal, Docker Kit checks the stack set, file selection, trust, input contents and pending holds. A changed selection requires a fresh review. Avoid concurrent edits or deployments during cleanup.
- Image review covers unused singly referenced tagged images and dangling images. Cleanup keeps images with multiple tags or digest aliases because removing them safely by immutable ID can require force. Docker also keeps parent images through `--no-prune` and can refuse a removal when a resource becomes busy.
- Containers, networks such as `docker-internal`, volumes, bind-mounted data, Dockerfiles, and archives are preserved. Docker receives individual image IDs for deletion.
- Cache cleanup targets reviewed private, unused records on the default local Docker builder. It preserves shared cache and internal and frontend records. Future builds may take longer while they rebuild removed cache. Image size totals can include shared layers. Buildx reports the cache it actually reclaims.

If Compose cannot resolve every stack, cleanup stops before removing anything. Compose resolution uses an isolated network namespace through `unshare --net` and a dummy Docker endpoint, with shared input checks. Stacks using `include`, `extends`, `label_file` or `provider` require manual review outside this path. If the host cannot create a network namespace, use `--build-cache` for cache-only maintenance. If Buildx is unavailable, use `--images` for image-only maintenance.

The script rechecks image protection and metadata before each deletion and rechecks cache eligibility before pruning. Only IDs from the approved plan are eligible for removal. Run cleanup while deployment or build changes are idle, since Docker and Compose changes outside the toolkit can overlap a run. If Docker refuses a deletion or a candidate changes after review, cleanup reports the issue and exits nonzero. Earlier successful deletions remain applied. Run another dry run to see the current state.

## Disposable VM smoke test

Install the [regular profile](host.md) on a fresh Debian 13 VM with registry access and install `busybox-static` for the fixture image payloads. Run `sudo tests/cleanup-vm.sh --disposable-vm` from the checkout. The suite compares resources before and after a dry run, a declined review, and a failed Compose discovery. It then verifies removal of an unused tagged image, a dangling image, and unused cache. It checks that running and stopped container images, stopped stack images, an explicit rollback image, networks, a volume, and application files survive. It also creates a container while a plan is awaiting approval to verify that its image survives the recheck.
