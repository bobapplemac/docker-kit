#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        tests/monitor-updates-vm.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Revision:    r1
# Modified:    2026-12-14
# Description: Verify registry updates, cached reports, and independent health.
# SPDX-License-Identifier: 0BSD
# -----------------------------------------------------------------------------
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
if [[ $# != 1 || $1 != --disposable-vm || $EUID != 0 || $(uname -m) != x86_64 ]] ||
    ! systemd-detect-virt --vm --quiet; then
    printf '%s\n' 'Usage on a fresh disposable Debian amd64 VM: sudo tests/monitor-updates-vm.sh --disposable-vm' >&2
    exit 2
fi

kit=$PWD/bin/docker-monitor
state=/var/lib/docker-kit/monitor
stack=/opt/kit-updates-proof
repo=127.0.0.1:5055/kit/app
tag=$repo:stable
cache=$state/updates.json
[[ ! -e $stack && ! -L $stack && ! -e $state && ! -L $state ]]
work=$(mktemp -d)
registry_pid=''
kuma_pid=''
refresh_pid=''
cleanup() {
    if [[ -n $registry_pid ]]; then kill -CONT "$registry_pid" 2>/dev/null || true; fi
    for pid in "$refresh_pid" "$registry_pid" "$kuma_pid"; do
        if [[ -n $pid ]]; then kill "$pid" 2>/dev/null || true; fi
    done
    printf 'Fixture directory: %s\n' "$work"
}
trap cleanup EXIT
reject() {
    if "$@"; then printf 'Expected %s to fail.\n' "$1" >&2; exit 1; fi
}
compose() { docker compose --project-directory "$stack" --file "$stack/compose.yaml" "$@"; }
monitor() { "$kit" "$1" --config "$work/config.json"; }

cat > "$work/registry.yml" <<CFG
version: 0.1
log:
  level: info
  formatter: json
storage:
  filesystem:
    rootdirectory: $work/store
http:
  addr: 127.0.0.1:5055
CFG
docker-registry serve "$work/registry.yml" > "$work/registry.log" 2>&1 &
registry_pid=$!
for _ in {1..30}; do
    if curl -fsS http://127.0.0.1:5055/v2/ >/dev/null 2>&1; then break; fi
    sleep 0.2
done
curl -fsS http://127.0.0.1:5055/v2/ > /dev/null

# The arm64 fixture is only metadata. The BusyBox rootfs runs on amd64.
mkdir -p "$work/root/bin" "$stack"
install -m 0755 /usr/bin/busybox "$work/root/bin/busybox"
publish() {
    local platform=$1 revision=$2 reference=$3
    printf '%s\n' "$revision" > "$work/root/revision"
    tar -C "$work/root" -c . |
        docker import --platform "$platform" - "$reference" >/dev/null
    docker push "$reference" >/dev/null
}
publish linux/amd64 amd64-v1 "$repo:amd64-v1"
publish linux/amd64 amd64-v2 "$repo:amd64-v2"
publish linux/arm64 arm64-v1 "$repo:arm64-v1"
publish linux/arm64 arm64-v2 "$repo:arm64-v2"
make_index() { docker buildx --builder default imagetools create --tag "$tag" "$@" >/dev/null; }
make_index "$repo:amd64-v1" "$repo:arm64-v1"
docker pull --platform linux/amd64 "$tag" >/dev/null
cat > "$stack/compose.yaml" <<YAML
name: kit-updates-proof
services:
  app:
    image: $tag
    platform: linux/amd64
    command: ["/bin/busybox", "sleep", "86400"]
    network_mode: none
    scale: 2
    stop_grace_period: 1s
YAML
compose up -d --pull never
app=$(compose ps -q app | head -1)
initial_image=$(docker inspect -f '{{.Image}}' "$app")
initial_start=$(docker inspect -f '{{.State.StartedAt}}' "$app")
pinned=$(docker buildx --builder default imagetools inspect --raw "$repo:amd64-v1" | sha256sum)
docker pull "$repo@sha256:${pinned%% *}" >/dev/null
docker run -d --pull never --name kit-updates-pinned "$repo@sha256:${pinned%% *}" /bin/busybox sleep 86400 >/dev/null
tar -C "$work/root" -c . | docker import --platform linux/amd64 - kit-updates-local:fixture >/dev/null
docker run -d --pull never --name kit-updates-local kit-updates-local:fixture /bin/busybox sleep 86400 >/dev/null
docker create --name kit-updates-stopped "$tag" /bin/busybox true >/dev/null

# Minimal loopback fixture records the health request independently of Docker.
python3 - "$work" <<'PY' > "$work/kuma.log" 2>&1 &
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import sys
from urllib.parse import parse_qs, urlsplit

directory = Path(sys.argv[1])


class Push(BaseHTTPRequestHandler):
    def do_GET(self):
        path = urlsplit(self.path)
        if path.path != "/api/push/fixture":
            self.send_error(404)
            return
        data = parse_qs(path.query)
        (directory / "health-result").write_text(data["status"][0] + "\n" + data["msg"][0])
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"ok":true}')


HTTPServer(("127.0.0.1", 5057), Push).serve_forever()
PY
kuma_pid=$!
cat > "$work/config.json" <<'JSON'
{
  "health": {"pushers":[{"name":"fixture","url":"http://127.0.0.1:5057/api/push/fixture","include_updates":true}]},
  "updates": {"max_age_seconds":600}
}
JSON

reject "$kit" outdated > "$work/empty" 2>&1
grep -Fq 'No usable update cache' "$work/empty"
tag_resolutions() {
    jq -Rs '[split("\n")[] | fromjson? |
        select(.["http.request.method"] == "HEAD" and .["http.request.uri"] == "/v2/kit/app/manifests/stable")] | length' \
        "$work/registry.log"
}
prior=$(tag_resolutions)
monitor updates > "$work/current"
[[ $(tag_resolutions) == "$((prior + 1))" ]]
[[ $(grep -c '^CURRENT kit-updates-proof-app-' "$work/current") == 2 ]]
grep -Fq 'SKIP kit-updates-local' "$work/current"
grep -Fq 'SKIP kit-updates-pinned' "$work/current"
if grep -Fq kit-updates-stopped "$work/current"; then exit 1; fi
[[ $(stat -c %a "$cache") == 600 ]]

make_index "$repo:amd64-v1" "$repo:arm64-v2"
monitor updates > "$work/arm-only"
[[ $(grep -c '^CURRENT kit-updates-proof-app-' "$work/arm-only") == 2 ]]
make_index "$repo:amd64-v2" "$repo:arm64-v2"
monitor updates > "$work/update"
[[ $(grep -c '^UPDATE kit-updates-proof-app-' "$work/update") == 2 ]]
[[ $(docker image inspect -f '{{.Id}}' "$tag") == "$initial_image" ]]
[[ $(docker inspect -f '{{.Image}} {{.State.StartedAt}}' "$app") == "$initial_image $initial_start" ]]

# Manually pull the newer tag. The running containers still use the old ID.
docker pull --platform linux/amd64 "$tag" >/dev/null
[[ $(docker image inspect -f '{{.Id}}' "$tag") != "$initial_image" ]]
monitor updates > "$work/pulled"
[[ $(grep -c '^UPDATE kit-updates-proof-app-' "$work/pulled") == 2 ]]
jq '.updates.include_stopped=true' "$work/config.json" > "$work/stopped-config.json"
"$kit" updates --config "$work/stopped-config.json" > "$work/stopped"
grep -Fq 'UPDATE kit-updates-stopped' "$work/stopped"

# A real registry request hangs while its process is stopped. Health and
# outdated must both finish while that refresh holds its separate lock.
before=$(sha256sum < "$cache")
kill -STOP "$registry_pid"
monitor updates > "$work/background" 2>&1 &
refresh_pid=$!
for _ in {1..30}; do
    if [[ -f $state/updates.lock ]] && ! flock -n "$state/updates.lock" true &&
        pgrep -f 'imagetools inspect --raw 127.0.0.1:5055/kit/app:stable' >/dev/null; then break; fi
    sleep .1
done
pgrep -f 'imagetools inspect --raw 127.0.0.1:5055/kit/app:stable' >/dev/null
timeout 5 "$kit" outdated > "$work/cached"
timeout 5 "$kit" health --config "$work/config.json" > "$work/health"
grep -Fxq 'up' "$work/health-result"
grep -Fq '1 image update' "$work/health-result"
[[ $(sha256sum < "$cache") == "$before" ]]
kill -0 "$refresh_pid"
reject monitor updates > "$work/locked" 2>&1
grep -Fq 'Another registry update check is active' "$work/locked"
kill -CONT "$registry_pid"
wait "$refresh_pid"
refresh_pid=''

# Recreate against the new local tag to make the update current.
compose up -d --pull never --force-recreate
monitor health > "$work/health-redeployed"
grep -Fxq 'up' "$work/health-result"
grep -Fq 'image update status unavailable' "$work/health-result"
monitor updates > "$work/redeployed"
[[ $(grep -c '^CURRENT kit-updates-proof-app-' "$work/redeployed") == 2 ]]
kill "$registry_pid"
wait "$registry_pid" || true
registry_pid=''
timeout 5 "$kit" outdated > "$work/offline"
[[ $(grep -c '^CURRENT kit-updates-proof-app-' "$work/offline") == 2 ]]
cp -- "$cache" "$work/good.json"
jq '.checked_at -= 3600 | .expires_at -= 3600' "$work/good.json" > "$state/.fixture-stale"
mv -fT "$state/.fixture-stale" "$cache"
reject "$kit" outdated > "$work/stale" 2>&1
grep -Fq 'Update cache is stale' "$work/stale"
monitor health > "$work/health-stale"
grep -Fxq 'up' "$work/health-result"
grep -Fq 'image update status unavailable' "$work/health-result"
reject monitor updates > "$work/failed"
grep -Eq '^ERROR .*registry (connection or TLS error|request timed out)' "$work/failed"
reject "$kit" outdated > "$work/failed-cached"
grep -Eq '^ERROR .*registry (connection or TLS error|request timed out)' "$work/failed-cached"
monitor health > "$work/health-failed"
grep -Fxq 'up' "$work/health-result"

# The same native registry with Basic auth proves that Buildx reuses Docker login.
password=$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')
printf '%s\n' "$password" | htpasswd -iBn fixture > "$work/htpasswd"
cat >> "$work/registry.yml" <<CFG
auth:
  htpasswd:
    realm: fixture
    path: $work/htpasswd
CFG
docker-registry serve "$work/registry.yml" >> "$work/registry.log" 2>&1 &
registry_pid=$!
for _ in {1..30}; do
    if [[ $(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:5055/v2/) == 401 ]]; then break; fi
    sleep .2
done
mkdir -m 0700 "$work/credentials"
export DOCKER_CONFIG="$work/credentials"
reject monitor updates > "$work/unauthorized"
grep -Fq 'registry authentication or access denied' "$work/unauthorized"
printf '%s\n' "$password" | docker login --username fixture --password-stdin 127.0.0.1:5055 > "$work/login" 2>&1
monitor updates > "$work/authenticated"
[[ $(grep -c '^CURRENT kit-updates-proof-app-' "$work/authenticated") == 2 ]]
if grep -Fq -- "$password" "$work/unauthorized" "$work/authenticated"; then exit 1; fi
printf '%s\n' 'Same-tag updates, cache, and independent health VM acceptance passed.'
