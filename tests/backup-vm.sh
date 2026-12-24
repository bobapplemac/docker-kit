#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        tests/backup-vm.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Verify complete portable backups, retention and deliberate restores on Debian.
# SPDX-License-Identifier: 0BSD
# -----------------------------------------------------------------------------
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
if [[ $# != 1 || $1 != --disposable-vm || $EUID != 0 ]] || ! systemd-detect-virt --vm --quiet; then
    printf '%s\n' 'Usage on a disposable Debian 13 VM: sudo tests/backup-vm.sh --disposable-vm' >&2
    exit 2
fi

kit=$PWD
stack=/opt/docker-kit-backup-proof
image=docker-kit-backup-proof:local
[[ ! -e $stack && ! -L $stack ]]
if docker image inspect "$image" >/dev/null 2>&1; then exit 1; fi
network_id=$(docker network inspect -f '{{.Id}}' docker-internal)
work=$(mktemp -d -p /mnt)
name=${stack##*/}
trap 'echo "Disposable fixtures: $work"' EXIT
backup() { "$kit/bin/docker-backup" "$name" "$@"; }
restore() { "$kit/bin/docker-restore" "$@"; }
compose() { docker compose --project-directory "$stack" -f "$stack/compose.yaml" "$@"; }
reject() {
    if "$@"; then
        printf 'Unexpected success for %s\n' "$*" >&2
        exit 1
    fi
}
state() { docker inspect --format '{{.State.Status}}' "$1"; }
inventory() { find "$work/archives" -mindepth 1 -printf '%P\n' | sort; }

mkdir -p "$work/rootfs/bin" "$work/external/nested" "$work/archives" "$stack/data"
# A mounted dataset can disappear while its original parent remains writable.
mount --bind "$work/external" "$work/external"
install -m 0755 /usr/bin/busybox "$work/rootfs/bin/busybox"
tar -C "$work/rootfs" -c . | docker import - "$image" >/dev/null
image_id=$(docker image inspect -f '{{.Id}}' "$image")
cat > "$stack/compose.yaml" <<'YAML'
name: docker-kit-backup-proof
services:
  app:
    image: docker-kit-backup-proof:local
    command: ["/bin/busybox", "sh", "-c", "echo started > /external/.started && exec /bin/busybox sleep 86400"]
    stop_grace_period: 1s
    volumes:
      - ./data:/data
      - ./external:/external
    networks:
      docker-internal:
        aliases: [docker-kit-backup-proof.docker.internal]
  idle:
    image: docker-kit-backup-proof:local
    command: ["/bin/busybox", "sleep", "86400"]
    stop_grace_period: 1s
    profiles: [manual, manual-alt]
    network_mode: "none"
networks:
  docker-internal:
    external: true
YAML
printf '%s\n' 'persisted data' > "$stack/data/value"
printf '%s\n' 'settings: preserved' > "$stack/settings.yml"
printf '%s\n' 'external data' > "$work/external/nested/value"
ln -- "$stack/data/value" "$stack/data/hard"
ln -s -- data/value "$stack/relative-link"
ln -s -- "$stack/settings.yml" "$stack/absolute-internal"
ln -s -- "$work/external" "$stack/external"
ln -s -- nested/value "$work/external/inner-link"
chown 1234:1234 "$stack/data/value"
chmod 0640 "$stack/data/value"
setfacl -m u:2001:r-- "$stack/data/value"
setfacl -m d:u:2001:r-x "$stack/data"
setfattr -n user.fixture -v '0x0001feff' "$stack/data/value"
touch -d '2025-05-06 07:08:09.123456789 UTC' "$stack/data/value"
getfacl -cn "$stack/data/value" "$stack/data" > "$work/acl"
cp -- "$stack/compose.yaml" "$work/source.yml"

compose --profile manual up -d --pull never --scale app=2
mapfile -t apps < <(compose ps -q app)
[[ ${#apps[@]} == 2 ]]
app=${apps[0]}
stopped_replica=${apps[1]}
idle=$(compose --profile manual ps -q idle)
docker stop "$stopped_replica" >/dev/null
compose --profile manual stop idle
[[ $(state "$app") == running && $(state "$idle") == exited && $(state "$stopped_replica") == exited ]]


python3 -IB tests/vault.py --disposable-vm "$work/archives"
mkdir -p "$stack"/{.docker-kit,.git}
printf "COMPOSE_PROFILES=manual\n" > "$stack/.env"
cat > "$stack/.docker-kit/config.yaml" <<EOF
directories:
  ./external: {symlink: "$work/external", require_mount: true, backup: symlink}
backup:
  targets: [fixture]
  tags: [daily, nightly]
  staging: {path: "$work/stage"}
  destinations:
    fixture: {path: "$work/archives"}
    missing: {path: "$work/missing"}
EOF
printf 'state preserved\n' >"$stack/.docker-kit/fixture"
printf 'history\n' >"$stack/.git/sentinel"
printf 'logs\n' >"$stack/app.log"
before=$(inventory)
(cd "$stack"; reject "$kit/bin/docker-backup")
backup --dry-run
reject backup --target unknown
reject backup --target missing
[[ $(inventory) == "$before" && $(state "$app") == running && ! -e $work/stage ]]
points="$work/archives/stacks/$name"
# The portable basename has one-second precision. Even on a very fast guest,
# an independent capture must not land on the previous point's timestamp.
next_point() {
    if [[ -e $points/$name-$(date -u +%Y%m%d-%H%M%SZ).json ]]; then sleep 1; fi
}
backup --protect --note 'Before update'
kept=("$points"/*.json)
[[ ${#kept[@]} == 1 ]]
file=${kept[0]}
archive=${file%.json}.tar.gz
jq -e --arg id "$image_id" '
    .protected and .note=="Before update" and .compose.profiles==["manual"] and
    .storage["./external"].backup=="symlink" and .images[$id].archived and
    (.services.app.replicas|length)==2 and (.services.idle.replicas[0].state=="exited")
' "$file"
[[ $(stat -c %a "$archive") == 600 && $(stat -c %a "$file") == 600 ]]
[[ $(sha256sum < "$archive" | cut -d' ' -f1) == "$(jq -r .archive.sha256 "$file")" ]]
tar -tzf "$archive" >"$work/list"
for member in settings.yml .git/sentinel .env .docker-kit/fixture .docker-kit/config.yaml app.log; do
    grep -Fx "$name/$member" "$work/list"
done
if grep -q /external/nested/value "$work/list"; then exit 1; fi
[[ $(state "$app") == running && $(state "$idle") == exited && $(state "$stopped_replica") == exited ]]
echo 'PASS protected manifest, original running IDs, profile, replicas and complete local contents'

# A cold write failure with real pigz must resume only the originally running set.
before=$(inventory)
dd if=/dev/urandom of="$stack/data/random" bs=1M count=2 status=none
next_point
if (ulimit -f 128; backup) >"$work/failed" 2>&1; then exit 1; fi
grep 'Compression failed' "$work/failed"
grep 'Original running set verified' "$work/failed"
[[ $(inventory) == "$before" && $(state "$app") == running && $(state "$idle") == exited &&
   $(state "$stopped_replica") == exited && -z $(ls -A "$work/stage") ]]
unlink "$stack/data/random"
echo 'PASS forced compression failure, no publication, guarded recovery and empty staging'

sed -i 's/backup: symlink/backup: contents/; /tags:/a\  mode: hot' "$stack/.docker-kit/config.yaml"
before=$(docker inspect -f '{{.State.StartedAt}}' "$app")
next_point
backup
[[ $before == "$(docker inspect -f '{{.State.StartedAt}}' "$app")" ]]
records=("$points"/*.json)
included=${records[1]}
jq -e '.mode=="hot" and .storage["./external"].backup=="contents"' "$included"
tar -tzf "${included%.json}.tar.gz" | grep -Fx "$name/external/nested/value"
docker stop "$app" >/dev/null
next_point
backup --cold
[[ $(state "$app") == exited && $(state "$idle") == exited && $(state "$stopped_replica") == exited ]]
compose --profile manual down
next_point
backup
records=("$points"/*.json)
[[ ${#records[@]} == 4 ]]
jq -e '.services.app.replicas[0].source=="manifest"' "${records[3]}"
"$kit/bin/docker-backup" verify "$name" --target fixture
"$kit/bin/docker-backup" list "$name" --target fixture --images --json |
    jq -e '.destinations[0].records[0].reference_count==4'
"$kit/bin/docker-backup" list "$name" --target fixture --json |
    jq -e '.destinations[0].records|length==4'
echo 'PASS unchanged hot IDs, cold override of hot, stopped set, historical image and inventory'

reject restore "$file" --offline --yes
mv "$stack" "$work/original"
reject restore "$included" --yes --offline
reject restore "$file" --offline </dev/null
reject restore "$file" --offline --map "./unknown=$work/new" --yes
reject restore "$archive"
restore "$file" --dry-run --verify --offline
[[ ! -e $stack ]]
docker image rm "$image" >/dev/null
restore "$file" --yes --offline
[[ -z $(compose ps -aq) ]]
cmp "$stack/compose.yaml" "$work/source.yml"
[[ -L $stack/external && $(readlink "$stack/external") == "$work/external" ]]
[[ -L $stack/relative-link && -L $stack/absolute-internal && $stack/data/value -ef $stack/data/hard ]]
[[ $(stat -c '%u:%g:%a' "$stack/data/value") == 1234:1234:640 ]]
[[ $(TZ=UTC stat -c %y "$stack/data/value") == '2025-05-06 07:08:09.123456789 +0000' ]]
getfattr -n user.fixture --absolute-names -e hex "$stack/data/value" | grep 'user.fixture=0x0001feff'
getfacl -cn "$stack/data/value" "$stack/data" | cmp - "$work/acl"
[[ $(docker image inspect -f '{{.Id}}' "$image") == "$image_id" ]]
compose up -d --no-build --pull never
[[ $(compose exec -T app /bin/busybox cat /data/value) == 'persisted data' ]]
[[ $(compose exec -T app /bin/busybox cat /external/nested/value) == 'external data' ]]
compose down
mv "$stack" "$work/restored-link"
echo 'PASS image reloaded offline, numeric ownership, modes, nanoseconds, ACLs, xattrs, links and native deployment'
umount "$work/external"
mv "$work/external" "$work/old-external"
reject restore "$included" --yes --map "./external=$work/external" --offline
[[ ! -e $stack && ! -e $work/external ]]
mkdir "$work/external"
mount --bind "$work/external" "$work/external"
restore "$included" --dry-run --map "./external=$work/external" --offline
umount "$work/external"
rmdir "$work/external"
echo 'PASS absent required mount refused before writes, empty dedicated mount accepted in preview'
restore "$included" --yes --local --no-images
[[ -d $stack/external && ! -L $stack/external && -L $stack/relative-link && -L $stack/external/inner-link ]]
cmp "$stack/external/nested/value" "$work/old-external/nested/value"
mv "$stack" "$work/restored-local"
restore "$included" --yes --map "./external=$work/new" --offline
[[ $(readlink "$stack/external") == "$work/new" && ! -e $work/external ]]
cmp "$work/new/nested/value" "$work/old-external/nested/value"
cmp "$stack/compose.yaml" "$work/source.yml"
[[ -z $(compose ps -aq) ]]
[[ $(docker network inspect -f '{{.Id}}' docker-internal) == "$network_id" ]]
mv "$stack" "$work/restored-map"
echo 'PASS local and redirected materialization, untouched authored settings and no automatic start'
