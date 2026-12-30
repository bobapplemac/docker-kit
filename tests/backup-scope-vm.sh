#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        tests/backup-scope-vm.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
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
[[ ! -e $stack && ! -L $stack ]]
work=$(mktemp -d)
mkdir -p "$stack"/{data,.docker-kit,"mount here",store} "$work"/{external,other,vault}
mount --bind "$work/external" "$stack/store"
trap 'printf "Review isolated fixtures at %s and %s\\n" "$work" "$stack"' EXIT
python3 -I -B tests/vault.py --disposable-vm "$work/vault"
cat >"$stack/.docker-kit/config.yaml" <<EOF
backup:
  max_size: 1M
  targets: [fixture]
  destinations:
    fixture: {path: "$work/vault", min_free_space: 0}
    missing: {path: "$work/unavailable"}
directories:
  ./store: {require_mount: true, canary: .online, backup: mountpoint}
EOF
touch "$stack/store/.online"
cat >"$stack/compose.yaml" <<'YAML'
name: kit-scope-proof
services:
  app:
    image: busybox:1.37
    command: ["sleep", "86400"]
    stop_grace_period: 1s
    network_mode: none
    volumes: ["./data:/data", "./store:/store"]
YAML
compose() { docker compose -f "$stack/compose.yaml" "$@"; }
compose up -d
id=$(compose ps -q app)
state() { docker inspect -f '{{.State.Status}} {{.State.StartedAt}}' "$id"; }
initial=$(state)
run=("$backup" "$stack")
reject() {
    local rc=0
    "${run[@]}" "$@" </dev/null >"$work/log" 2>&1 || rc=$?
    [[ $rc == 5 ]] || { cat "$work/log"; exit 1; }
    [[ $(state) == "$initial" ]]
}
mkdir -p "$stack/data/media"
truncate -s 6G "$stack/data/media/video"
reject
grep -F '6.00GiB' "$work/log" | grep -F 'data/media'
rm "$stack/data/media/video"
truncate -s 2M "$stack/data/covered"
ln "$stack/data/covered" "$stack/hard"
reject --max-size 1M
reject --target missing --max-size 3M
sed -i 's/min_free_space: 0/min_free_space: 100%/' "$stack/.docker-kit/config.yaml"
reject --max-size 3M
sed -i 's/min_free_space: 100%/min_free_space: 0/' "$stack/.docker-kit/config.yaml"
tree() { find "$work/vault" "$stack" -printf '%p %T@ %m %s\n' | sort; }
before=$(tree)
"${run[@]}" --max-size 3M --dry-run
[[ $(tree) == "$before" && $(state) == "$initial" ]]
printf -v cmd '%q ' "${run[@]}"
if printf 'n\n' | script -qec "$cmd" /dev/null >"$work/decline"; then exit 1; fi
grep 'Allow up to 2.10MiB' "$work/decline"
[[ $(state) == "$initial" ]]
printf 'y\n' | script -qec "$cmd" /dev/null >"$work/approve"
[[ $(state) != "$initial" && $(state) == 'running '* ]]
echo "PASS sparse size, hardlinks, dry run, reserve, bounded and interactive authorization"
KIT_VM_TESTS=1 python3 -B -m unittest discover -s tests -p test_stack_archive.py -v
python3 -B -I tests/recovery_vm.py --disposable-vm "$work"
compose down -t 1
umount "$stack/store"
mv "$stack" "$work/checked"
echo "PASS archive scope and lifecycle"
python3 -IB tests/live_vm.py --disposable-vm
