# docker-cleanup

Paths below assume the default `stack_root: /opt` in `/etc/docker-kit.yaml`. A different validated root changes discovery and stack paths without moving data. Install the complete toolkit, including Python 3 and python3-yaml. See [shared checks](checks.md).

Run `docker-cleanup` manually after verifying an upgrade. It reviews unused images and build cache on the local rootful Docker Engine.

## Install and run

Use Bash, `jq`, the standard Debian `util-linux` and coreutils commands, and a local Docker Engine. Install the Compose plugin for stack protection and the Buildx plugin for cache cleanup. The command runs as root so it can inspect every stack under `/opt`. The [README quick start](../README.md#quick-start) includes `docker-cleanup`. Use the toolkit installer or run directly from a trusted checkout.

```bash
sudo docker-cleanup --dry-run --keep local/my-app:rollback
sudo docker-cleanup --keep local/my-app:rollback
```

The default reviews both images and build cache. Use `--images` or `--build-cache` to review just one. Dry run prints the candidates and their sizes without removing resources. Apply prompts for approval, or accepts `--yes` after you have reviewed the plan. Repeat `--keep IMAGE` for each rollback image you want to protect on that run. Tags, digests, and image IDs are accepted. An unresolved `--keep` reference aborts the plan so a typo cannot silently omit a rollback image.

## What survives cleanup

- Images used by any existing container, including stopped containers, are protected by their actual image ID. The script also protects images resolved from `/opt/<stack>/compose.yaml`, including inactive Compose profiles and stopped stacks with no containers. Render stacks with their usual image interpolation settings. Use `--keep` for images needed by projects outside that layout or by deployment overrides supplied separately.
- Image review covers unused singly referenced tagged images and dangling images. Cleanup keeps images with multiple tags or digest aliases because removing them safely by immutable ID can require force. Docker also keeps parent images through `--no-prune` and can refuse a removal when a resource becomes busy.
- Containers, networks such as `docker-internal`, volumes, bind-mounted data, Dockerfiles, and archives are preserved. Docker receives individual image IDs for deletion.
- Cache cleanup targets reviewed private, unused records on the default local Docker builder. It preserves shared cache and internal and frontend records. Future builds may take longer while they rebuild removed cache. Image size totals can include shared layers. Buildx reports the cache it actually reclaims.

If Compose cannot resolve every stack, cleanup stops before removing anything. Compose resolution uses an isolated network namespace through `unshare --net` and a dummy Docker endpoint, so local Compose includes are supported while remote includes cannot fetch resources during review. If the host cannot create a network namespace, use `--build-cache` for cache-only maintenance. If Buildx is unavailable, use `--images` for image-only maintenance.

The script rechecks image protection and metadata before each deletion and rechecks cache eligibility before pruning. Only IDs from the approved plan are eligible for removal. Run cleanup while deployment or build changes are idle, since Docker and Compose changes outside the toolkit can overlap a run. If Docker refuses a deletion or a candidate changes after review, cleanup reports the issue and exits nonzero. Earlier successful deletions remain applied. Run another dry run to see the current state.

## Disposable VM smoke test

Install the [regular profile](host.md) on a fresh Debian 13 VM with registry access and install `busybox-static` for the fixture image payloads. Run `sudo tests/cleanup-vm.sh --disposable-vm` from the checkout. The suite compares resources before and after a dry run, a declined review, and a failed Compose discovery. It then verifies removal of an unused tagged image, a dangling image, and unused cache. It checks that running and stopped container images, stopped stack images, an explicit rollback image, networks, a volume, and application files survive. It also creates a container while a plan is awaiting approval to verify that its image survives the recheck.

Milestone 2 passed this suite on a disposable Debian 13 amd64 VM with Docker Engine 29.10.2, Compose 5.8.1, and Buildx 0.39.1. The approved run removed two images and four cache records. Dry run, declined confirmation, and failed stack discovery left the test inventory intact. The image that gained a container reference after preview survived cleanup.
