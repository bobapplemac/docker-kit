#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        tests/backup-remote-vm.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Revision:    r1
# Modified:    2026-12-14
# Description: Verify interrupted remote backups and retries across two VMs.
# SPDX-License-Identifier: 0BSD
# -----------------------------------------------------------------------------
set -euo pipefail
umask 077
export LC_ALL=C
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

if [[ $# != 1 || $1 != --disposable-vms || $EUID != 0 || $(hostname -s) != dk-remote-sender ]] ||
    ! systemd-detect-virt --vm --quiet; then
    printf '%s\n' 'Usage on the disposable sender: sudo tests/backup-remote-vm.sh --disposable-vms' >&2
    exit 2
fi

kit=$PWD
stack=/opt/docker-kit-remote-proof
image=docker-kit-remote-proof:local
vault=/home/debian/archive-vault
endpoint=backup-fixture:$vault
wrapper=/usr/local/bin/rsync
[[ ! -e $stack && ! -L $stack && ! -e $wrapper && ! -L $wrapper ]]
if docker image inspect "$image" >/dev/null 2>&1; then exit 1; fi
remote() { ssh -T -o BatchMode=yes -o StrictHostKeyChecking=yes backup-fixture "$@"; }
remote "test \"\$(hostname -s)\" = dk-remote-receiver && systemd-detect-virt --vm --quiet"
remote "test -z \"\$(find '$vault' -mindepth 1 -print -quit)\""
work=$(mktemp -d)
export DK_REMOTE_TEST_DIR=$work
trap 'rm -f -- "$wrapper"; printf "Fixture directory: %s\n" "$work"' EXIT
backup() { "$kit/bin/docker-backup" "${stack##*/}" --destination "$work/archives" "$@"; }
upload() { "$kit/bin/docker-backup" --upload "$1" --remote "${2:-$endpoint}"; }
compose() { docker compose --project-directory "$stack" -f "$stack/compose.yaml" "$@"; }
state() { docker inspect -f '{{.State.Status}} {{.State.StartedAt}}' "$1"; }
reject() {
    if "$@"; then
        printf 'Unexpected success for %s\n' "$*" >&2
        exit 1
    fi
}

mkdir -p "$work/rootfs/bin" "$work/archives" "$stack/data"
install -m 0755 /usr/bin/busybox "$work/rootfs/bin/busybox"
tar -C "$work/rootfs" -c . | docker import - "$image" >/dev/null
cat > "$stack/compose.yaml" <<'YAML'
name: docker-kit-remote-proof
services:
  app:
    image: docker-kit-remote-proof:local
    command: ["/bin/busybox", "sleep", "86400"]
    stop_grace_period: 1s
    network_mode: none
    volumes:
      - ./data:/data
YAML
dd if=/dev/urandom of="$stack/data/payload" bs=1M count=24 status=none
payload=$(sha256sum < "$stack/data/payload")
compose up -d --pull never
app=$(compose ps -q app)
original=$(state "$app")
[[ $original == 'running '* ]]

cat > "$wrapper" <<'WRAPPER'
#!/usr/bin/env bash
set -euo pipefail
work=${DK_REMOTE_TEST_DIR:?}
if [[ -f $work/throttle ]]; then
    printf '%s\n' "$$" > "$work/rsync-pid"
    exec /usr/bin/rsync --bwlimit=1024 "$@"
fi
/usr/bin/rsync --stats "$@"
if [[ -f $work/corrupt ]]; then
    archive=${@: -3:1}
    target=${!#}
    stage=${target#backup-fixture:}
    stage=${stage%/}
    name=${archive##*/}
    [[ $stage =~ ^/home/debian/archive-vault/\.docker-kit-incoming/[a-zA-Z0-9_.-]+$ ]]
    [[ $name =~ ^[A-Za-z0-9_][A-Za-z0-9_.-]*\.tar\.gz$ ]]
    ssh -T -o BatchMode=yes -o StrictHostKeyChecking=yes backup-fixture "bash -s -- $stage/$name" <<'CORRUPT'
set -euo pipefail
stamp=$(mktemp)
touch -r "$1" "$stamp"
printf 'X' | dd of="$1" bs=1 count=1 conv=notrunc status=none
touch -r "$stamp" "$1"
rm -- "$stamp"
CORRUPT
fi
WRAPPER
chmod 0755 "$wrapper"

# A dry run must leave both Docker and the receiving directory untouched.
backup --remote "$endpoint" --dry-run
[[ $(state "$app") == "$original" ]]
remote "test -z \"\$(find '$vault' -mindepth 1 -print -quit)\""

# Interrupt SSH while the real rsync data stream is in progress.
touch "$work/throttle"
"$kit/bin/docker-backup" "${stack##*/}" --destination "$work/archives" --remote "$endpoint" > "$work/interrupted.log" 2>&1 &
backup_pid=$!
for _ in {1..60}; do
    if [[ -s $work/rsync-pid ]] &&
        remote "test -n \"\$(find '$vault/.docker-kit-incoming' -type f -size +2M -print -quit)\""; then
        break
    fi
    sleep 0.25
done
remote "test -n \"\$(find '$vault/.docker-kit-incoming' -type f -size +2M -print -quit)\""
after_backup=$(state "$app")
[[ $after_backup == 'running '* && $after_backup != "$original" ]]
# The local backup has released /opt before the transfer begins.
flock -n /opt true
archive=$(find "$work/archives" -maxdepth 1 -type f -name '*.tar.gz')
name=${archive##*/}
final=$vault/${name%.tar.gz}
rsync_pid=$(cat "$work/rsync-pid")
ssh_pid=$(pgrep -P "$rsync_pid" -x ssh)
kill -TERM "$ssh_pid"
if wait "$backup_pid"; then
    printf '%s\n' 'Expected the upload to fail after disconnecting SSH.' >&2
    exit 1
fi
rm -- "$work/throttle"
grep -Fq 'Local backup complete' "$work/interrupted.log"
remote "flock -w 15 '$vault' true && test ! -e '$final' &&
    test -n \"\$(find '$vault/.docker-kit-incoming' -path '*/.rsync-partial/*' -type f -size +1M -print -quit)\""
(cd "$work/archives" && sha256sum --check -- "$name.sha256")
[[ $(state "$app") == "$after_backup" ]]

# Hold the Docker Kit stack lock throughout the retry. Rsync reports reused data.
(
    exec {stack_lock}</opt
    flock -xn "$stack_lock"
    upload "$archive"
) > "$work/retry.log" 2>&1
awk '/^Matched data:/ {gsub(/,/, "", $3); if ($3 > 1048576) resumed=1} END {exit !resumed}' "$work/retry.log"
grep -Fq 'Remote archive verified:' "$work/retry.log"
[[ $(state "$app") == "$after_backup" ]]
remote "cd '$final' && sha256sum --check -- '$name.sha256' && test \"\$(stat -c %a -- '$name')\" = 600"
upload "$archive" | grep -F 'Remote archive already verified:'
reject upload "$archive" "backup-fixture-unknown:$vault"

# Damage a second archive on the receiving VM after rsync returns successfully.
backup --destination "$work/corruption"
corrupt=$(find "$work/corruption" -maxdepth 1 -type f -name '*.tar.gz')
corrupt_name=${corrupt##*/}
corrupt_final=$vault/${corrupt_name%.tar.gz}
new_state=$(state "$app")
touch "$work/corrupt"
if upload "$corrupt" > "$work/rejected.log" 2>&1; then
    printf '%s\n' 'Expected receiver-side SHA-256 validation to fail.' >&2
    exit 1
fi
rm -- "$work/corrupt"
grep -Fq 'Received archive failed SHA-256 verification' "$work/rejected.log"
remote "test ! -e '$corrupt_final' && cd '$final' && sha256sum --check -- '$name.sha256'"
upload "$corrupt"
[[ $(state "$app") == "$new_state" ]]
remote "cd '$corrupt_final' && sha256sum --check -- '$corrupt_name.sha256'"

# No existing published archive may be overwritten with a different digest.
mkdir "$work/conflict"
cp -- "$corrupt" "$work/conflict/$name"
printf 'changed archive bytes' >> "$work/conflict/$name"
digest=$(sha256sum < "$work/conflict/$name")
printf '%s  %s\n' "${digest%% *}" "$name" > "$work/conflict/$name.sha256"
reject upload "$work/conflict/$name"
remote "cd '$final' && sha256sum --check -- '$name.sha256'"

backup --destination "$work/integrated" --remote "$endpoint"
mkdir "$work/retrieved"
/usr/bin/rsync -e 'ssh -o BatchMode=yes -o StrictHostKeyChecking=yes' -- \
    "backup-fixture:$final/$name" "backup-fixture:$final/$name.sha256" "$work/retrieved/"
compose down
mv -- "$stack" "$work/original"
"$kit/bin/docker-restore" "$work/retrieved/$name"
restored=$(compose exec -T app /bin/busybox sha256sum /data/payload)
[[ ${restored%% *} == "${payload%% *}" ]]
compose down
printf '%s\n' 'Remote backup, interrupted upload, retry, and restore VM acceptance passed.'
