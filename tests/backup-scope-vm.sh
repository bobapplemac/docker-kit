#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        tests/backup-scope-vm.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Revision:    r1
# Modified:    2026-12-16
# Description: Verify archive boundaries, size authorization and cold rechecks.
# SPDX-License-Identifier: 0BSD
# -----------------------------------------------------------------------------
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
if [[ $# != 1 || $1 != --disposable-vm || $EUID != 0 ]] || ! systemd-detect-virt --vm --quiet; then
    printf 'Usage on a disposable Debian VM: sudo tests/backup-scope-vm.sh --disposable-vm\n' >&2
    exit 2
fi

backup=$PWD/bin/docker-backup
stack=/opt/kit-scope-proof
image=kit-scope-proof:local
wrapper=/usr/local/bin/docker
tar_wrapper=/usr/local/bin/tar
[[ ! -e $stack && ! -L $stack && ! -e $wrapper && ! -L $wrapper && ! -e $tar_wrapper && ! -L $tar_wrapper ]]
if docker image inspect "$image" >/dev/null 2>&1; then exit 1; fi
work=$(mktemp -d)
export DK_WORK=$work DK_STACK=$stack
trap 'rm -f -- "$wrapper" "$tar_wrapper"; printf "Fixture directory: %s\n" "$work"' EXIT
mkdir -p "$work/rootfs/bin" "$work/archives" "$work/outside" "$work/tiny" "$stack/data" "$stack/mount here"
cp /usr/bin/busybox "$work/rootfs/bin"
tar -C "$work/rootfs" -c . | docker import - "$image" >/dev/null
cat > "$stack/compose.yaml" <<'YAML'
name: kit-scope-proof
services:
  app:
    image: kit-scope-proof:local
    command: ["/bin/busybox", "sleep", "86400"]
    stop_grace_period: 1s
    network_mode: none
    volumes: ["./data:/data"]
YAML
compose() { docker compose -f "$stack/compose.yaml" "$@"; }
compose up -d --pull never
id=$(compose ps -q app)
state() { /usr/bin/docker inspect -f '{{.State.Status}} {{.State.StartedAt}}' "$id"; }
initial=$(state)
[[ $initial == 'running '* ]]
run=("$backup" kit-scope-proof --destination "$work/archives")
inventory() { find "$work/archives" -mindepth 1 | sort; }
reject() {
    local expected=$1 before
    shift
    before=$(inventory)
    if "${run[@]}" "$@" </dev/null > "$work/result" 2>&1; then
        printf 'Unexpected success, expected %s\n' "$expected" >&2
        exit 1
    fi
    grep -Fq "$expected" "$work/result" || { cat "$work/result" >&2; exit 1; }
    [[ $(inventory) == "$before" ]]
}

# Sparse logical data must count even when it compresses well. Hardlinks count once.
mkdir "$stack/data/media"
truncate -s 6G "$stack/data/media/video"
reject 'Size limit exceeded'
grep -Fq '5368709120' "$work/result"
grep -Fq '6.00GiB (limit 5.00GiB)' "$work/result"
grep -Fq "6.00GiB  'data/media'" "$work/result"
rm "$stack/data/media/video"
truncate -s 2M "$stack/data/payload"
touch "$stack/.hidden"
ln "$stack/data/payload" "$stack/hard"
reject 'Size limit exceeded' --max-size 1M
reject 'positive byte count' --max-size 0
export DOCKER_BACKUP_MAX_SIZE=1M
"${run[@]}" --dry-run > "$work/plan" 2>&1
grep -Eq 'Estimated space: [0-9.]+MiB \(available [0-9.]+[KMGT]iB\)' "$work/plan"
grep -Fq 'Dry run only' "$work/plan"
reject 'Size limit exceeded'
"${run[@]}" --max-size 3M --dry-run
before=$(inventory)
printf -v command '%q ' "${run[@]}"
if printf 'n\n' | script -qec "$command" /dev/null > "$work/decline"; then exit 1; fi
grep -Fq 'Allow up to 2.10MiB' "$work/decline"
grep -Fq 'cancelled before downtime' "$work/decline"
[[ $(state) == "$initial" && $(inventory) == "$before" ]]
printf 'y\n' | script -qec "$command" /dev/null > "$work/approve"
grep -Fq 'Backup complete' "$work/approve"
"${run[@]}" --max-size 3M
unset DOCKER_BACKUP_MAX_SIZE
latest=$(find "$work/archives" -name '*.tar.gz' | sort | tail -1)
tar -tzf "$latest" > "$work/list"
grep -Fxq 'kit-scope-proof/.hidden' "$work/list"

initial=$(state)
ln -s "$work/outside" "$stack/external"
mkfifo "$work/outside/forbidden"
"${run[@]}" --dry-run
reject 'unapproved' --symlinks include --max-size 50G
mount --bind "$work/outside" "$stack/mount here"
reject 'nested mount' --max-size 50G
umount "$stack/mount here"
mount -t tmpfs -o size=8M tmpfs "$stack/mount here"
reject 'nested mount' --max-size 50G
umount "$stack/mount here"
mount -t tmpfs -o size=1M tmpfs "$work/tiny"
reject 'capacity' --destination "$work/tiny" --max-size 50G
umount "$work/tiny"
[[ $(state) == "$initial" ]]
rm "$work/outside/forbidden"
touch "$work/outside/file"
mount --bind "$work/outside/file" "$stack/.hidden"
reject 'nested mount' --max-size 50G
umount "$stack/.hidden"
mount --bind "$stack/data" "$work/tiny"
reject 'destination is inside' --destination "$work/tiny"
umount "$work/tiny"
ln -s "$work/outside" "$stack/duplicate"
reject 'repeated external' --symlinks include --include-root "$work/outside"
rm "$stack/duplicate"
ln -s /etc/passwd "$stack/system"
reject 'system include root' --symlinks include --include-root "$work/outside" --include-root /etc/passwd
rm "$stack/system"
mkdir "$work/outside/sub"
ln -s /etc "$work/outside/escape"
reject 'unapproved' --symlinks include --include-root "$work/outside"
rm "$work/outside/escape"
mount --bind "$stack/data" "$work/outside/sub"
reject 'nested mount' --symlinks include --include-root "$work/outside"
umount "$work/outside/sub"
[[ $(state) == "$initial" ]]

# Change the source only after the real stop call. Monitor every start attempt.
cat > "$wrapper" <<'WRAPPER'
#!/usr/bin/env bash
set -eu
work=$DK_WORK stack=$DK_STACK
case $* in
    '--host unix:///var/run/docker.sock container start '*)
        echo start >> "$work/attempts" ;;
    '--host unix:///var/run/docker.sock container stop '*)
        /usr/bin/docker "$@"
        case $change in
            checkpoint) truncate -s 2200K "$stack/data/payload" ;;
            capacity) dd if=/dev/zero of="$work/tiny/fill" bs=1M count=6 status=none ;;
            large) truncate -s 4M "$stack/data/payload" ;;
            scope) ln -sfn "$work" "$stack/external" ;;
            mount) mount --bind "$work/outside" "$stack/mount here" ;;
        esac
        exit 0 ;;
esac
exec /usr/bin/docker "$@"
WRAPPER
chmod +x "$wrapper"
export change=checkpoint
"${run[@]}" --max-size 3M
[[ $(state) == 'running '* && $(stat -c %s "$stack/data/payload") == 2252800 ]]
change=capacity
mount -t tmpfs -o size=8M tmpfs "$work/tiny"
reject 'capacity' --destination "$work/tiny" --max-size 50G
[[ $(state) == 'running '* && $(ls -A "$work/tiny") == fill ]]
umount "$work/tiny"
change=large
reject 'Cold backup exceeds' --max-size 3M
[[ $(state) == 'running '* ]]
change=scope
reject 'symlink scope changed'
[[ $(state) == 'running '* ]]
ln -sfn "$work/outside" "$stack/external"
cat > "$tar_wrapper" <<'WRAPPER'
#!/usr/bin/env bash
set -eu
if [[ " $* " == *' -czf '* ]]; then
    case $change in
        late) touch "$DK_STACK/late" ;;
        grow) truncate -s 6M "$DK_STACK/data/payload" ;;
        omit) exec /usr/bin/tar --exclude=.hidden "$@" ;;
    esac
fi
exec /usr/bin/tar "$@"
WRAPPER
chmod +x "$tar_wrapper"
for change in late grow; do
    reject 'changed during archiving' --max-size 5M
    [[ $(state) == 'running '* ]]
done
change=omit
reject 'differ from the cold inventory' --max-size 8M
[[ $(state) == 'running '* ]]
rm "$tar_wrapper"
change=mount
: > "$work/attempts"
reject 'nested mount' --max-size 50G
[[ ! -s $work/attempts && $(state) == 'exited '* ]]
umount "$stack/mount here"
rm "$wrapper"
docker start "$id" >/dev/null
[[ $(state) == 'running '* ]]
compose down
docker image rm "$image" >/dev/null
mv "$stack" "$work/stack"
printf 'Archive scope and size VM acceptance passed.\n'
