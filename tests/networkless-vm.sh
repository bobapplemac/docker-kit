#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        tests/networkless-vm.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Exercise enforced networking and host-side recovery on a disposable CE guest.
# SPDX-License-Identifier: 0BSD
# -----------------------------------------------------------------------------
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
if [[ $# != 1 || $1 != --disposable-vm || $EUID != 0 ]] || ! systemd-detect-virt --vm --quiet; then
    echo 'Requires an unused Debian 13 VM freshly commissioned with --with-engine --profile networkless.' >&2
    exit 2
fi
kit=/usr/local/bin/docker-kit
policy=docker-kit-networkless
worker=/usr/local/libexec/$policy.py
record=/var/lib/$policy
app=/opt/policy-test
image=busybox:1.37
[[ -f /var/lib/docker-kit/host/complete && ! -e $app && -z ${DOCKER_HOST:-} && -z ${DOCKER_CONTEXT:-} ]]
[[ $(docker context show) == default && -z $(docker ps -aq) ]]
docker image inspect "$image" >/dev/null
cmp lib/networkless.py "$worker"
sha256sum -c "$record/SHA256SUMS"
"$kit" doctor --check
work=$(mktemp -d)
trap 'echo "Disposable evidence in $work"' EXIT
denied() {
    if "$@" >"$work/result" 2>&1; then echo "Expected refusal of $*" >&2; exit 1; fi
    grep -F 'authorization denied by plugin docker-kit-networkless' "$work/result"
}
service() { systemctl show docker.service -p MainPID -p InvocationID; }
start=$(service)
docker network ls --no-trunc >"$work/networks"
docker run --rm --network host "$image" true
docker run --rm --network none "$image" true
denied docker create "$image"
denied docker create --network bridge "$image"
denied docker network create test
denied docker network create --driver macvlan test
mkdir -p "$app/.docker-kit"
cat >"$app/compose.yaml" <<'YAML'
name: policy-test

services:
  policy-test:
    image: busybox:1.37
    build: .
    container_name: policy-test
    command: ["sleep", "600"]
YAML
"$kit" lint policy-test --source --json | jq -e 'all(.findings[]; .rule != "NET-06")'
"$kit" lint policy-test --resolved --json | jq -e '
    .readiness.restore == "blocked" and
    any(.findings[]; .check=="networkless" and .disposition=="active") and
    any(.findings[]; .check=="networkless-build" and .disposition=="active")'
printf 'lint:\n  waivers:\n    NET-06: true\n' > "$app/.docker-kit/config.yaml"
rc=0
"$kit" lint policy-test --for restore --json >"$work/waived" || rc=$?
[[ $rc == 5 ]]
jq -e '.readiness.restore == "blocked" and
    any(.findings[]; .check=="networkless" and .disposition=="waived") and
    any(.findings[]; .check=="networkless-build" and .disposition=="waived")' "$work/waived"
denied docker compose -f "$app/compose.yaml" up -d --no-build --pull never
printf '\n    network_mode: none\n' >> "$app/compose.yaml"
"$kit" lint policy-test --for restore --no-waivers --json | jq -e '
    .readiness.restore == "ready" and any(.findings[]; .check=="networkless-build")'
sed -i 's/^    build: .*$/    build: {context: ., network: none}/' "$app/compose.yaml"
"$kit" lint policy-test --resolved --json | jq -e 'all(.findings[]; .rule != "NET-06")'
docker compose -f "$app/compose.yaml" up -d --no-build --pull never
denied docker create --network container:policy-test "$image"
denied docker network connect host policy-test
witness=$(docker inspect -f '{{.State.Pid}} {{.State.StartedAt}}' policy-test)

# Simulate an authorization outage. Do not issue live Engine writes to diagnose it.
systemctl stop "$policy.socket"
mv "$worker" "$work/worker"
if "$kit" doctor --check; then exit 1; fi
if docker-monitor health >"$work/outage" 2>&1; then exit 1; fi
grep -F 'ALERT  host' "$work/outage"
grep -F '1 down' "$work/outage"
[[ $(service) == "$start" ]]
"$kit" doctor --repair --yes
cmp "$work/worker" "$worker"
denied docker network create still-denied
docker-monitor health 2>&1 | grep -F 'CLEARED  host'
rm "/run/docker/plugins/$policy.sock"
./install.sh --repair-networkless
denied docker network create still-protected

cp -p /etc/docker/daemon.json "$work/saved"
jq 'del(."authorization-plugins")' "$work/saved" >/etc/docker/daemon.json
if systemctl reload docker; then exit 1; fi
denied docker network create unsafe-reload
cp -p "$work/saved" /etc/docker/daemon.json
systemctl reload docker
"$kit" engine release --yes
"$kit" uninstall --purge --yes
[[ ! -e $kit && $(service) == "$start" ]]
sha256sum -c "$record/SHA256SUMS"
[[ $(docker inspect -f '{{.State.Pid}} {{.State.StartedAt}}' policy-test) == "$witness" ]]
denied docker network create retained
docker network ls --no-trunc | diff -u "$work/networks" -
./install.sh --tools-only
"$kit" doctor --json | jq -e '.engine == "unmanaged" and .healthy'
"$kit" engine install --profile networkless --dry-run
[[ ! -f /var/lib/docker-kit/host/identity ]]
"$kit" engine install --profile networkless
[[ $(service) == "$start" ]]
"$kit" doctor --json | jq -e '.engine == "managed" and .healthy'
echo 'Networkless enforcement, independent prerequisites and service recovery passed.'
