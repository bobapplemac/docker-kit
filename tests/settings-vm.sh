#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        tests/settings-vm.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Isolated discovery, waiver and backup checks with a real Engine.
# SPDX-License-Identifier: 0BSD
# -----------------------------------------------------------------------------
set -euo pipefail
umask 077
[[ $# == 1 && $1 == --disposable-vm && $EUID == 0 ]] && systemd-detect-virt --vm --quiet || exit 2
cd "$(dirname -- "$0")/.."
kit=$PWD/bin
[[ -z $(docker ps -q) ]] || exit 2
work=$(mktemp -d -p /var/tmp)
root=/srv/kit-settings-proof
host=/etc/docker-kit.yaml
[[ ! -e $root && ! -L $root && -f $host && ! -L $host ]]
cp -p "$host" "$work/host"
mkdir "$root" "$root/hidden" "$root/visible"
trap 'cp -p "$work/host" "$host"; echo "Evidence: $work"' EXIT
printf 'stack_root: %s\ndefaults:\n  lint:\n    waivers:\n      FMT-05: true\n' "$root" >"$host"
for name in hidden visible; do
    cd "$root/$name"
    mkdir .docker-kit
    cat >compose.yaml <<YAML
name: $name

services:
  app:
    image: busybox:1.37
    stop_grace_period: 1s
    command: ["sleep", "3600"]

    network_mode: none
YAML
    docker compose up -d --pull never
done
cd "$root/hidden"
echo 'ignore: true' >.docker-kit/config.yaml
echo 'DEMO=example' >.env
"$kit/docker-kit" lint --host --json >"$work/host.json"
jq -e '(.ignored | length)==1 and .ignored[0].stack=="hidden" and (.ignored[0].containers | length)==1
       and [.stacks[].stack]==["visible"] and all(.unmanaged[]; .project!="hidden")' "$work/host.json"
"$kit/docker-kit" lint --host
"$kit/docker-monitor" status >"$work/status" || :
grep -F 'UP visible/app' "$work/status"
if grep -Fq hidden "$work/status"; then exit 1; fi
printf '{"health":{"expected_stacks":["hidden"]}}\n' >"$work/explicit.json"
"$kit/docker-monitor" status --config "$work/explicit.json" > "$work/explicit"
grep -F 'UP hidden/app' "$work/explicit"
echo 'ignore: true' > "$root/visible/.docker-kit/config.yaml"
"$kit/docker-monitor" updates | grep -F 'No containers matched'
unlink "$root/visible/.docker-kit/config.yaml"
"$kit/docker-kit" show --config -v
"$kit/docker-kit" lint hidden --for backup
python3 -IB "$kit/../tests/vault.py" --disposable-vm "$work/archive" "$root/hidden"
"$kit/docker-backup" hidden --target test
tar -tzf "$work"/archive/stacks/hidden/*.tar.gz >"$work/list"
grep -Fx hidden/.docker-kit/config.yaml "$work/list"
grep -Fx hidden/.env "$work/list"
echo 'Ignored inventory, monitoring, explicit backup and local files passed.'
docker compose down
cd "$root/visible"
docker compose down
cat >> compose.yaml <<'YAML'

    volumes:
      - state:/state

volumes:
  state: {}
YAML
cat >.docker-kit/config.yaml <<'YAML'
lint:
  waivers:
    STOR-01: true
    HEALTH-01: true
    DRIFT-01: true
YAML
python3 -IB "$kit/../tests/vault.py" --disposable-vm "$work/visible" "$root/visible"
docker compose up -d --pull never
for opt in '' --no-waivers; do
    rc=0
    "$kit/docker-kit" lint visible --for backup --json $opt >"$work/report$opt.json" || rc=$?
    [[ $rc == 5 ]]
    jq -e '.readiness.backup=="blocked" and any(.findings[]; .check=="mount-type" and
           (.blocks|index("backup"))!=null and .disposition==(if $disabled then "active" else "waived" end))
           and any(.findings[]; .rule=="HEALTH-01" and .check=="healthcheck" and
               .disposition==(if $disabled then "active" else "waived" end))' \
           --argjson disabled "$([[ -n $opt ]] && echo true || echo false)" "$work/report$opt.json"
done
"$kit/docker-kit" lint visible | tee "$work/blocked"
grep -F 'Use a bind or tmpfs' "$work/blocked"
if "$kit/docker-backup" visible --dry-run --target test; then exit 1; fi
sed -i 's/3600/3601/' compose.yaml
"$kit/docker-kit" lint visible -j | jq -e 'any(.findings[]; .rule=="DRIFT-01" and .disposition=="active")'
docker compose down -v
sed -i 's/state:\/state/.\/missing:\/state/' compose.yaml
"$kit/docker-kit" lint visible -j | jq -e 'any(.findings[]; .check=="bind-available" and .disposition=="active")'
if "$kit/docker-backup" visible --dry-run --target test; then exit 1; fi
printf 'services: [\n' >compose.yaml
if "$kit/docker-monitor" status >"$work/down"; then exit 1; fi
grep -F 'cannot render compose.yaml' "$work/down"
echo 'Waivers did not authorize storage, drift, or missing monitoring evidence.'
