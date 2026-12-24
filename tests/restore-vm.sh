#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        tests/restore-vm.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Recover conflicting images under native overrides and interrupt before publication.
# SPDX-License-Identifier: 0BSD
# -----------------------------------------------------------------------------
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
if [[ $# != 1 || $1 != --disposable-vm || $EUID != 0 ]] || ! systemd-detect-virt --vm --quiet; then
    echo 'Use tests/restore-vm.sh --disposable-vm as root in a dedicated Debian VM.' >&2
    exit 2
fi
name=kit-restore-proof
stack=/opt/$name
tag=$name:deployed
[[ ! -e $stack && ! -L $stack ]]
if docker image inspect "$tag" >/dev/null 2>&1; then exit 1; fi
work=$(mktemp -d -p /mnt)
trap 'echo "Disposable restore fixtures: $work"' EXIT
mkdir -p "$stack/data" "$work/fs/bin"
install -m 755 /usr/bin/busybox "$work/fs/bin/busybox"
tar -C "$work/fs" -cf - . | docker import - "$tag"
expected=$(docker image inspect -f '{{.Id}}' "$tag")
cat >"$stack/compose.yaml" <<'YAML'
name: kit-restore-proof
services:
  web:
    image: placeholder:1
    build: .
    pull_policy: always  # inherited
    command: ["/bin/busybox", "sleep", "3600"]
    stop_grace_period: 1s
    network_mode: none
    volumes: [./data:/data:ro]
YAML
cat >"$stack/compose.override.yaml" <<'YAML'
# Administrator's effective image
services:
  web:
    image: "kit-restore-proof:${CHANNEL}"  # keep
    environment: {CHANNEL: "${CHANNEL}"}
YAML
cat >"$stack/.env" <<'DOTENV'
CHANNEL=${KIT_CHANNEL:-deployed}
DOTENV
printf 'FROM scratch\nCOPY must-not-build /tmp\n' >"$stack/Dockerfile"
printf 'payload\n' >"$stack/data/value"
python3 -IB tests/vault.py --disposable-vm "$work/library" "$stack"
compose() { (cd "$stack"; docker compose "$@"); }
compose up -d --no-build --pull never
bin/docker-backup "$name" --target test
point=("$work"/library/stacks/"$name"/*.json)
sha256sum "$work/library"/{images,stacks/"$name"}/* >"$work/before"
compose down
mv "$stack" "$work/before-stack"
docker image rm "$tag"
docker tag busybox:1.37 "$tag"
other=$(docker image inspect -f '{{.Id}}' "$tag")
[[ $other != "$expected" ]]
bin/docker-restore "${point[0]}" --offline --dry-run >"$work/preview"
grep -F -- '--- compose.override.yaml.original' "$work/preview"
grep -F -- '--- compose.yaml.original' "$work/preview"
[[ ! -e $stack ]]
KIT_CHANNEL=other bin/docker-restore "${point[0]}" --offline --verify --yes | tee "$work/recovery"
grep -F 'Review shell overrides before deployment: KIT_CHANNEL' "$work/recovery"
if grep -F 'up -d' "$work/recovery"; then exit 1; fi
[[ -z $(compose ps -aq) ]]
for f in compose.yaml compose.override.yaml; do cmp "$stack/$f.original" "$work/before-stack/$f"; done
cmp "$stack/.env" "$work/before-stack/.env"
grep -F '# inherited' "$stack/compose.yaml"
grep -F '# keep' "$stack/compose.override.yaml"
[[ $(docker image inspect -f '{{.Id}}' "$tag") == "$other" ]]
compose up -d
[[ $(docker inspect -f '{{.Image}}' "$(compose ps -q web)") == "$expected" ]]
[[ $(compose exec -T web /bin/busybox cat /data/value) == payload ]]
compose down
mv "$stack" "$work/recovered"
echo 'PASS native override, build, conflict, originals and ordinary start'

# Simulate a real signal after loading an image outside the discovery root.
docker image rm "$expected"
python3 -IB - "${point[0]}" "$work/pending" <<'PY'
import os
from pathlib import Path
import signal
import sys
sys.path.insert(0,"lib")
import backup_run,restore,restore_compose
backup_run.signals()
def interrupt(*args):
    os.kill(os.getpid(),signal.SIGTERM)
restore_compose.validate = interrupt
try:
    restore.main([*sys.argv[1:],"--yes","--offline"])
except backup_run.Interrupted as error:
    assert error.code == 143
else:
    raise AssertionError("Interruption was ignored")
pending = Path(sys.argv[2])
assert backup_run.incomplete(pending)
assert not (pending/"compose.yaml").exists()
assert (pending/"compose.yaml.incomplete").is_file()
PY
[[ -z $(docker ps -aq --filter "label=com.docker.compose.project=$name") ]]
bin/docker-cleanup --images --dry-run >"$work/candidates"
if grep -F "$expected" "$work/candidates"; then exit 1; fi
docker image inspect "$expected" >/dev/null
mv "$work/pending" "$stack"
if bin/docker-cleanup --images --dry-run; then exit 1; fi
mv "$stack" "$work/pending"
sha256sum --check "$work/before"
echo 'PASS interruption, withheld deployment, image protection inside and outside the stack root'
