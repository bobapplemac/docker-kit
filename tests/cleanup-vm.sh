#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        tests/cleanup-vm.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Verify Docker cleanup and resource protection on Debian.
# SPDX-License-Identifier: 0BSD
# -----------------------------------------------------------------------------
# Run on a fresh disposable Debian VM with Docker Kit's regular profile installed.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

if [[ $# != 1 || $1 != --disposable-vm || $EUID != 0 ]] || ! systemd-detect-virt --vm --quiet; then
    printf 'Usage on a disposable Debian 13 VM: sudo tests/cleanup-vm.sh --disposable-vm\n' >&2
    exit 2
fi

work=$(mktemp -d)
stack_root=$(/usr/bin/python3 -I -B lib/config.py root)
stack=$stack_root/cleanup-proof
broken=$stack-invalid
[[ ! -e $stack && ! -e $broken ]]
trap 'rm -r -- "$work"' EXIT
cleanup() { ./bin/docker-cleanup "$@"; }

new_image() {
    local marker=$1
    shift
    printf '%s\n' "$marker" > "$work/rootfs/marker"
    tar -C "$work/rootfs" -cf - . | docker image import - "$@"
}

snapshot() {
    printf 'Images\n'
    docker image ls --all --no-trunc --format '{{.ID}} {{.Repository}} {{.Tag}}' | sort
    printf 'Containers\n'
    docker container ls --all --no-trunc --format '{{.ID}} {{.State}}' | sort
    printf 'Networks\n'
    docker network ls --no-trunc --format '{{.ID}} {{.Name}}' | sort
    printf 'Volumes\n'
    docker volume ls --format '{{.Name}}' | sort
    printf 'Build cache IDs\n'
    docker buildx du --builder default --format '{{.ID}}' | sort
    sha256sum "$stack"/{compose.yaml,.env,Dockerfile,data}
}

mkdir -p "$work/rootfs/bin" "$work/build" "$stack"
cp -- "$(command -v busybox)" "$work/rootfs/bin/busybox"
running=$(new_image running cleanup-test:running)
stopped=$(new_image stopped cleanup-test:stopped)
compose_image=$(new_image compose cleanup-test:compose)
profile_image=$(new_image profile cleanup-test:profile)
builder_image=$(new_image build-only cleanup-proof-builder:latest)
rollback=$(new_image rollback cleanup-test:rollback)
multi=$(new_image multi cleanup-test:multi-one)
docker tag cleanup-test:multi-one cleanup-test:multi-two
unused=$(new_image unused cleanup-test:unused)
dangling=$(new_image dangling)
docker run --detach --name cleanup-test-running cleanup-test:running /bin/busybox sleep 600
docker create --name cleanup-test-stopped cleanup-test:stopped /bin/busybox true

# The stopped stack has no containers. Cover .env, inactive profiles, build-only
# default names, and a digest-pinned image from the local store.
docker pull busybox:1.37
digest_ref=$(docker image inspect busybox:1.37 --format '{{index .RepoDigests 0}}')
digest_image=$(docker image inspect busybox:1.37 --format '{{.Id}}')
cat > "$stack/compose.yaml" <<'COMPOSE'
name: cleanup-proof
services:
  app:
    image: "${CLEANUP_PROOF_IMAGE:?set the image}"
    volumes:
      - ./data:/proof:ro
  optional:
    image: cleanup-test:profile
    profiles: [optional]
  builder:
    build: .
  pinned:
    image: "${CLEANUP_PROOF_DIGEST:?set the digest}"
  future:
    image: cleanup-test:future-pull
COMPOSE
printf 'CLEANUP_PROOF_IMAGE=cleanup-test:compose\nCLEANUP_PROOF_DIGEST=%s\n' "$digest_ref" > "$stack/.env"
printf 'stack bind data\n' > "$stack/data"
printf 'FROM scratch\nCOPY data /proof\n' > "$stack/Dockerfile"
docker network inspect docker-internal --format '{{.Id}}' > "$work/bridge"
docker network create cleanup-test-unused > "$work/other-bridge"
docker volume create cleanup-test-volume
docker run --rm --network none -v cleanup-test-volume:/proof cleanup-test:running \
    /bin/busybox sh -c 'echo "volume payload" > /proof/value'

printf 'unique BuildKit input\n' > "$work/build/input"
printf 'FROM scratch\nCOPY input /input\n' > "$work/build/Dockerfile"
docker buildx build --builder default --output type=cacheonly "$work/build"
docker buildx du --builder default --format=json |
    jq -r 'select(.Reclaimable and (.Shared | not) and .Type != "internal" and .Type != "frontend") | .ID' |
    sort > "$work/reclaimable"
[[ -s $work/reclaimable ]]

snapshot > "$work/original"
cleanup --dry-run --keep cleanup-test:rollback | tee "$work/preview"
grep -F "$unused" "$work/preview"
grep -F "$dangling" "$work/preview"
while IFS= read -r cache_id; do grep -F "$cache_id" "$work/preview"; done < "$work/reclaimable"
snapshot > "$work/after-preview"
diff -u "$work/original" "$work/after-preview"

# Noninteractive runs require approval, and refusing at the terminal is read-only.
if cleanup --keep cleanup-test:rollback </dev/null; then exit 1; fi
printf 'n\n' | script -qec './bin/docker-cleanup --keep cleanup-test:rollback' /dev/null > "$work/cancelled"
grep -F 'Cleanup cancelled.' "$work/cancelled"
snapshot > "$work/after-cancel"
diff -u "$work/original" "$work/after-cancel"

mkdir "$broken"
cat > "$broken/compose.yaml" <<'COMPOSE'
services:
  missing:
    image: "${CLEANUP_PROOF_NOT_DEFINED}-example:latest"
COMPOSE
if cleanup --yes --keep cleanup-test:rollback > "$work/failed" 2>&1; then exit 1; fi
grep -F 'Could not resolve every image' "$work/failed"
snapshot > "$work/after-failure"
diff -u "$work/original" "$work/after-failure"
rm -- "$broken/compose.yaml"
rmdir -- "$broken"

# Change .env *after* the last Compose resolution, during a real image
# lookup. The first pass protects publication, the second protects removal.
wrapper=/usr/local/bin/docker
[[ ! -e $wrapper && ! -L $wrapper ]]
cp -p "$stack/.env" "$work/environment"
cat > "$work/docker" <<'SH'
#!/bin/bash
set -eu
/usr/bin/docker "$@"
if [[ ${!#} == cleanup-test:compose && $* == *'image inspect'* ]]; then
    echo lookup >>"$TRIAL/count"
    if [[ $(wc -l <"$TRIAL/count") == "$AT" ]]; then
        sed -i 's/cleanup-test:compose/cleanup-test:unused/' "$INPUT"
    fi
fi
SH
chmod 700 "$work/docker"
ln -s "$work/docker" "$wrapper"
trap 'if [[ $(readlink "$wrapper") == "$work/docker" ]]; then unlink "$wrapper"; fi; rm -r -- "$work"' EXIT
for at in 1 2; do
    : >"$work/count"
    mode=--dry-run
    if (( at == 2 )); then mode=--yes; fi
    if TRIAL=$work AT=$at INPUT=$stack/.env cleanup --images "$mode" --keep cleanup-test:rollback >"$work/changed" 2>&1; then
        exit 1
    fi
    grep -F 'Could not confirm stable Compose inputs' "$work/changed"
    if (( at == 1 )) && grep -q 'Image candidates' "$work/changed"; then exit 1; fi
    cp -p "$work/environment" "$stack/.env"
done
unlink "$wrapper"
trap 'rm -r -- "$work"' EXIT
snapshot > "$work/after-race"
diff -u "$work/original" "$work/after-race"
echo 'PASS deployment inputs changed during lookup, no stale plan or removal'

cleanup --yes --keep cleanup-test:rollback | tee "$work/cleanup"
for image in "$running" "$stopped" "$compose_image" "$profile_image" "$builder_image" "$rollback" "$multi" "$digest_image"; do
    docker image inspect --format '{{.Id}}' "$image" | grep -Fx "$image"
done
docker image inspect cleanup-test:multi-two >/dev/null
for image in "$unused" "$dangling"; do
    if docker image inspect "$image" >/dev/null 2>&1; then exit 1; fi
done
[[ $(docker inspect --format '{{.State.Running}}' cleanup-test-running) == true ]]
[[ $(docker inspect --format '{{.State.Running}}' cleanup-test-stopped) == false ]]
docker network inspect docker-internal --format '{{.Id}}' | diff -u "$work/bridge" -
docker network inspect cleanup-test-unused --format '{{.Id}}' | diff -u "$work/other-bridge" -
volume_path=$(docker volume inspect --format '{{.Mountpoint}}' cleanup-test-volume)
grep -Fx 'volume payload' "$volume_path/value"
grep -F " $stack/" "$work/original" | sha256sum -c -
docker buildx du --builder default --format '{{.ID}}' | sort > "$work/cache-after"
[[ -z $(comm -12 "$work/reclaimable" "$work/cache-after") ]]

# A candidate may acquire a reference while the administrator reviews the plan.
race_image=$(new_image race cleanup-test:race)
mkfifo "$work/answer"
exec {answer_fd}<>"$work/answer"
(
    exec {answer_fd}>&-
    script -qefc './bin/docker-cleanup --images --keep cleanup-test:rollback' /dev/null \
        < "$work/answer" > "$work/race" 2>&1
) &
review=$!
for _ in {1..100}; do
    if grep -Fq 'Remove the listed candidates?' "$work/race"; then break; fi
    sleep 0.1
done
if ! grep -Fq 'Remove the listed candidates?' "$work/race"; then
    kill "$review" 2>/dev/null || true
    cat "$work/race" >&2
    exit 1
fi
docker create --name cleanup-test-race cleanup-test:race /bin/busybox true
printf 'y\n' >&"$answer_fd"
exec {answer_fd}>&-
if wait "$review"; then exit 1; fi
grep -F "Kept $race_image because it is now protected." "$work/race"
docker image inspect "$race_image" >/dev/null
docker container inspect cleanup-test-race >/dev/null

printf 'Passed cleanup dry-run, confirmation, refusal on incomplete discovery, protected resources, cache, and race recheck.\n'
