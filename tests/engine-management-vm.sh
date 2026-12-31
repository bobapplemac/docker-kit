#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        tests/engine-management-vm.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Exercise independent grants and activation on a disposable official CE guest.
# SPDX-License-Identifier: 0BSD
# -----------------------------------------------------------------------------
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
if [[ $# != 1 || $1 != --disposable-vm || $EUID != 0 ]] || ! systemd-detect-virt --vm --quiet; then
    echo 'Requires an unused Debian 13 VM with Docker CE and busybox:1.37.' >&2
    exit 2
fi
kit=/usr/local/bin/docker-kit
host=/var/lib/docker-kit/host
receipt=/var/lib/docker-kit/network.json
config=/etc/docker-kit.yaml
daemon=/etc/docker/daemon.json
[[ ! -e $kit && ! -e /var/lib/docker-kit && ! -e $config && ! -e $daemon && -x /usr/bin/dockerd ]]
[[ -z $(docker ps -aq) && -z $(docker network ls -q --filter name=^docker-internal$) ]]
docker image inspect busybox:1.37 >/dev/null
reject() {
    if "$@" </dev/null; then echo "Expected refusal of $*" >&2; exit 1; fi
}
service() { systemctl show docker.service -p InvocationID --value; }
network() { docker network inspect -f '{{.Id}}' docker-internal; }
report() {
    "$kit" doctor --json | jq -ce --arg engine "$1" --arg network "$2" \
        'select(.schema=="docker-kit.doctor/2" and .healthy and .engine==$engine and .network==$network)'
}

before=$(service)
./install.sh --tools-only
report unmanaged independent
mkdir /srv/Stacks
printf '# Managed by the administrator\nstack_root: /srv/Stacks\n' > "$config"
# Occupy the preferred subnet even without a prefix route, and exclude a second range.
ip link add reviewed0 type dummy
ip address add 172.23.10.33/24 dev reviewed0 noprefixroute
ip route add blackhole 172.16.0.0/24 table 123
"$kit" engine network
grep -Fx '# Managed by the administrator' "$config"
grep -Fx '  subnet: 172.16.1.0/24' "$config"
first=$(network)
report unmanaged managed
docker network rm docker-internal
ip route add blackhole 172.16.1.0/24
reject "$kit" engine network
reject "$kit" doctor --check
ip route del blackhole 172.16.1.0/24
ip link del reviewed0
ip route del blackhole 172.16.0.0/24 table 123
"$kit" engine network
[[ $(network) != "$first" && $(jq -r .subnet "$receipt") == 172.16.1.0/24 ]]
docker network rm docker-internal
docker network create --subnet 172.16.1.0/24 docker-internal
second=$(network)
docker create --network docker-internal --name awaiting busybox:1.37 true
reject "$kit" engine network
reject "$kit" engine network --adopt-network "$first"
"$kit" engine network --dry-run | grep -F "'awaiting' (created)"
"$kit" engine network --adopt-network "$second"
[[ $(service) == "$before" && $(jq -r .id "$receipt") == "$second" ]]
echo 'PASS network-only management, allocation, persistence, conflicts and changed identity'

printf '{"debug":false,"log-opts":{"max-size":"10m","max-file":"3"}}\n' > "$daemon"
chgrp daemon "$daemon"
chmod 0640 "$daemon"
docker run -d --name file-reader --network none --volume "$daemon:/settings:ro" busybox:1.37 sleep 300
reject "$kit" engine install --profile regular --defer-restart
[[ ! -e $host/identity && $(service) == "$before" ]]
docker rm -f file-reader
reject "$kit" engine install --profile regular
"$kit" engine install --profile regular --defer-restart
[[ -f $host/restart-from && $(service) == "$before" && $(stat -c %a:%G "$daemon") == 640:daemon ]]
reject "$kit" engine release --yes
reject "$kit" uninstall --purge --yes --confirm-stack-root /srv/Stacks
reject "$kit" doctor --check
reject "$kit" engine repair
"$kit" engine repair --allow-restart
jq -e '.debug==false and ."log-opts"=={"max-size":"20m","max-file":"5"}' "$daemon"
[[ $(service) != "$before" && ! -e $host/restart-from ]]
report managed managed
before=$(service)
"$kit" engine network --release --yes
report managed independent
"$kit" engine release --yes
reject "$kit" engine repair --allow-restart
reject "$kit" engine uninstall --yes
report unmanaged independent
settings=$(stat -c '%i:%Y:%s' "$daemon")
"$kit" engine install --profile regular
[[ $(stat -c '%i:%Y:%s' "$daemon") == "$settings" ]]
"$kit" engine network --adopt-network "$second"
"$kit" engine release --yes
report unmanaged managed
"$kit" engine install --profile regular
"$kit" uninstall --yes
[[ -e $receipt && -e $host/identity && -e $config ]]
./install.sh --tools-only
report managed managed
reject "$kit" uninstall --yes --purge
reject "$kit" uninstall --yes --purge --confirm-stack-root /srv/stacks
[[ -e $receipt && -e $host/identity && -e $config ]]
printf '/srv/Stacks\nuninstall\n' | script -qec 'docker-kit uninstall --purge' /dev/null
[[ ! -e $receipt && ! -e $host/identity && ! -e $host/packages.json && ! -e $config && ! -e $kit ]]
[[ $(network) == "$second" && $(service) == "$before" && $(stat -c '%i:%Y:%s' "$daemon") == "$settings" ]]
docker start -a awaiting
echo 'PASS four management combinations, release, conforming reentry, deferred activation and reviewed purge'
