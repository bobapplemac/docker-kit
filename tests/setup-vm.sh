#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        tests/setup-vm.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Real setup boundaries, canary loss and guarded cold recovery.
# SPDX-License-Identifier: 0BSD
# -----------------------------------------------------------------------------
set -euo pipefail
umask 077
[[ $# == 1 && $1 == --disposable-vm && $EUID == 0 ]] && systemd-detect-virt --vm --quiet || exit 2
cd "$(dirname -- "$0")/.."
kit=$PWD/bin
name="kit-setup-proof"
stack=/opt/$name
[[ ! -e $stack && ! -L $stack ]]
store=$(mktemp -d /mnt/kit-proof-XXXXXX)
work=$(mktemp -d -p /var/tmp)
mkdir -p "$stack/seed" "$work/archive" "$stack/tree/nested" "$work/bind"
cd "$stack"
cleanup() {
    if [[ -f compose.yaml ]]; then docker compose down -t 2 >/dev/null 2>&1 || :; fi
    for path in "$stack/tree/nested" "$store/nested" "$store"; do
        if mountpoint -q "$path"; then umount "$path"; fi
    done
    echo 'Dispose of this guest after the test.'
}
trap cleanup EXIT
run() { "$kit/docker-kit" setup . "$@"; }
backup=("$kit/docker-backup" "$name" --target test)
reject() {
    if "$@" </dev/null; then echo "Unexpected success of $1" >&2; exit 1; fi
}
echo 'seeded by Git' >seed/config
echo "STORE=$store" >.env
cat >compose.yaml <<'YAML'
name: kit-setup-proof

x-docker-kit:
  environment:
    STORE: {required: true}
  directories:
    ./seed: {file_mode: "0640"}
    ./tree: {file_mode: "0644"}
    ./data: {symlink: "${STORE}", require_mount: true, canary: .online}
  files:
    ./seed/new: {mode: "0600"}

services:
  app:
    image: busybox:1.37
    stop_grace_period: 4s
    command: ["sh", "-c", "trap 'if test -f /data/drop; then mv /data/.online /data/old; fi; exit 0' TERM; touch /data/started; while :; do sleep 0.1; done"]

    network_mode: none

    volumes:
      - ./data:/data
      - type: bind
        source: ./data/.online
        target: /run/online
        read_only: true
        bind: {create_host_path: false}
YAML
reject run --check
[[ ! -e .docker-kit && ! -e seed/new && ! -L data ]]
mount --bind "$work/bind" tree/nested
echo untouched >tree/nested/keep
reject run --yes
[[ ! -L data && ! -e $store/.online && $(stat -c%a tree/nested/keep) == 600 ]]
[[ $(stat -c%a seed/config) == 640 && $(cat seed/config) == 'seeded by Git' && -f seed/new ]]
echo 'PASS partial completion, missing mount and same-filesystem recursive boundary'
umount tree/nested
mount -t tmpfs -o size=12m tmpfs "$store"
mkdir "$store/nested"
mount --bind "$work/bind" "$store/nested"
mkdir -p .docker-kit
echo 'directories: {./data: {file_mode: "0644"}}' >.docker-kit/config.yaml
reject run --yes
[[ ! -e $store/.online && $(stat -c%a "$store/nested/keep") == 600 ]]
umount "$store/nested"
run --yes
run --check
[[ -L data && -f data/.online && ! -e data/started ]]
[[ -z $(docker compose ps -aq) ]]
echo 'PASS nested mount refusal, establishment, no deploy'
mv data/.online data/old
run --reset --yes
reject run --yes
[[ ! -e data/.online ]]
reject docker compose up --pull never -d
[[ ! -e data/.online && ! -e data/started ]]
echo 'PASS established marker loss across reset and native initial creation refusal'
mv data/old data/.online
run --yes
docker compose up -d --pull never
id=$(docker compose ps -q app)
for _ in {1..30}; do [[ ! -e data/started ]] || break; sleep .2; done
[[ -f data/started ]]
python3 -IB "$kit/../tests/vault.py" --disposable-vm "$work/archive" "$stack"
"${backup[@]}"
tar -tzf "$work"/archive/stacks/"$name"/*.tar.gz >"$work/files"
for local in .docker-kit/config.yaml .docker-kit/state.json .env; do
    grep -Fx "$name/$local" "$work/files"
done
if grep -F "/data/started" "$work/files"; then exit 1; fi
echo 'PASS cold backup includes private files and excludes linked dataset'
mv data/.online data/old
printf 'lint: {waivers: {SET-06: true, HEALTH-01: true}}\n' >>.docker-kit/config.yaml
reject "${backup[@]}"
[[ $(docker inspect -f '{{.State.Running}}' "$id") == true ]]
for mode in '' --no-waivers; do
    status=0
    "$kit/docker-kit" lint --for backup -j $mode >"$work/inspection" || status=$?
    [[ $status == 5 ]]
    jq -e '.readiness.backup=="blocked" and .readiness.monitor=="blocked" and
           .readiness.setup=="attention_required" and any(.prerequisites[]; .check=="declared-storage" and .status=="fail")' \
        "$work/inspection"
done
docker stop "$id"
reject docker start "$id"
[[ ! -e data/.online ]]
echo 'PASS native restart refuses absent file. Waivers cannot authorize missing storage.'
mv data/old data/.online
docker start "$id"
touch data/drop
sleep .5
started=$(docker inspect -f '{{.State.StartedAt}}' "$id")
reject "${backup[@]}"
[[ ! -f data/.online && -f data/old ]]
[[ $(docker inspect -f '{{.State.Running}}' "$id") == false ]]
[[ $(docker inspect -f '{{.State.StartedAt}}' "$id") == "$started" ]]
echo 'PASS canary lost during shutdown prevents guarded recovery'
docker compose down
mv data/drop data/previous-trigger
mv data/started data/previous-start
cd "$work"
mv "$stack" original
restore=("$kit/docker-restore" "$work"/archive/stacks/"$name"/*.json --offline)
reject "${restore[@]}"
[[ ! -e $stack && ! -e $store/started ]]
"${restore[@]}" --yes
[[ -L $stack/data && ! -e $store/started && ! -e $store/.online ]]
reject "$kit/docker-kit" setup "$stack" --check
mv "$stack" stopped
mv "$store/old" "$store/.online"
"${restore[@]}" --yes
cd "$stack"
[[ -z $(docker compose ps -aq) && ! -e data/started ]]
docker compose up -d --pull never --no-build
for _ in {1..30}; do [[ ! -e data/started ]] || break; sleep .2; done
[[ -f data/started && -n $(docker compose ps -q app) ]]
cmp .docker-kit/state.json "$work/stopped/.docker-kit/state.json"
run --check
echo 'PASS restore never starts services, retains canary history and verifies the published link'
docker compose down
umount "$store"
reject run --yes
[[ ! -e $store/.online && ! -e $store/started ]]
echo 'PASS no fallback writes after unmount'
