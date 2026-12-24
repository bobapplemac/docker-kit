#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        tests/backup-remote-vm.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Verify interrupted SSH publication and portable recovery across two VMs.
# SPDX-License-Identifier: 0BSD
# -----------------------------------------------------------------------------
set -euo pipefail
umask 077
export LC_ALL=C
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

[[ $# == 2 && $1 == --disposable-vms && $EUID == 0 && $2 =~ ^[a-z0-9-]+$ ]] &&
    systemd-detect-virt --vm --quiet || exit 2
[[ $(hostname -s) =~ ^(dk-remote-sender|dkit[0-9]+-1)$ ]] || exit 2
alias=$2
remote() {
    ssh -nT -o BatchMode=yes -o StrictHostKeyChecking=yes -o UpdateHostKeys=no "$alias" "$@"
}
# shellcheck disable=SC2016 # Check identity on the receiving guest.
remote 'systemd-detect-virt --vm --quiet && test "$(id -u)" -ne 0'
[[ $(remote 'hostname -s') =~ ^(dk-remote-receiver|dkit[0-9]+-2)$ ]] || exit 2
# shellcheck disable=SC2016 # Expand the remote home directory.
vault=$(remote 'mktemp -d "$HOME/fixture-XXXXXXXX"')
[[ $vault =~ ^/home/[A-Za-z0-9_-]+/fixture-[A-Za-z0-9]{8}$ ]]
work=$(mktemp -d -p /var/tmp)
name=docker-kit-remote-proof
stack=/opt/$name
[[ ! -e $stack && ! -L $stack ]]
mkdir -p "$stack"/{data,.docker-kit}
python3 -IB tests/vault.py --disposable-vm "$work/repository"
python3 -IB - "$alias" "$vault" <<'PY'
import sys
sys.path.insert(0,"lib")
from repository import Repository, lock

with lock("setup"):
    dest = Repository(dict(ssh=sys.argv[1],path=sys.argv[2]))
    initial = dest.describe()
    assert initial["contents"]=="empty"
    dest.initialize(initial)
PY
cat >"$stack/compose.yaml" <<YAML
name: $name
services:
  writer:
    image: busybox:1.37
    command: ["sleep", "86400"]
    stop_grace_period: 1s
    network_mode: none
    volumes: [./data:/data]
YAML
cat >"$stack/.docker-kit/config.yaml" <<YAML
backup:
  targets: [local, remote]
  destinations:
    local: {path: "$work/repository"}
    remote: {path: "$vault", ssh: "$alias"}
YAML
compose() { docker compose -f "$stack/compose.yaml" "$@"; }
backup=("$PWD/bin/docker-backup")
dd if=/dev/urandom of="$stack/data/payload" bs=1M count=12 status=none
compose up -d --pull never
id=$(compose ps -q writer)
started() { docker inspect -f '{{.State.Status}} {{.State.StartedAt}}' "$id"; }
before=$(started)
snapshot() { remote "find '$vault' -printf '%P %T@ %m %s\n' | sort"; }
tree=$(snapshot)
"${backup[@]}" "$name" --dry-run
[[ $(started) == "$before" && $(snapshot) == "$tree" ]]
echo 'PASS dry run preserved the original container and both destination directories'

# Kill only the one OpenSSH process created by this test, after it has sent a prefix.
python3 -IB - "$name" "$id" <<'PY'
from contextlib import contextmanager
import os
from pathlib import Path
import signal
import subprocess
import sys
from unittest.mock import patch

sys.path.insert(0,"lib")
import backup
import repository

channel = repository.channel
interrupted = []

@contextmanager
def fault(host, request, timeout):
    with channel(host, request, timeout) as proc:
        if request["op"]=="publish" and request["name"].startswith("stacks/"):
            assert subprocess.check_output(["docker","inspect","-f","{{.State.Running}}",sys.argv[2]]).strip()==b"true"
            current = Path(f"/proc/{proc.pid}/task/{proc.pid}/children")
            proc.stdin.write(b"x"*(2<<20))
            proc.stdin.flush()
            child, = current.read_text().split()
            assert Path(f"/proc/{child}/exe").resolve()==Path("/usr/bin/ssh")
            os.kill(int(child), signal.SIGTERM)
            interrupted.append(child)
            proc.wait(timeout=15)
        yield proc

with patch.object(repository,"channel",fault):
    code = backup.main([sys.argv[1]])
assert code==3 and len(interrupted)==1, (code, interrupted)
PY
[[ $(started) == 'running '* && $(started) != "$before" ]]
find "$work/repository/stacks" -name '*.json' | grep -F "$name"
remote "test -z \"\$(find '$vault/stacks' -type f -print -quit)\""
echo 'PASS actual SSH disconnect after recovery, local success, exit 3, no remote pair'
"${backup[@]}" "$name"
"${backup[@]}" verify "$name"
"${backup[@]}" list "$name" --target remote --json > "$work/inventory"
location=$(jq -er '.destinations[0].records | if length==1 then .[0].manifest else error("coverage") end' "$work/inventory")
local_file="$work/repository/stacks/$name/${location##*/}"
remote "cat '${location#*:}'" >"$work/remote.json"
jq -se '.[0].archive == .[1].archive and .[0].services == .[1].services' "$local_file" "$work/remote.json"
inventory_before=$(snapshot)
"${backup[@]}" verify "$location" --dry-run -v
[[ $(snapshot) == "$inventory_before" ]]
"${backup[@]}" protect "$location"
"${backup[@]}" note "$location" 'Remote test point'
if "${backup[@]}" delete "$location" --yes; then exit 1; fi
"${backup[@]}" verify "$location"
remote "cat '${location#*:}'" | jq -e '.protected and .note=="Remote test point"'
jq -e '(.protected|not) and .note==""' "$local_file"
echo 'PASS SSH preview, protected delete refusal, note and point verification, local unchanged'
compose down
mv "$stack" "$work/original"
bin/docker-restore "$location" --dry-run --verify --offline
[[ ! -e $stack ]]
bin/docker-restore "$location" --offline --yes
cmp "$stack/data/payload" "$work/original/data/payload"
[[ -z $(compose ps -aq) ]]
"${backup[@]}" unprotect "$location"
"${backup[@]}" delete "$location" --yes </dev/null
remote "test ! -e '${location#*:}' && test -n \"\$(find '$vault/images' -name '*.json' -print -quit)\""
[[ -s $local_file && -s ${local_file%.json}.tar.gz ]]
echo 'PASS remote point removed, shared image and local pair retained'
mv "$stack" "$work/restored"
echo 'PASS independent fresh backup, verified identical archive, SSH restore and no automatic start'
