#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        tests/validate-vm.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Revision:    r1
# Modified:    2026-12-14
# Description: Verify Compose validation and deployed inventory on Debian.
# SPDX-License-Identifier: 0BSD
# -----------------------------------------------------------------------------
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
if [[ $# != 1 || $1 != --disposable-vm || $EUID != 0 ]] || ! systemd-detect-virt --vm --quiet; then
    printf 'Usage on a disposable Debian VM: sudo tests/validate-vm.sh --disposable-vm\n' >&2
    exit 2
fi

kit=$PWD/bin/docker-kit
backup=$PWD/bin/docker-backup
stack=/opt/kit-validator-test
undeployed=/opt/kit-validator-undeployed
image=busybox:1.37
[[ ! -e $stack && ! -e $undeployed ]]
work=$(mktemp -d)
cleanup() {
    if [[ -f $stack/compose.yaml ]]; then docker compose -f "$stack/compose.yaml" down >/dev/null 2>&1 || :; fi
    docker rm -f kit-validate-legacy kit-validate-standalone kit-validate-outsider >/dev/null 2>&1 || :
    docker volume rm kit-validate-test-volume >/dev/null 2>&1 || :
    rm -rf -- "$stack" "$undeployed" "$work"
}
trap cleanup EXIT
mkdir -p "$stack/data" "$undeployed"
cat > "$stack/compose.yaml" <<'COMPOSE'
name: kit-validator-test
services:
  probe:
    image: busybox:1.37
    command: ["sleep", "3600"]
    stop_grace_period: 1s
    network_mode: none
    volumes:
      - ./data:/data
    configs:
      - local-config
    secrets:
      - source: local-secret
        target: renamed-secret
configs:
  local-config:
    file: ./config.txt
secrets:
  local-secret:
    file: ./secret.txt
COMPOSE
printf 'configuration\n' > "$stack/config.txt"
printf 'disposable fixture\n' > "$stack/secret.txt"
cat > "$undeployed/compose.yaml" <<'COMPOSE'
services:
  probe:
    image: busybox:1.37
    network_mode: none
COMPOSE
fail_validation() {
    local rc=0
    "$kit" validate "$@" --format json > "$work/report" || rc=$?
    [[ $rc == 1 ]]
    jq -e '.status == "FAIL"' "$work/report" > /dev/null
}

cp -- "$stack/compose.yaml" "$stack/config.txt" "$stack/secret.txt" "$work/"
mkdir "$work/data"
"$kit" validate "$work/compose.yaml" --project "${stack##*/}" --format json |
    jq -e '.status == "PASS" and .version == 1' >/dev/null
rmdir "$work/data"
ln -s /etc "$work/data"
"$kit" validate "$work/compose.yaml" --project "${stack##*/}" --format json |
    jq -e '.status == "WARN" and any(.findings[]; .rule == "STORE-004")' >/dev/null
cat > "$work/external.yaml" <<COMPOSE
name: kit-validator-test
services:
  probe:
    image: busybox:1.37
    env_file: /etc/hostname
    networks: [shared]
networks:
  shared:
    name: docker-internal
    external: true
COMPOSE
fail_validation "$work/external.yaml" --project "${stack##*/}"
jq -e 'any(.findings[]; .rule == "STORE-002" and .path == "/etc/hostname") and
    any(.findings[]; .rule == "NET-002" and .service == "probe")' "$work/report" >/dev/null
printf 'FIXTURE=local\n' > "$work/outside.env"
sed -i "/image: busybox/a\    env_file: $work/outside.env" "$stack/compose.yaml"
if "$backup" "${stack##*/}" --dry-run > "$work/backup" 2>&1; then exit 1; fi
grep -Fq 'inputs must be under the stack' "$work/backup"
cp -- "$work/compose.yaml" "$stack/compose.yaml"

docker pull "$image" >/dev/null
docker compose -f "$stack/compose.yaml" up -d
container=$(docker compose -f "$stack/compose.yaml" ps --quiet)
"$kit" validate --host "${stack##*/}" --format json | jq -e '.status == "PASS"' >/dev/null
[[ $(docker inspect -f '{{.State.Running}}' "$container") == true ]]
docker compose -f "$stack/compose.yaml" stop
"$kit" validate --host "${stack##*/}" --format json | jq -e '.status == "PASS"' >/dev/null
[[ $(docker inspect -f '{{.State.Status}}' "$container") == exited ]]

mv -- "$stack/data" "$stack/other"
mkdir "$stack/data"
sed -i 's|./data:/data|./other:/data|' "$stack/compose.yaml"
fail_validation --host "${stack##*/}"
jq -e 'any(.findings[]; .rule == "STORE-002" and .path == "/data")' "$work/report" >/dev/null
if "$backup" "${stack##*/}" --dry-run > "$work/backup" 2>&1; then exit 1; fi
grep -Fq 'Deployed containers differ from Compose' "$work/backup"

docker create --name kit-validate-legacy \
    --label com.docker.compose.project=kit-validator-test \
    --label com.docker.compose.service=probe \
    --label com.docker.compose.project.working_dir="$stack" \
    --label com.docker.compose.project.config_files="$stack/compose.yaml" \
    --mount type=volume,src=kit-validate-test-volume,dst=/persist \
    --mount "type=bind,src=$stack/data,dst=/extra" "$image" true >/dev/null
docker create --name kit-validate-standalone "$image" true >/dev/null
docker create --name kit-validate-outsider \
    --label com.docker.compose.project=kit-validator-outsider \
    --label com.docker.compose.project.working_dir=/srv/kit-validator-outsider \
    --label com.docker.compose.project.config_files=/srv/kit-validator-outsider/compose.yml \
    "$image" true >/dev/null
fail_validation --host
jq -e 'any(.findings[]; .rule == "STORE-001" and .path == "/persist") and
    any(.findings[]; .rule == "STORE-002" and .path == "/extra") and
    any(.findings[]; .rule == "STACK-001" and .path == "/srv/kit-validator-outsider/compose.yml") and
    any(.findings[]; .status == "PASS" and .stack == "kit-validator-undeployed") and
    any(.findings[]; .status == "WARN" and (.message | contains("kit-validate-standalone")))' "$work/report" >/dev/null
docker rm kit-validate-legacy >/dev/null

rm -r -- "$stack/other"
fail_validation --host "${stack##*/}"
jq -e 'any(.findings[]; .status == "FAIL" and .rule == "STORE-004")' "$work/report" >/dev/null

cat > "$stack/compose.yaml" <<'COMPOSE'
name: kit-validator-test
services:
  probe:
    image: busybox:1.37
    network_mode: none
    volumes:
      - persistent:/persist
volumes:
  persistent: {}
COMPOSE
fail_validation --host "${stack##*/}"
jq -e 'any(.findings[]; .status == "FAIL" and .rule == "STORE-001" and .service == "probe")' "$work/report" >/dev/null
if "$backup" "${stack##*/}" --dry-run > "$work/backup" 2>&1; then exit 1; fi
grep -Fq 'storage must use bind mounts or tmpfs' "$work/backup"
printf '%s\n' 'Compose checkout, host inventory, drift and backup validation passed.'
