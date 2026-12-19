#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        tests/consistency-vm.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Verify input selection, drift consent and archive scope on Debian.
# SPDX-License-Identifier: 0BSD
# -----------------------------------------------------------------------------
set -euo pipefail
umask 077
cd "$(dirname -- "${BASH_SOURCE[0]}")/.."
[[ $# == 1 && $1 == --disposable-vm && $EUID == 0 ]] && systemd-detect-virt --vm --quiet || exit 2
kit=$PWD/bin
stack=/opt/override-proof
[[ ! -e $stack && ! -L $stack ]]
work=$(mktemp -d)
mkdir -p "$stack/state" "$stack/other" "$work/data" "$work/archive"
mount --bind "$work/data" "$work/data"
trap 'umount "$work/data" || :; printf "Fixture: %s\n" "$work"' EXIT
echo 'outside' > "$work/data/unique-external"
echo 'inside' > "$stack/state/inside"
cd "$stack"
cat > compose.yaml <<'YAML'
name: override-proof
services:
  app:
    image: busybox:1.37
    hostname: ${DOCKER_HOSTNAME}-app
    command: ["sleep", "3600"]
    stop_grace_period: 1s
YAML
printf 'DOCKER_HOSTNAME=example\nDOCKER_APP=local\n' >.env
cat > compose.override.yml <<YAML
services:
  app:
    restart: unless-stopped
    environment: {MODE: "\${DOCKER_APP}"}
    ports: ["127.0.0.1:18513:80/tcp"]
    networks:
      shared:
        aliases: [override-proof.docker.internal]
    volumes:
      - ./state:/state
      - $work/data:/external:ro
networks:
  shared: {external: true, name: docker-internal}
YAML
backup=("$kit/docker-backup" override-proof --destination "$work/archive" --require-mount "$work/data")
reject() {
    if "$@" </dev/null; then echo "Expected refusal" >&2; exit 1; fi
}
docker compose up -d --pull never
id=$(docker compose ps -q app)
started() { docker inspect --format '{{.State.StartedAt}}' "$id"; }
before=$(started)
"$kit/docker-kit" lint --runtime --json . > "$work/before.json"
jq -e '.readiness.backup == "ready" and any(.findings[]; .check=="external-bind") and
    .scope.files==["compose.yaml","compose.override.yml"]' "$work/before.json"
"$kit/docker-monitor" status > "$work/status" || :
grep -F 'UP override-proof/app' "$work/status"
"${backup[@]}" --dry-run | tee "$work/plan"
grep -F "excluded from backup" "$work/plan"
sed -i 's/unless-stopped/always/' compose.override.yml
reject "${backup[@]}"
printf -v cmd '%q ' "${backup[@]}"
if printf 'n\n' | script -qec "$cmd" /dev/null >"$work/declined"; then exit 1; fi
grep -F 'Proceed despite configuration drift?' "$work/declined"
sed -i 's@\./state:/state@./other:/state@' compose.override.yml
reject "${backup[@]}" --allow-drift
sed -i 's@\./other:/state@./state:/state@' compose.override.yml
umount "$work/data"
reject "${backup[@]}" --allow-drift
mount --bind "$work/data" "$work/data"
reject "${backup[@]}" --allow-drift --max-size 1
[[ $(started) == "$before" ]]
printf 'y\n' | script -qec "$cmd" /dev/null
[[ $(docker compose ps -q app) == "$id" && $(started) != "$before" ]]
"${backup[@]}" --allow-drift
archive=$(find "$work/archive" -name '*.tar.gz' | sort | tail -1)
tar -tzf "$archive" > "$work/list"
grep -Fx 'override-proof/state/inside' "$work/list"
if grep -F 'unique-external' "$work/list"; then exit 1; fi
docker compose down
cd "$work"
mv "$stack" original
"$kit/docker-restore" "$archive" --require-mount "$work/data"
cd "$stack"
docker inspect "$(docker compose ps -q app)" | jq -e --arg path "$work/data" '
    .[0] | .HostConfig.RestartPolicy.Name == "always" and .Config.Hostname == "example-app" and
    (.Config.Env | index("MODE=local") != null) and any(.Mounts[]; .Source == $path and (.RW|not)) and
    .HostConfig.PortBindings["80/tcp"][0].HostPort=="18513" and
    (.NetworkSettings.Networks["docker-internal"].Aliases|index("override-proof.docker.internal") != null)'
docker compose down
echo 'Override, exclusion, restore, monitor and drift controls passed.'
