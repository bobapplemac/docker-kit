#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        tests/validate-vm.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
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
inspect() {
    "$kit" lint "$@" --json > "$work/report"
    jq -e '.exitCode == 0' "$work/report" >/dev/null
}

cp -- "$stack/compose.yaml" "$stack/config.txt" "$stack/secret.txt" "$work/"
mkdir "$work/data"
"$kit" lint --resolved "$work/compose.yaml" --project "${stack##*/}" --format json |
    jq -e '.coverage.native == "complete" and .schema == "docker-kit.lint/2"' >/dev/null
rmdir "$work/data"
ln -s /etc "$work/data"
"$kit" lint --resolved "$work/compose.yaml" --project "${stack##*/}" --format json |
    jq -e 'any(.findings[]; .check == "external-link")' >/dev/null
cat > "$work/external.yaml" <<COMPOSE
name: kit-validator-test
services:
  probe:
    image: busybox:1.37
    volumes: [/external:/data]
    networks: [shared]
networks:
  shared:
    name: docker-internal
    external: true
COMPOSE
inspect --resolved "$work/external.yaml" --project "${stack##*/}"
jq -e 'any(.findings[]; .check == "external-bind") and
    any(.findings[]; .rule == "NET-02" and .target.service == "probe")' "$work/report" >/dev/null
python3 -IB tests/vault.py --disposable-vm "$work/archive" "$stack"
printf 'FIXTURE=local\n' > "$work/outside.env"
sed -i "/image: busybox/a\    env_file: $work/outside.env" "$stack/compose.yaml"
if "$backup" "${stack##*/}" --target test --dry-run > "$work/backup" 2>&1; then exit 1; fi
grep -F "Service environment file must be a reviewed local path." "$work/backup"
cp -- "$work/compose.yaml" "$stack/compose.yaml"

docker pull "$image" >/dev/null
docker compose -f "$stack/compose.yaml" up -d
container=$(docker compose -f "$stack/compose.yaml" ps --quiet)
inspect --runtime "${stack##*/}"
jq -e '.readiness.backup == "ready" and .runtime.containers == 1' "$work/report" >/dev/null
[[ $(docker inspect -f '{{.State.Running}}' "$container") == true ]]
docker compose -f "$stack/compose.yaml" stop
inspect --runtime "${stack##*/}"
jq -e '.readiness.backup == "ready" and .runtime.containers == 1' "$work/report" >/dev/null
[[ $(docker inspect -f '{{.State.Status}}' "$container") == exited ]]

mv -- "$stack/data" "$stack/other"
mkdir "$stack/data"
sed -i 's|./data:/data|./other:/data|' "$stack/compose.yaml"
inspect --runtime "${stack##*/}"
jq -e 'any(.findings[]; .check == "runtime-bind")' "$work/report" >/dev/null
if "$backup" "${stack##*/}" --target test --dry-run > "$work/backup" 2>&1; then exit 1; fi
grep -F "Mandatory backup evidence failed." "$work/backup"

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
inspect --host
jq -e 'any(.stacks[].findings[]; .check == "runtime-type") and
    any(.stacks[].findings[]; .check == "runtime-extra") and
    any(.unmanaged[]; .project == "kit-validator-outsider" and .severity == "warning") and
    any(.stacks[]; .stack == "kit-validator-undeployed") and
    any(.unmanaged[]; .severity == "info" and .name == "kit-validate-standalone")' "$work/report" >/dev/null
docker rm kit-validate-legacy >/dev/null

rm -r -- "$stack/other"
inspect --runtime "${stack##*/}"
jq -e 'any(.findings[]; .check == "bind-available")' "$work/report" >/dev/null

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
inspect --runtime "${stack##*/}"
jq -e 'any(.findings[]; .check == "mount-type" and .target.service == "probe")' "$work/report" >/dev/null
if "$backup" "${stack##*/}" --target test --dry-run > "$work/backup" 2>&1; then exit 1; fi
grep -F "Mandatory backup evidence failed." "$work/backup"
printf '%s\n' 'Compose checkout, host inventory, drift and backup validation passed.'
