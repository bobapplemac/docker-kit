#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        tests/host-vm.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Verify Docker host profiles, takeover, and recovery on Debian.
# SPDX-License-Identifier: 0BSD
# -----------------------------------------------------------------------------
# Run each case on its own disposable Debian 13 systemd VM.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

if [[ $# != 2 || $1 != --disposable-vm || $EUID != 0 ]] || ! systemd-detect-virt --vm --quiet; then
    printf 'Usage on a disposable Debian 13 VM: sudo tests/host-vm.sh --disposable-vm regular|networkless|adopt|replace|profiles|upstream|recommended|restricted\n' >&2
    exit 2
fi
case $2 in regular|networkless|adopt|replace|profiles|upstream|recommended|restricted) kind=$2 ;; *) exit 2 ;; esac
root=$(mktemp -d)
trap 'rm -r -- "$root"' EXIT
profile_args=()
if [[ $kind == networkless ]]; then profile_args=(--profile networkless); fi
entry=/usr/local/bin/docker-kit
state=/var/lib/docker-kit/host
image=busybox:1.37

reject() {
    if "$@"; then
        printf 'An expected refusal succeeded.\n' >&2
        exit 1
    fi
}

install_host() { ./install.sh --with-engine "${profile_args[@]}" "$@"; }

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
        plan=$(./install.sh --with-engine --dry-run "$@" </dev/null)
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
    reject ./install.sh --with-engine --dry-run </dev/null
    plan_profile regular --profile regular
    plan_profile networkless --profile networkless
    output=$(printf 'invalid\n1\n' | script -qec './install.sh --with-engine --dry-run' /dev/null)
    grep -F 'Choose 1 (regular) or 2 (networkless).' <<< "$output"
    grep -F 'Plan: install regular (fresh).' <<< "$output"
    output=$(printf '2\n' | script -qec './install.sh --with-engine --dry-run' /dev/null)
    grep -F 'Plan: install networkless (fresh).' <<< "$output"
    reject script -qec './install.sh --with-engine --dry-run' /dev/null <<< q

    sed -i 's/Enabled: no/Enabled: yes/' "$local_sources"
    plan_profile networkless
    ./install.sh --engine-only --upstream --dry-run </dev/null | grep -F 'Plan: install networkless'
    reject ./install.sh --engine-only --profile regular --upstream </dev/null
    [[ ! -e /var/lib/docker-kit-engine-setup && ! -e /usr/bin/docker ]]
    plan_profile regular --profile regular
    rm "$local_sources" "$display_manager"
    systemctl daemon-reload
    printf '%s\n' 'deb http://download.proxmox.com/debian/pve trixie pve-no-subscription' > "$legacy_source"
    plan_profile networkless
    printf '%s\n' 'deb https://DOWNLOAD.PROXMOX.COM:443/debian/pve// trixie pve-no-subscription' > "$legacy_source"
    plan_profile networkless
    rm "$legacy_source"

    printf '%s\n' 'broken source' > "$legacy_source"
    reject ./install.sh --with-engine --dry-run
    reject ./install.sh --engine-only --profile regular --dry-run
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
    reject ./install.sh --with-engine --dry-run </dev/null
    export FIXTURE_SESSION_TYPE=wayland
    reject ./install.sh --with-engine --dry-run </dev/null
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
    upstream|recommended|restricted)
        reject ./install.sh --engine-only --recommended --upstream
        reject ./install.sh --engine-only --profile regular --upstream --subnet 172.30.80.0/24 --dry-run
        case $kind in
            upstream)
                printf '2\n\n' | script -qec './install.sh' /dev/null
                [[ ! -e /etc/docker/daemon.json ]]
                reject docker network inspect docker-internal
                systemctl stop docker.service
                bin/docker-kit engine doctor | grep -F 'Healthy with limitations'
                reject systemctl is-active --quiet docker.service
                systemctl start docker.service
                ;;
            recommended)
                ./install.sh --engine-only --recommended --profile regular
                jq -e '."log-opts" == {"max-size":"20m","max-file":"5"}' /etc/docker/daemon.json
                docker network inspect docker-internal --format '{{.Id}}'
                ;;
            restricted)
                capture_networking > "$root/before"
                ./install.sh --engine-only --profile networkless --upstream
                jq -e '.bridge == "none" and (has("log-opts") | not)' /etc/docker/daemon.json
                sha256sum -c /var/lib/docker-kit-networkless/SHA256SUMS
                reject docker network create forbidden
                reject bin/docker-kit engine network
                capture_networking > "$root/after"
                diff -u "$root/before" "$root/after"
                ;;
        esac
        for path in "$entry" /etc/docker-kit.yaml /var/lib/docker-kit /usr/local/lib/docker-kit \
            /var/lib/docker-kit-engine-setup /usr/local/share/docker-kit; do
            [[ ! -e $path && ! -L $path ]]
        done
        invocation=$(systemctl show docker.service -p InvocationID --value)
        reject ./install.sh --engine-only --upstream </dev/null
        ./install.sh --tools-only
        "$entry" doctor --json | jq -e '.engine == "unmanaged" and .healthy'
        if [[ $kind == restricted ]]; then
            "$entry" engine doctor | grep -F 'engine install --profile networkless --dry-run'
            output=$(printf '4\nn\n' | script -qec './install.sh' /dev/null)
            grep -F 'Plan: install networkless (adopted).' <<< "$output"
            [[ ! -e $state/identity ]]
        fi
        reject "$entry" engine repair --allow-restart
        reject "$entry" engine uninstall --yes
        if [[ $kind == upstream ]]; then
            reject "$entry" engine network --subnet 127.0.0.0/8
            "$entry" engine network --dry-run
            reject docker network inspect docker-internal
            "$entry" engine network --subnet 172.30.80.0/24
            [[ ! -e /etc/docker/daemon.json ]]
        fi
        if [[ $kind != restricted ]]; then
            network=$(docker network inspect docker-internal --format '{{.Id}}')
            "$entry" engine network --adopt-network "$network"
            reject "$entry" engine network --subnet 192.0.2.0/24
            [[ $(docker network inspect docker-internal --format '{{.Id}}') == "$network" ]]
        fi
        [[ ! -e $state/identity ]]
        # Simulate missing Python in this private namespace. No bootstrap APT work.
        unshare -m bash -ec '
            mount --bind /dev/null /usr/bin/python3
            test ! -x /usr/bin/python3
            if ./install.sh --uninstall --dry-run; then exit 1; fi
        ' 2>&1 | grep -F 'Removal requires Python 3.'
        ./install.sh --uninstall --yes --purge
        [[ ! -e $entry && $(systemctl show docker.service -p InvocationID --value) == "$invocation" ]]
        docker info --format '{{.ServerVersion}}'
        printf 'Passed %s\n' "$kind"
        exit
        ;;
    regular)
        output=$(printf '4\n' | script -qc './install.sh' /dev/null)
        grep -F 'Docker Engine and Docker Kit' <<< "$output"
        [[ ! -e $state && ! -x /usr/bin/docker ]]
        install_host --dry-run
        [[ ! -e $state ]]
        output=$(printf '1\n' | script -qec './install.sh' /dev/null)
        grep -F 'Docker Engine and Docker Kit' <<< "$output"
        "$entry" doctor
        validation_stack=/opt/kit-lifecycle-validation
        [[ ! -e $validation_stack ]]
        mkdir -- "$validation_stack"
        cat > "$validation_stack/compose.yaml" <<'COMPOSE'
services:
  probe:
    image: busybox:1.37
    volumes:
      - persistent:/data
volumes:
  persistent: {}
COMPOSE
        validation_hash=$(sha256sum < "$validation_stack/compose.yaml")
        "$entry" doctor --check > "$root/global-doctor"
        grep -F 'Toolkit commands and prerequisites passed.' "$root/global-doctor"
        grep -F '✓ Healthy' "$root/global-doctor"
        # Stack findings are separate from host repair.
        "$entry" engine repair --dry-run > "$root/global-repair"
        grep -F 'Plan: repair regular (fresh).' "$root/global-repair"
        [[ $(sha256sum < "$validation_stack/compose.yaml") == "$validation_hash" ]]
        rm -r -- "$validation_stack"
        invocation=$(systemctl show docker.service -p InvocationID --value)
        network=$(docker network inspect docker-internal --format '{{.Id}}')
        install_host
        [[ $(systemctl show docker.service -p InvocationID --value) == "$invocation" ]]
        [[ $(docker network inspect docker-internal --format '{{.Id}}') == "$network" ]]
        "$entry" engine doctor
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
        reject "$entry" engine doctor
        "$entry" engine repair --allow-restart
        "$entry" engine doctor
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
        reject ./install.sh --with-engine --profile regular --dry-run
        reject ./install.sh --with-engine --subnet 172.26.44.0/24 --dry-run
        "$entry" engine doctor
        docker pull "$image"
        docker create --name host-log-check --network none "$image" true >/dev/null
        docker inspect --format '{{json .HostConfig.LogConfig}}' host-log-check |
            jq -e '.Type == "json-file" and .Config == {"max-size":"20m","max-file":"5"}'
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
        mv /var/lib/docker-kit/network.json "$root/fixture-network"
        "$entry" uninstall --yes
        rm /etc/apt/sources.list.d/docker.sources
        printf 'deb [arch= %s signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/debian trixie stable\n' \
            "$(dpkg --print-architecture)" > /etc/apt/sources.list.d/docker.list
        printf '%s\n' 'deb http://download.proxmox.com/debian/pve trixie pve-no-subscription' > /etc/apt/sources.list.d/fixture.list
        bin/docker-kit engine install --profile regular --dry-run | grep -F 'Proxmox VE detected.'
        rm /etc/apt/sources.list.d/fixture.list
        rm /etc/docker/daemon.json
        systemctl stop docker.service docker.socket
        output=$(printf '\n' | script -qec './install.sh' /dev/null)
        grep -F 'Docker Engine     ' <<< "$output"
        [[ ! -e $state ]]
        reject systemctl is-active --quiet docker.service
        if output=$(printf '4\ny\nn\n' | script -qec './install.sh' /dev/null); then exit 1; fi
        grep -F 'Review storage before deliberate native startup' <<< "$output"
        [[ ! -e $state ]]
        reject systemctl is-active --quiet docker.service
        systemctl start docker.service
        seed_workloads
        dpkg -r docker-buildx-plugin
        invocation=$(systemctl show docker.service -p InvocationID --value)
        version=$(dpkg-query -W -f='${Version}' docker-ce)
        plan=$(script -qec './install.sh --with-engine --dry-run' /dev/null </dev/null)
        grep -F 'Keep official Docker packages at their installed versions.' <<< "$plan"
        grep -F 'Install missing docker-buildx-plugin.' <<< "$plan"
        if grep -Fq 'Restart Docker now' <<< "$plan"; then exit 1; fi
        [[ -f /etc/apt/sources.list.d/docker.list && ! -e $state && ! -e /etc/docker/daemon.json ]]
        reject ./install.sh --with-engine --profile networkless --dry-run
        output=$(printf '\n' | script -qec './install.sh' /dev/null)
        grep -F 'Review Docker Engine' <<< "$output"
        [[ ! -e $state && -f /etc/apt/sources.list.d/docker.list ]]
        [[ $(systemctl show docker.service -p InvocationID --value) == "$invocation" ]]
        if output=$(printf '4\ny\n\n' | script -qec './install.sh' /dev/null); then exit 1; fi
        grep -F 'Cancelled. No Engine settings changed.' <<< "$output"
        [[ ! -f /etc/docker/daemon.json && ! -e $state/identity ]]
        output=$(printf '4\ny\n2\n' | script -qec './install.sh' /dev/null)
        grep -F 'Review Docker Engine' <<< "$output"
        grep -F 'Selection [3]:' <<< "$output"
        grep -F 'Daemon defaults are staged.' <<< "$output"
        [[ $(dpkg-query -W -f='${db:Status-Status}' docker-buildx-plugin) == installed ]]
        reject "$entry" engine doctor
        reject "$entry" engine install </dev/null
        output=$(script -qec '/usr/local/bin/docker-kit engine install --defer-restart' /dev/null </dev/null)
        if grep -Fq 'Restart Docker now' <<< "$output"; then exit 1; fi
        [[ $(systemctl show docker.service -p InvocationID --value) == "$invocation" ]]
        [[ $(dpkg-query -W -f='${Version}' docker-ce) == "$version" ]]
        check_workloads
        output=$(printf '1\n' | script -qec '/usr/local/bin/docker-kit engine install' /dev/null)
        grep -F 'Selection [3]:' <<< "$output"
        grep -F 'Restarting Docker to apply daemon settings.' <<< "$output"
        [[ $(systemctl show docker.service -p InvocationID --value) != "$invocation" ]]
        "$entry" engine doctor
        output=$(script -qec '/usr/local/bin/docker-kit engine install' /dev/null </dev/null)
        if grep -Fq 'Restart Docker now' <<< "$output"; then exit 1; fi
        check_workloads
        ;;
    replace)
        apt-get install -y docker.io docker-cli docker-compose
        seed_workloads
        plan=$(install_host --dry-run)
        grep -F 'Replace Debian Docker packages with the official packages' <<< "$plan"
        reject ./install.sh --with-engine --profile networkless --dry-run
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
        printf 'y\n' | script -qec '/usr/local/bin/docker-kit engine install' /dev/null
        dpkg-query -W -f='${db:Status-Status}\n' docker-ce | grep -x installed
        "$entry" engine doctor
        check_workloads
        ;;
esac

# Removing the toolkit preserves the running Engine and its management profile.
invocation=$(systemctl show docker.service -p InvocationID --value)
daemon_hash=$(sha256sum < /etc/docker/daemon.json)
identity_hash=$(sha256sum < "$state/identity")
chmod 0666 "$state/identity"
reject "$entry" engine uninstall --dry-run
chmod 0600 "$state/identity"
chown nobody "$state/identity"
reject "$entry" engine repair --dry-run
chown root "$state/identity"
before_containers=$(docker ps -q --no-trunc | sort)
commands=(docker-kit docker-backup docker-restore docker-cleanup docker-monitor)
./install.sh --tools-only
"$entry" uninstall --dry-run
[[ -x $entry ]]
printf '\n# Local edit\n' >> /usr/local/bin/docker-cleanup
reject "$entry" uninstall --yes
[[ -x $entry ]]
install -m 0755 bin/docker-cleanup /usr/local/bin/docker-cleanup
"$entry" uninstall --yes
for command in "${commands[@]}"; do [[ ! -e /usr/local/bin/$command ]]; done
[[ $(systemctl show docker.service -p InvocationID --value) == "$invocation" ]]
[[ $(sha256sum < /etc/docker/daemon.json) == "$daemon_hash" ]]
[[ $(sha256sum < "$state/identity") == "$identity_hash" ]]
[[ $(docker ps -q --no-trunc | sort) == "$before_containers" ]]

output=$(printf '\n' | script -qec './install.sh' /dev/null)
grep -F 'Docker Engine     ' <<< "$output"
"$entry" engine doctor
[[ $(systemctl show docker.service -p InvocationID --value) == "$invocation" ]]
"$entry" engine uninstall --dry-run
"$entry" engine uninstall --yes
if [[ $kind == networkless ]]; then
    [[ ! -e /var/lib/docker-kit-networkless && ! -e /usr/local/libexec/docker-kit-networkless.py ]]
    jq -e '.bridge == "none" and (has("authorization-plugins") | not)' /etc/docker/daemon.json
    reject systemctl is-active --quiet docker-kit-networkless.socket
fi
for command in "${commands[@]}"; do [[ -x /usr/local/bin/$command ]]; done
[[ -d /var/lib/docker && -f /etc/docker/daemon.json ]]
if dpkg-query -W -f='${db:Status-Status}\n' docker-ce 2>/dev/null | grep -qx installed; then exit 1; fi
if [[ $kind == adopt || $kind == replace ]]; then
    [[ $(cat /var/lib/docker/volumes/host-smoke-foreign/_data/value) == 'volume retained' ]]
fi
printf 'Passed %s\n' "$kind"
