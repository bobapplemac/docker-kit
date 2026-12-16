#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        tests/backup-vm.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Revision:    r4
# Modified:    2026-12-16
# Description: Verify cold backup, staged restore, and recovery on Debian.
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
docker_wrapper=/usr/local/bin/docker
tar_wrapper=/usr/local/bin/tar
[[ ! -e $stack && ! -L $stack && ! -e $docker_wrapper && ! -L $docker_wrapper &&
   ! -e $tar_wrapper && ! -L $tar_wrapper ]]
if docker image inspect "$image" >/dev/null 2>&1; then exit 1; fi
network_id=$(docker network inspect -f '{{.Id}}' docker-internal)
work=$(mktemp -d)
trap 'rm -f -- "$docker_wrapper" "$tar_wrapper"; printf "Fixture directory: %s\n" "$work"' EXIT
host=$(hostname -s)
default_dir=/var/backups/docker/${stack##*/}
legacy_dir=/var/backups/docker/$host/${stack##*/}
[[ ! -e $default_dir && ! -L $default_dir && ! -e $legacy_dir && ! -L $legacy_dir ]]
backup() { "$kit/bin/docker-backup" "${stack##*/}" --destination "$work/archives" "$@"; }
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
    profiles: [manual]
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

backup --dry-run --require-mount /
[[ -z $(inventory) && $(state "$app") == running ]]
reject backup --dry-run --require-mount "$work/external"
reject "$kit/bin/docker-backup" "${stack##*/}" --destination "$stack/output" --dry-run
reject "$kit/bin/docker-backup" "${stack##*/}" --destination "$work/external/output" --symlinks include --include-root "$work/external" --dry-run
ln -s "$work/missing" "$stack/broken"
reject backup --symlinks include --include-root "$work/external"
rm -- "$stack/broken"
ln -s .. "$stack/data/cycle"
reject backup --symlinks include --include-root "$work/external"
rm -- "$stack/data/cycle"
[[ $(state "$app") == running && -z $(inventory) ]]

"$kit/bin/docker-backup" "${stack##*/}" --destination "$legacy_dir"
legacy_archive=$(find "$legacy_dir" -type f -name '*.tar.gz')
legacy_listing=$(ls -A -- "$legacy_dir")
legacy_sums=$(sha256sum -- "$legacy_archive" "$legacy_archive.sha256")
"$kit/bin/docker-backup" "${stack##*/}" --dry-run > "$work/default-plan"
grep -Fq "Destination: $default_dir/${host}_${stack##*/}_" "$work/default-plan"
[[ ! -e $default_dir && $(state "$app") == running ]]
"$kit/bin/docker-backup" "${stack##*/}"
preserved=$(find "$default_dir" -maxdepth 1 -type f -name '*.tar.gz')
[[ ${preserved##*/} == "${host}_${stack##*/}_"*.tar.gz ]]
[[ $(stat -c %a "$preserved") == 600 && $(stat -c %a "$preserved.sha256") == 600 ]]
(cd "$default_dir" && sha256sum --check -- "$(basename "$preserved").sha256")
[[ $(ls -A -- "$legacy_dir") == "$legacy_listing" &&
   $(sha256sum -- "$legacy_archive" "$legacy_archive.sha256") == "$legacy_sums" ]]
tar -tzf "$preserved" > "$work/tar-list"
grep -Fxq "${stack##*/}/settings.yml" "$work/tar-list"
if grep -Fq '/external/nested/value' "$work/tar-list"; then exit 1; fi
restore --list "$preserved" > "$work/restore-list"
grep -Fxq "\"${stack##*/}/settings.yml\"" "$work/restore-list"

backup --symlinks include --include-root "$work/external"
included=$(find "$work/archives" -type f -name '*.tar.gz' ! -samefile "$preserved")
tar -tzf "$included" > "$work/tar-list"
grep -Fxq "${stack##*/}/external/nested/value" "$work/tar-list"
[[ $(state "$app") == running && $(state "$idle") == exited ]]
before=$(inventory)

# File-size limit causes a real tar/gzip write failure after both Docker calls.
dd if=/dev/urandom of="$stack/data/large" bs=1M count=2 status=none
if (ulimit -f 128; backup) > "$work/tar-failure.log" 2>&1; then
    printf '%s\n' 'Expected a tar write failure.' >&2
    exit 1
fi
grep -Fq 'Tar failed' "$work/tar-failure.log"
grep -Fq 'Resuming 1 previously running container' "$work/tar-failure.log"
[[ $(state "$app") == running && $(state "$idle") == exited && $(state "$stopped_replica") == exited &&
   $(inventory) == "$before" ]]
rm -- "$stack/data/large"

# Fail only the recovery call, while using the real Docker Engine for the stop.
cat > "$docker_wrapper" <<'WRAPPER'
#!/usr/bin/env bash
if [[ $* == '--host unix:///var/run/docker.sock container start '* ]]; then
    exit 47
fi
exec /usr/bin/docker "$@"
WRAPPER
chmod +x "$docker_wrapper"
if backup > "$work/restart-failure.log" 2>&1; then
    rm -- "$docker_wrapper"
    printf '%s\n' 'Expected a restart failure.' >&2
    exit 1
fi
rm -- "$docker_wrapper"
grep -Fq 'Restart failed' "$work/restart-failure.log"
[[ $(state "$app") == exited && $(state "$idle") == exited && $(inventory) == "$before" ]]
docker start "$app" >/dev/null

# Signal the backup while its real stack is stopped and tar is waiting.
cat > "$tar_wrapper" <<WRAPPER
#!/usr/bin/env bash
if [[ \$* == *' -czf '* ]]; then
    touch "$work/tar-ready"
    for attempt in {1..100}; do
        [[ ! -e "$work/tar-release" ]] || break
        sleep 0.1
    done
fi
exec /usr/bin/tar "\$@"
WRAPPER
chmod +x "$tar_wrapper"
"$kit/bin/docker-backup" "${stack##*/}" --destination "$work/archives" > "$work/signal.log" 2>&1 &
backup_pid=$!
for _ in {1..100}; do
    [[ ! -e $work/tar-ready ]] || break
    sleep 0.1
done
[[ -e $work/tar-ready && $(state "$app") == exited ]]
reject backup --dry-run
kill -TERM "$backup_pid"
touch "$work/tar-release"
status=0
wait "$backup_pid" || status=$?
rm -- "$tar_wrapper"
[[ $status == 143 && $(state "$app") == running && $(state "$idle") == exited && $(inventory) == "$before" ]]

# Lose a required mount after stop or during tar. Count attempts, even if
# Docker would refuse a start. The symlink target is outside the archive.
export fixture_dir=$work
docker stop "$app" >/dev/null
mkdir "$work/backing"
cp -a "$work/external/." "$work/backing/"
printf 'underlying\n' > "$work/external/nested/value"
rm -- "$work/external/.started"
cat > "$docker_wrapper" <<'WRAPPER'
#!/usr/bin/env bash
set -eu
case $* in
    '--host unix:///var/run/docker.sock container start '*)
        echo start >> "$fixture_dir/attempts" ;;
    '--host unix:///var/run/docker.sock container stop '*)
        /usr/bin/docker "$@"
        if [[ $loss == stop || $loss == waived ]]; then umount "$fixture_dir/external"; fi
        exit 0 ;;
esac
exec /usr/bin/docker "$@"
WRAPPER
cat > "$tar_wrapper" <<'WRAPPER'
#!/usr/bin/env bash
set -eu
if [[ $* == *' -czf '* ]]; then
    case $loss in
        remount) mount --bind "$fixture_dir/backing" "$fixture_dir/external" ;;
        signal) umount "$fixture_dir/external"; kill -TERM "$PPID" ;;
    esac
fi
exec /usr/bin/tar "$@"
WRAPPER
chmod +x "$docker_wrapper" "$tar_wrapper"
export loss
for loss in stop waived remount signal; do
    if [[ $loss == waived ]]; then
        # Synthetic extension only. No metadata schema is assumed.
        printf '\nx-docker-kit: {lint: {waivers: [{rule: STOR-03, reason: "Fixture"}]}}\n' >> "$stack/compose.yaml"
    fi
    mount --bind "$work/backing" "$work/external"
    [[ $work/external -ef $work/backing ]]
    docker start "$app" >/dev/null
    : > "$work/attempts"
    status=0
    backup --require-mount "$work/external" > "$work/loss-$loss.log" 2>&1 || status=$?
    if [[ $loss == signal ]]; then [[ $status == 143 ]]; else [[ $status == 1 ]]; fi
    grep -Fq 'Restart failed or unsafe' "$work/loss-$loss.log"
    grep -Fq "$app" "$work/loss-$loss.log"
    [[ ! -s $work/attempts && $(inventory) == "$before" ]]
    [[ $(state "$app") == exited && $(state "$idle") == exited && $(state "$stopped_replica") == exited ]]
    if [[ $loss == remount ]]; then
        grep -Fq 'Storage changed' "$work/loss-$loss.log"
        umount "$work/external"
        umount "$work/external"
    fi
    [[ ! -e $work/external/.started && $(cat "$work/external/nested/value") == underlying ]]
    if [[ $loss == waived ]]; then cp "$work/source.yml" "$stack/compose.yaml"; fi
    mount --bind "$work/backing" "$work/external"
    [[ $work/external -ef $work/backing ]]
    docker start "$app" >/dev/null
    [[ $(docker exec "$app" /bin/busybox cat /external/nested/value) == 'external data' ]]
    docker stop "$app" >/dev/null
    umount "$work/external"
done
rm -- "$docker_wrapper" "$tar_wrapper"
printf 'external data\n' > "$work/external/nested/value"
docker start "$app" >/dev/null

reject restore --no-start "$preserved"
compose --profile manual stop app
backup --destination "$work/stopped"
[[ $(state "$app") == exited && $(state "$idle") == exited && $(state "$stopped_replica") == exited ]]
compose --profile manual down
mv -- "$stack" "$work/original"

# These archives exercise traversal, unsafe parents, duplicates, unsupported
# special files, invalid Compose, wrong project identity, and bad checksums.
python3 - "$work" "${stack##*/}" <<'PY'
import io
from pathlib import Path
import sys
import tarfile

work, stack = Path(sys.argv[1]), sys.argv[2]
description = {
    "absolute": ("/opt/docker-kit-restore-escape", tarfile.REGTYPE, "", b"escape"),
    "traversal": (f"{stack}/../docker-kit-restore-escape", tarfile.REGTYPE, "", b"escape"),
    "link-parent": (f"{stack}/link", tarfile.SYMTYPE, str(work), b""),
    "hardlink": (f"{stack}/hard", tarfile.LNKTYPE, "/etc/shadow", b""),
    "duplicate": (f"{stack}/compose.yaml", tarfile.REGTYPE, "", b"duplicate"),
    "fifo": (f"{stack}/fifo", tarfile.FIFOTYPE, "", b""),
    "invalid-compose": (None, None, "", b"services: [\n"),
    "wrong-project": (None, None, "", b"name: wrong-name\nservices:\n  app:\n    image: fixture\n"),
}
for case, (path, kind, link, content) in description.items():
    with tarfile.open(work / f"{case}.tar.gz", "w:gz") as archive:
        root = tarfile.TarInfo(stack)
        root.type = tarfile.DIRTYPE
        root.mode = 0o755
        archive.addfile(root)
        compose = tarfile.TarInfo(f"{stack}/compose.yaml")
        yaml = (work / "source.yml").read_bytes() if path else content
        compose.size = len(yaml)
        archive.addfile(compose, io.BytesIO(yaml))
        if path:
            member = tarfile.TarInfo(path)
            member.type = kind
            member.linkname = link
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content) if content else None)
        if case == "link-parent":
            member = tarfile.TarInfo(f"{stack}/link/docker-kit-restore-escape")
            member.size = 6
            archive.addfile(member, io.BytesIO(b"escape"))
PY
for case in absolute traversal link-parent hardlink duplicate fifo invalid-compose wrong-project; do
    reject restore --no-start "$work/$case.tar.gz"
    [[ ! -e $stack && ! -e /opt/docker-kit-restore-escape && ! -e $work/docker-kit-restore-escape ]]
done
cp -- "$preserved" "$work/incorrect.tar.gz"
printf '%064d\n' 0 > "$work/incorrect.tar.gz.sha256"
reject restore --no-start "$work/incorrect.tar.gz"
head -c -12 "$preserved" > "$work/corrupt.tar.gz"
reject restore --no-start "$work/corrupt.tar.gz"
[[ ! -e $stack ]]

restore --dry-run "$preserved" --require-mount /
[[ ! -e $stack ]]
restore "$preserved" --require-mount /
cmp -- "$stack/compose.yaml" "$work/source.yml"
[[ -L $stack/external && $(readlink "$stack/external") == "$work/external" ]]
[[ -L $stack/relative-link && -L $stack/absolute-internal && $stack/data/value -ef $stack/data/hard ]]
[[ $(stat -c '%u:%g:%a' "$stack/data/value") == 1234:1234:640 ]]
[[ $(stat -c %y "$stack/data/value") == '2025-05-06 07:08:09.123456789 +0000' ]]
[[ $(getfattr -n user.fixture --absolute-names -e hex "$stack/data/value" | tail -2 | head -1) == 'user.fixture=0x0001feff' ]]
getfacl -cn "$stack/data/value" "$stack/data" | cmp - "$work/acl"
[[ $(compose exec -T app /bin/busybox cat /data/value) == 'persisted data' ]]
[[ $(compose exec -T app /bin/busybox cat /external/nested/value) == 'external data' ]]
[[ -z $(compose --profile manual ps -q idle) ]]
compose down
mv -- "$stack" "$work/restored-preserve"

mv -- "$work/external" "$work/external-unavailable"
reject restore "$preserved"
[[ ! -e $stack ]]
restore --no-start "$preserved"
[[ -L $stack/external && ! -e $stack/external ]]
[[ -z $(compose ps -q) ]]
mv -- "$stack" "$work/restored-offline"

restore "$included"
[[ -d $stack/external && ! -L $stack/external && ! -L $stack/relative-link && ! -L $stack/absolute-internal ]]
[[ -f $stack/external/inner-link && ! -L $stack/external/inner-link ]]
[[ $(compose exec -T app /bin/busybox cat /external/inner-link) == 'external data' ]]
[[ $(compose exec -T app /bin/busybox cat /data/value) == 'persisted data' ]]
compose down
[[ $(docker image inspect -f '{{.Id}}' "$image") == "$image_id" ]]
[[ $(docker network inspect -f '{{.Id}}' docker-internal) == "$network_id" ]]
printf '%s\n' 'Backup and restore VM acceptance passed.'
