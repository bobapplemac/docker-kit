#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        tests/host-vm.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Revision:    r2
# Modified:    2026-12-14
# Description: Verify Docker host profiles, takeover, and recovery on Debian.
# SPDX-License-Identifier: 0BSD
# -----------------------------------------------------------------------------
# Run each case on its own disposable Debian 13 systemd VM.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

if [[ $# != 2 || $1 != --disposable-vm || $EUID != 0 ]] || ! systemd-detect-virt --vm --quiet; then
    printf 'Usage on a disposable Debian 13 VM: sudo tests/host-vm.sh --disposable-vm regular|networkless|adopt|replace|profiles\n' >&2
    exit 2
fi
case $2 in regular|networkless|adopt|replace|profiles) kind=$2 ;; *) exit 2 ;; esac
root=$(mktemp -d)
trap 'rm -r -- "$root"' EXIT
profile_args=()
if [[ $kind == networkless ]]; then profile_args=(--profile networkless); fi
entry=/usr/local/sbin/docker-host
state=/var/lib/docker-kit/host
image=busybox:1.37

reject() {
    if "$@"; then
        printf 'An expected refusal succeeded.\n' >&2
        exit 1
    fi
}

install_host() { ./install.sh "${profile_args[@]}" "$@"; }

check_profile_defaults() (
    local_sources=/etc/apt/sources.list.d/docker-kit-test-pve.sources
    legacy_source=/etc/apt/sources.list.d/docker-kit-test-pve.list
    display_manager=/run/systemd/system/display-manager.service
    logind_fixture=/usr/local/sbin/loginctl
    for path in "$local_sources" "$legacy_source" "$display_manager" "$logind_fixture" "$state" "$entry"; do
        [[ ! -e $path && ! -L $path ]]
    done
    [[ $(systemctl show display-manager.service -p LoadState --value) == not-found ]]
    trap 'rm -f -- "$local_sources" "$legacy_source" "$display_manager" "$logind_fixture"; systemctl daemon-reload' EXIT

    plan_profile() {
        local expected=$1 plan
        shift
        plan=$(./install.sh --dry-run "$@" </dev/null)
        grep -Fx "Plan: install $expected (fresh)." <<< "$plan"
        [[ ! -e $state && ! -e $entry ]]
    }

    plan_profile regular
    cat > "$local_sources" <<'SOURCES'
Types: deb
URIs: https://enterprise.proxmox.com/debian/pve
Suites: trixie
Components: pve-enterprise
Enabled: no
SOURCES
    cat > "$legacy_source" <<'SOURCES'
# deb http://download.proxmox.com/debian/pve trixie pve-no-subscription
deb http://download.proxmox.com/debian/pbs trixie pbs-no-subscription
SOURCES
    plan_profile regular

    cat > "$display_manager" <<'UNIT'
[Service]
ExecStart=/bin/true
UNIT
    systemctl daemon-reload
    reject ./install.sh --dry-run </dev/null
    plan_profile regular --profile regular
    plan_profile networkless --profile networkless
    output=$(printf 'invalid\n1\n' | script -qec './install.sh --dry-run' /dev/null)
    grep -F 'Choose 1 (regular) or 2 (networkless).' <<< "$output"
    grep -F 'Plan: install regular (fresh).' <<< "$output"
    output=$(printf '2\n' | script -qec './install.sh --dry-run' /dev/null)
    grep -F 'Plan: install networkless (fresh).' <<< "$output"
    reject script -qec './install.sh --dry-run' /dev/null <<< q

    sed -i 's/Enabled: no/Enabled: yes/' "$local_sources"
    plan_profile networkless
    plan_profile regular --profile regular
    rm "$local_sources" "$display_manager"
    systemctl daemon-reload
    printf '%s\n' 'deb http://download.proxmox.com/debian/pve trixie pve-no-subscription' > "$legacy_source"
    plan_profile networkless
    rm "$legacy_source"

    cat > "$logind_fixture" <<'LOGINCTL'
#!/usr/bin/env bash
case $1 in
    list-sessions) printf 'c1 1000 desktop seat0 tty7\n' ;;
    show-session) printf 'Type=%s\nRemote=%s\n' "$FIXTURE_SESSION_TYPE" "$FIXTURE_REMOTE" ;;
esac
LOGINCTL
    chmod +x "$logind_fixture"
    export FIXTURE_SESSION_TYPE=x11 FIXTURE_REMOTE=yes
    plan_profile regular
    export FIXTURE_REMOTE=no
    reject ./install.sh --dry-run </dev/null
    export FIXTURE_SESSION_TYPE=wayland
    reject ./install.sh --dry-run </dev/null
    [[ ! -e $state && ! -e $entry ]]
    printf 'Passed profile detection fixtures\n'
)

capture_networking() {
    ip -br link
    ip -4 route show table all
    ip -6 route show table all | sed -E 's/ expires [0-9]+sec//g; s/ nhid [0-9]+//g'
    sysctl net.ipv4.ip_forward net.ipv6.conf.all.forwarding
    nft --stateless list ruleset
    iptables-save
    ip6tables-save
}

seed_workloads() {
    docker pull "$image"
    printf 'persisted\n' > "$root/data"
    cat > "$root/compose.yaml" <<COMPOSE
name: host-smoke
services:
  probe:
    image: $image
    restart: unless-stopped
    volumes:
      - ./data:/probe-data:ro
    command: ["sleep", "3600"]
COMPOSE
    docker compose -f "$root/compose.yaml" up -d
    docker create --name host-smoke-stopped "$image" true > "$root/stopped"
    docker volume create host-smoke-foreign
    docker run --rm --mount type=volume,source=host-smoke-foreign,target=/data \
        "$image" sh -c 'printf "volume retained\n" > /data/value'
    docker compose -f "$root/compose.yaml" ps --quiet > "$root/running"
    docker image inspect --format '{{.Id}}' "$image" > "$root/image"
    sha256sum "$root/compose.yaml" "$root/data" > "$root/files"
}

check_workloads() {
    sha256sum -c "$root/files"
    [[ $(docker inspect --format '{{.State.Running}}' "$(cat "$root/running")") == true ]]
    [[ $(docker inspect --format '{{.State.Running}}' "$(cat "$root/stopped")") == false ]]
    [[ $(docker image inspect --format '{{.Id}}' "$image") == "$(cat "$root/image")" ]]
    [[ $(docker exec "$(cat "$root/running")" cat /probe-data) == persisted ]]
    [[ $(docker run --rm -v host-smoke-foreign:/data:ro "$image" cat /data/value) == 'volume retained' ]]
}

case $kind in
    profiles)
        check_profile_defaults
        exit
        ;;
    regular)
        install_host --dry-run
        [[ ! -e $state ]]
        install_host
        invocation=$(systemctl show docker.service -p InvocationID --value)
        network=$(docker network inspect docker-internal --format '{{.Id}}')
        install_host
        [[ $(systemctl show docker.service -p InvocationID --value) == "$invocation" ]]
        [[ $(docker network inspect docker-internal --format '{{.Id}}') == "$network" ]]
        "$entry" doctor
        docker pull "$image"
        cat > "$root/compose.yaml" <<COMPOSE
name: host-smoke
services:
  probe:
    image: $image
    command: ["httpd", "-f"]
    networks:
      docker-internal:
        aliases: [host-smoke.docker.internal]
networks:
  docker-internal:
    external: true
COMPOSE
        printf 'regular bridge\n' > "$root/index.html"
        docker compose -f "$root/compose.yaml" up -d
        docker compose -f "$root/compose.yaml" cp "$root/index.html" probe:/index.html
        [[ $(docker run --rm --network docker-internal "$image" wget -qO- http://host-smoke.docker.internal/) == 'regular bridge' ]]
        reject install_host --subnet 172.26.44.0/24
        jq '."log-opts"."max-file" = "9"' /etc/docker/daemon.json > "$root/drift"
        cp "$root/drift" /etc/docker/daemon.json
        reject "$entry" doctor
        "$entry" repair --allow-restart
        "$entry" doctor
        ;;
    networkless)
        ip link add dk-foreign type bridge
        ip address add 192.0.2.1/24 dev dk-foreign
        ip link set dk-foreign up
        nft add table inet dk_foreign
        nft 'add chain inet dk_foreign input { type filter hook input priority 10; policy accept; }'
        capture_networking > "$root/before"
        install_host --dry-run
        install_host
        ./install.sh
        reject ./install.sh --profile regular --dry-run
        reject ./install.sh --subnet 172.26.44.0/24 --dry-run
        "$entry" doctor
        docker pull "$image"
        docker create --name host-log-check --network none "$image" true >/dev/null
        docker inspect --format '{{json .HostConfig.LogConfig}}' host-log-check |
            jq -e '.Type == "json-file" and .Config == {"max-size":"10m","max-file":"3"}'
        mkdir "$root/bind"
        printf 'host-mode\n' > "$root/bind/index.html"
        cat > "$root/compose.yaml" <<COMPOSE
name: host-smoke
services:
  probe:
    image: $image
    network_mode: host
    volumes:
      - ./bind:/srv:ro
    command: ["httpd", "-f", "-p", "127.0.0.1:18080", "-h", "/srv"]
COMPOSE
        docker compose -f "$root/compose.yaml" up -d
        [[ $(curl --retry 3 --retry-connrefused -fsS http://127.0.0.1:18080/) == host-mode ]]
        docker run --rm --network none "$image" sh -c 'test -z "$(ip route)"'
        capture_networking > "$root/after"
        diff -u "$root/before" "$root/after"
        sysctl -w net.ipv4.ip_forward=1 net.ipv6.conf.all.forwarding=1
        capture_networking > "$root/forwarding-enabled"
        systemctl restart docker.service
        capture_networking > "$root/restarted"
        diff -u "$root/forwarding-enabled" "$root/restarted"
        ;;
    adopt)
        # Seed official packages first, then reproduce the previous unmanaged layout.
        install_host
        mv "$state" "$root/fixture-state"
        mv "$entry" "$root/fixture-command"
        rm /etc/apt/sources.list.d/docker.sources
        printf 'deb [arch= %s signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/debian trixie stable\n' \
            "$(dpkg --print-architecture)" > /etc/apt/sources.list.d/docker.list
        rm /etc/docker/daemon.json
        seed_workloads
        dpkg -r docker-buildx-plugin
        invocation=$(systemctl show docker.service -p InvocationID --value)
        version=$(dpkg-query -W -f='${Version}' docker-ce)
        plan=$(script -qec './install.sh --dry-run' /dev/null </dev/null)
        grep -F 'Keep official Docker packages at their installed versions.' <<< "$plan"
        grep -F 'Install missing docker-buildx-plugin.' <<< "$plan"
        if grep -Fq 'Restart Docker now' <<< "$plan"; then exit 1; fi
        [[ -f /etc/apt/sources.list.d/docker.list && ! -e $state && ! -e /etc/docker/daemon.json ]]
        reject ./install.sh --profile networkless --dry-run
        output=$(printf '\n' | script -qec './install.sh' /dev/null)
        grep -F 'Restart Docker now to apply daemon settings? [y/N]' <<< "$output"
        grep -F 'Daemon defaults are staged.' <<< "$output"
        [[ $(dpkg-query -W -f='${db:Status-Status}' docker-buildx-plugin) == installed ]]
        reject "$entry" doctor
        output=$("$entry" install </dev/null)
        if grep -Fq 'Restart Docker now' <<< "$output"; then exit 1; fi
        output=$(script -qec '/usr/local/sbin/docker-host install --defer-restart' /dev/null </dev/null)
        if grep -Fq 'Restart Docker now' <<< "$output"; then exit 1; fi
        [[ $(systemctl show docker.service -p InvocationID --value) == "$invocation" ]]
        [[ $(dpkg-query -W -f='${Version}' docker-ce) == "$version" ]]
        check_workloads
        output=$(printf 'yes\n' | script -qec '/usr/local/sbin/docker-host install' /dev/null)
        grep -F 'Restart Docker now to apply daemon settings? [y/N]' <<< "$output"
        grep -F 'Restarting Docker to apply daemon settings.' <<< "$output"
        [[ $(systemctl show docker.service -p InvocationID --value) != "$invocation" ]]
        "$entry" doctor
        output=$(script -qec '/usr/local/sbin/docker-host install' /dev/null </dev/null)
        if grep -Fq 'Restart Docker now' <<< "$output"; then exit 1; fi
        check_workloads
        ;;
    replace)
        apt-get install -y docker.io docker-cli docker-compose
        seed_workloads
        plan=$(install_host --dry-run)
        grep -F 'Replace Debian Docker packages with the official packages' <<< "$plan"
        reject ./install.sh --profile networkless --dry-run
        reject install_host </dev/null
        [[ ! -e $state ]]
        mkdir -p "$root/dependent/DEBIAN"
        cat > "$root/dependent/DEBIAN/control" <<'CONTROL'
Package: docker-kit-test-dependent
Version: 1
Architecture: all
Maintainer: Docker Kit fixture <test@example.invalid>
Depends: docker.io
Description: Disposable test package that depends on Debian Docker
CONTROL
        dpkg-deb --build --root-owner-group "$root/dependent" "$root/dependent.deb"
        dpkg -i "$root/dependent.deb"
        invocation=$(systemctl show docker.service -p InvocationID --value)
        reject install_host --allow-restart
        dpkg-query -W -f='${db:Status-Status}\n' docker.io docker-kit-test-dependent |
            grep -x installed
        [[ $(systemctl show docker.service -p InvocationID --value) == "$invocation" ]]
        dpkg -r docker-kit-test-dependent
        printf 'y\n' | script -qec './install.sh' /dev/null
        dpkg-query -W -f='${db:Status-Status}\n' docker-ce | grep -x installed
        "$entry" doctor
        check_workloads
        ;;
esac

"$entry" uninstall --dry-run
"$entry" uninstall --yes
[[ ! -e $entry && -d /var/lib/docker && -f /etc/docker/daemon.json ]]
if dpkg-query -W -f='${db:Status-Status}\n' docker-ce 2>/dev/null | grep -qx installed; then exit 1; fi
if [[ $kind == adopt || $kind == replace ]]; then
    [[ $(cat /var/lib/docker/volumes/host-smoke-foreign/_data/value) == 'volume retained' ]]
fi
printf 'Passed %s\n' "$kind"
