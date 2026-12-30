#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        tests/drift-vm.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Verify removed overrides and advisory backup drift using real Docker defaults.
# SPDX-License-Identifier: 0BSD
# -----------------------------------------------------------------------------
set -euo pipefail
umask 077
cd "$(dirname -- "${BASH_SOURCE[0]}")/.."
[[ $# == 1 && $1 == --disposable-vm && $EUID == 0 ]] && systemd-detect-virt --vm --quiet || exit 2
kit=$PWD/bin
stack=/opt/kit-drift-test
[[ ! -e $stack && ! -L $stack ]]
work=$(mktemp -d -p /var/tmp)
mkdir "$stack"
cd "$stack"
python3 -IB "$kit/../tests/vault.py" --disposable-vm "$work/vault" "$stack"
backup=("$kit/docker-backup" kit-drift-test --target test)
lint=("$kit/docker-kit" lint . --for backup)
for key in command entrypoint; do
    cat >compose.yaml <<YAML
name: kit-drift-test

services:
  app:
    image: busybox:1.37
    stop_grace_period: 1s
    $key: ["sleep", "3600"]

    network_mode: none
YAML
    docker compose up -d --pull never
    id=$(docker compose ps -q app)
    started=$(docker inspect -f '{{.State.StartedAt}}' "$id")
    "${lint[@]}" --json | jq -e '.readiness.backup == "ready" and .runtime.differenceCount == 0'
    sed -i "/^    $key:/d" compose.yaml
    echo "Removed $key"
    "$kit/docker-kit" show -v >"$work/saved" 2>"$work/drift"
    cmp compose.yaml "$work/saved"
    grep -F 'Running deployment differs' "$work/drift"
    grep -F "app · $key ·" "$work/drift"
    "$kit/docker-kit" show --no-runtime >"$work/offline" 2>"$work/no-drift"
    cmp "$work/saved" "$work/offline"
    if grep -Eq 'Running deployment|3600' "$work/no-drift" || grep -Fq 3600 "$work/drift"; then exit 1; fi
    rc=0
    "${lint[@]}" --strict --json > "$work/report" || rc=$?
    [[ $rc == 4 ]]
    # Removing the entrypoint also restores BusyBox's previously suppressed CMD.
    jq -e --arg key "$key" '.runtime.changes == (if $key == "command" then ["command"]
        else ["command", "entrypoint"] end) and .readiness.backup == "ready"
        and .exitCode == 4 and .runtime.differenceCount == (.runtime.changes | length)' "$work/report"
    if grep -Fq '"3600"' "$work/report"; then exit 1; fi
    "${lint[@]}"
    "${backup[@]}" --dry-run </dev/null
    [[ $(docker inspect -f '{{.State.StartedAt}}' "$id") == "$started" ]]
    "${backup[@]}" </dev/null 2>&1 | tee "$work/backup"
    grep -F 'Configuration drift' "$work/backup"
    jq -e '.compose.drift' "$work/vault/stacks/kit-drift-test/"*.json
    if grep -Fq '"3600"' "$work/vault/stacks/kit-drift-test/"*.json; then exit 1; fi
    [[ $(docker compose ps -q app) == "$id" && $(docker inspect -f '{{.State.StartedAt}}' "$id") != "$started" ]]
    docker compose down
done
mv "$stack" "$work/recipe"
echo 'Removed command and entrypoint warned unattended. Backup preserved running IDs.'
python3 -IB "$kit/../tests/image_vm.py" --disposable-vm
