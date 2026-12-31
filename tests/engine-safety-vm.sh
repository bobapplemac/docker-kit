#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        tests/engine-safety-vm.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Exercise interruption, package and passive runtime gates on a disposable CE host.
# SPDX-License-Identifier: 0BSD
# -----------------------------------------------------------------------------
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
if [[ $# != 1 || $1 != --disposable-vm || $EUID != 0 ]] || ! systemd-detect-virt --vm --quiet; then
    echo 'Use tests/engine-safety-vm.sh --disposable-vm on a dedicated Debian 13 Docker CE VM.' >&2
    exit 2
fi
kit=/usr/local/bin/docker-kit
host=/var/lib/docker-kit/host
conf=/etc/docker/daemon.json
app=/opt/safety-test
[[ ! -e $kit && ! -e $host && ! -e $app && ! -e $conf && -x /usr/bin/dockerd ]]
python3 -IB -c 'import pexpect'
docker image inspect busybox:1.37 >/dev/null
./install.sh --tools-only
work=$(mktemp -d -p /srv)
trap 'echo "Disposable evidence in $work"' EXIT
reject() {
    local expected=$1
    shift
    if "$@" > "$work/rejected" 2>&1; then
        cat "$work/rejected"; echo "Expected refusal of $*" >&2; exit 1
    fi
    cat "$work/rejected"
    grep -Fq "$expected" "$work/rejected"
}
service() { systemctl show docker.service -p MainPID -p InvocationID; }
live() { docker inspect -f '{{.Id}} {{.State.Running}} {{.State.StartedAt}}' independent; }
reject 'no managed host state' "$kit" engine uninstall --yes
mkdir -p "$work"/{data/sub,alternate,empty}
echo original > "$work/data/value"
echo original > "$work/file"
docker run -d --name independent --restart unless-stopped --network none \
    -v "$work/data:/data" -v "$work/file:/file:ro" -v ordinary:/store busybox:1.37 sleep 3600
before=$(service)
member=$(live)
"$kit" engine install --profile regular --dry-run
unchanged() {
    [[ $(live) == "$member" && $(service) == "$before" && ! -e $host/identity ]]
    [[ $(docker exec independent cat /data/value /file) == $'original\noriginal' ]]
}
mv "$work/data" "$work/original"
mkdir "$work/data"
reject 'Live directory mismatch' "$kit" engine install --profile regular --allow-restart
rmdir "$work/data"
reject 'Required host object missing' "$kit" engine install --profile regular --defer-restart
mv "$work/original" "$work/data"
mv "$work/file" "$work/saved"
echo other > "$work/file"
reject 'Live file mismatch' "$kit" engine install --profile regular --defer-restart
mv "$work/saved" "$work/file"
mount --bind "$work/alternate" "$work/data/sub"
reject 'nested mount' "$kit" engine install --profile regular --allow-restart
umount "$work/data/sub"
pid=$(docker inspect -f '{{.State.Pid}}' independent)
# The arguments belong to the isolated shell.
# shellcheck disable=SC2016
reject 'Unavailable live' unshare -m --propagation private bash -ec \
    'mount --bind "$1" "/proc/$2"; exec "$3" engine install --profile regular --allow-restart' _ "$work/empty" "$pid" "$kit"
unchanged
[[ ! -e $conf ]]
mkdir -p /etc/docker
for config in '{"data-root":"/srv/other"}' '{"features":{"containerd-snapshotter":false}}'; do
    echo "$config" > "$conf"
    reject 'storage' "$kit" engine install --profile regular --defer-restart
    unchanged
    [[ $(cat "$conf") == "$config" && ! -e /srv/other ]]
done
rm "$conf"
mkdir -p /etc/systemd/system/docker.service.d
override=/etc/systemd/system/docker.service.d/98-unsafe-test.conf
printf '[Service]\nEnvironment=DOCKER_DRIVER=overlay2\n' > "$override"
systemctl daemon-reload
reject 'storage overrides' "$kit" engine install --profile regular --allow-restart
rm "$override"
systemctl daemon-reload
unchanged
echo 'PASS live and pending storage changes all refused before adoption, restart or publication'
"$kit" engine install --profile regular --allow-restart
[[ $(service) != "$before" && $(docker exec independent cat /file) == original ]]
before=$(service)
member=$(live)
mv "$work/file" "$work/saved"
echo other > "$work/file"
reject 'Live file mismatch' "$kit" engine repair --allow-restart
reject 'Live file mismatch' "$kit" engine uninstall --yes
mv "$work/saved" "$work/file"
ctr namespaces create foreign-test
reject 'namespaces outside Docker' "$kit" engine uninstall --yes
ctr namespaces remove foreign-test
cp -p "$host/packages.json" "$work/grant"
printf '{}\n' > "$host/packages.json"
reject 'Package grant' "$kit" engine uninstall --yes
cp -p "$work/grant" "$host/packages.json"
mkdir -p "$work/dependency/DEBIAN"
chmod 0755 "$work/dependency/DEBIAN"
cat > "$work/dependency/DEBIAN/control" <<'END'
Package: kit-test-extra
Version: 1.0
Architecture: all
Depends: docker-ce
Maintainer: Lab <lab@example.invalid>
Description: Empty reverse dependency for testing authorization
END
dpkg-deb --build "$work/dependency" "$work/extra.deb"
python3 -IB - "$kit" "$work/extra.deb" <<'PY'
import pexpect, subprocess, sys
p = pexpect.spawn(sys.argv[1], ["engine", "uninstall"], encoding="utf-8", timeout=90)
p.logfile_read = sys.stdout
p.expect_exact("Type uninstall to remove Docker Engine: ")
subprocess.run(["dpkg", "-i", sys.argv[2]], check=True)
p.sendline("uninstall")
p.expect_exact("APT actions differ from the authorization")
p.expect(pexpect.EOF)
p.close()
assert p.exitstatus == 1
PY
[[ $(dpkg-query -W -f='${db:Status-Status}' kit-test-extra) == installed ]]
[[ $(service) == "$before" && $(live) == "$member" ]]
dpkg -r kit-test-extra
"$kit" engine uninstall --dry-run
echo 'PASS actual APT change rejected, both packages and running service preserved'

mkdir -p "$app/data"
cat > "$app/compose.yaml" <<'END'
name: safety-test

services:
  safety-test:
    image: busybox:1.37
    container_name: safety-test
    hostname: safety-test
    restart: unless-stopped
    stop_grace_period: 1s
    command: ["sleep", "3600"]

    network_mode: none

    volumes:
      - ./data:/data
END
python3 -IB tests/vault.py --disposable-vm "$work/library" "$app"
docker compose -f "$app/compose.yaml" up -d
docker-backup safety-test --target test
point=$(find "$work/library/stacks" -name 'safety-test-*.json' -type f -print -quit)
[[ -s $point ]]
docker-monitor health
systemctl stop docker.service docker.socket
systemctl start docker.socket
off=$(service)
passive() {
    systemctl is-active --quiet docker.socket
    [[ $(service) == "$off" && $(systemctl show docker.service -p MainPID --value) == 0 ]]
}
passive
"$kit" show safety-test --plain --no-runtime > "$work/static"
"$kit" show safety-test --plain > "$work/automatic"
cmp "$work/static" "$work/automatic"
"$kit" lint safety-test --source
reject 'Cannot read local containers' "$kit" lint safety-test
reject 'Cannot read local containers' "$kit" lint safety-test --runtime
"$kit" setup safety-test --check
"$kit" engine install --dry-run
"$kit" engine repair --dry-run
reject 'No live storage evidence' "$kit" engine repair --allow-restart
reject 'Docker' "$kit" engine uninstall --yes
reject 'Docker' "$kit" doctor
reject 'Docker' docker-backup safety-test --target test --dry-run
reject 'Docker' docker-restore "$point" /opt/restore-test --offline --dry-run
reject 'Docker' docker-cleanup --images --dry-run
reject 'Docker' docker-monitor updates
reject 'Docker inventory unavailable' docker-monitor status
[[ $(grep -c '^DOWN ' "$work/rejected") == 1 ]]
[[ ! -e /var/lib/docker-kit/monitor/engine-unavailable ]]
scheduled() { env -i HOME=/root LOGNAME=root PATH=/usr/local/bin:/usr/bin:/bin docker-monitor health; }
reject 'ALERT  host' scheduled
reject 'Docker inventory unavailable' scheduled
if grep -E 'ALERT|missing expected|safety-test/.*[Dd]own' "$work/rejected"; then exit 1; fi
passive
systemctl start docker.service
scheduled 2>&1 | tee "$work/recovered"
grep -F 'CLEARED  host' "$work/recovered"
scheduled
[[ ! -e /var/lib/docker-kit/monitor/engine-unavailable ]]
echo 'PASS stopped Engine and armed socket, one host outage and one recovery'
