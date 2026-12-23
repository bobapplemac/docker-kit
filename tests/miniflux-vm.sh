#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        tests/miniflux-vm.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Exercise the complete Miniflux example on a fresh disposable guest.
# SPDX-License-Identifier: 0BSD
# -----------------------------------------------------------------------------
set -euo pipefail
umask 077
cd "$(dirname -- "${BASH_SOURCE[0]}")/.."
[[ $# == 1 && $1 == --disposable-vm && $EUID == 0 ]] && systemd-detect-virt --vm --quiet || exit 2
kit=$PWD/bin
stack=/opt/miniflux
[[ ! -e $stack && ! -L $stack ]]
docker network inspect docker-internal >/dev/null
work=$(mktemp -d -p /var/tmp)
mkdir "$stack"
cp -r standards/examples/miniflux/{compose.yaml,.env.example,caddy,database} "$stack/"
cd "$stack"
chmod 0644 database/init.sql
mkdir caddy/data caddy/config database/data
owner=$(openssl rand -hex 24)
app=$(openssl rand -hex 24)
printf 'DOCKER_HOSTNAME=fixture\nPOSTGRES_PASSWORD=%s\nMINIFLUX_PASSWORD=%s\n' \
    "$owner" "$app" > .env
unset owner app
docker compose config --quiet
"$kit/docker-kit" lint --source --strict .
docker compose up -d --wait --wait-timeout 150
docker compose ps
docker inspect miniflux miniflux-db miniflux-caddy | jq -e '
    all(.[]; .State.Health.Status == "healthy" and .Config.Hostname == ("fixture-" + .Name[1:]) and
        all(.Mounts[]; .Type == "bind" and (.Source | startswith("/opt/miniflux/")))) and
    (.[0].NetworkSettings.Networks | keys) == ["miniflux_database", "miniflux_frontend"] and
    (.[1].NetworkSettings.Networks | keys) == ["miniflux_database"] and
    (.[1].Mounts | length) == 2 and (.[2].Mounts | length) == 3 and
    (.[2].NetworkSettings.Networks["docker-internal"].Aliases | index("miniflux.docker.internal") != null)'
"$kit/docker-kit" lint --runtime --strict .
"$kit/docker-kit" lint --runtime --json . | jq -e '
    .readiness.setup=="verified" and all(.readiness|del(.setup)[]; . == "ready") and .runtime.containers == 3 and .runtime.health == ["healthy"]'
sql() { docker compose exec -T miniflux-db psql -U postgres -d miniflux -Atc "$1"; }
probe() {
    curl -fsS --retry 5 --retry-connrefused http://127.0.0.1:18080/healthcheck
    echo
    curl -fsSL http://127.0.0.1:18080/ | grep -io '<title>.*miniflux'
    [[ $(sql 'SELECT count(*) FROM users') == 0 ]]
    [[ $(sql 'SELECT system_identifier FROM pg_control_system()') == "$cluster" ]]
    echo 'Caddy, Miniflux schema and original cluster verified.'
}
cluster=$(sql 'SELECT system_identifier FROM pg_control_system()')
probe
sql "CREATE TABLE restored_canary (id int); INSERT INTO restored_canary VALUES (190019)"
docker compose stop
docker compose up -d --wait --wait-timeout 150
probe
python3 -IB "$kit/../tests/vault.py" --disposable-vm "$work/archive" "$stack"
"$kit/docker-backup" miniflux --target test
"$kit/docker-backup" verify miniflux --target test
docker compose up -d --wait --wait-timeout 150
probe
docker compose down
cd "$work"
mv "$stack" "$work/original"
"$kit/docker-restore" "$work/archive/stacks/miniflux/"*.json --offline --yes
[[ -z $(docker ps -aq --filter label=com.docker.compose.project=miniflux) ]]
cd "$stack"
docker compose up -d --pull never --no-build --wait --wait-timeout 150
probe
[[ $(sql 'SELECT * FROM restored_canary') == 190019 ]]
echo 'PostgreSQL row survived offline restore, deployment was explicitly started.'
echo 'Miniflux example passed. Dispose of this VM including its archive and private configuration.'
