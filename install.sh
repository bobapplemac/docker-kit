#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        install.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Revision:    r8
# Modified:    2026-12-14
# Description: Install or refresh Docker Kit commands and configure new hosts.
# SPDX-License-Identifier: 0BSD
# -----------------------------------------------------------------------------
set -euo pipefail

readonly -a toolkit_tools=(docker-kit docker-cleanup docker-backup docker-restore docker-monitor)
readonly kit_state=/var/lib/docker-kit

root_setup() {
    local -a as_root=()
    if (( EUID != 0 )); then
        command -v sudo >/dev/null || { printf '%s\n' 'install.sh: Run as root or install sudo.' >&2; exit 1; }
        as_root=(sudo)
    fi

    "${as_root[@]}" bash -s -- "$@" <<'ROOT_SETUP'
set -euo pipefail
umask 077
export LC_ALL=C
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
action=$1
shift
destination=/usr/local/sbin
kit_state=/var/lib/docker-kit
tool_state=$kit_state/tools
host_record=$kit_state/host/entry.sha256
host_hash=
stage=
pending_file=
declare -A installed incoming
hashes=()

die() { printf 'install.sh: %s\n' "$*" >&2; exit 1; }
lock_setup() {
    # Share docker-kit's lock with toolkit and prerequisite installation.
    exec {lock_fd}</var/lib
    flock -xn "$lock_fd" || die 'Another Docker Kit installation or host operation is running.'
}
check_directory() {
    local path=$1
    if [[ -e $path || -L $path ]]; then
        if [[ -L $path || ! -d $path || ! -O $path ]] ||
            (( (8#$(stat -c '%a' -- "$path") & 0022) != 0 )); then
            die "Review the directory at $path before retrying."
        fi
    fi
}
checksum() {
    local digest
    digest=$(sha256sum < "$1")
    printf '%s\n' "${digest%% *}"
}
script_revision() {
    local revision
    revision=$(awk 'NR > 10 { exit } /^# Revision:[[:blank:]]+r[1-9][0-9]*[[:blank:]]*$/ { print $3; exit }' "$1")
    printf '%s\n' "${revision:-unknown}"
}
read_hashes() {
    local path=$1 hash
    hashes=()
    [[ -e $path || -L $path ]] || return 0
    [[ ! -L $path && -f $path && $(stat -c '%a:%u:%g' -- "$path") == 600:0:0 ]] ||
        die "Review the checksum record at $path before retrying."
    mapfile -t hashes < "$path"
    (( ${#hashes[@]} >= 1 && ${#hashes[@]} <= $2 )) ||
        die "Invalid checksum record at $path."
    for hash in "${hashes[@]}"; do
        [[ $hash =~ ^[a-f0-9]{64}$ ]] || die "Invalid checksum record at $path."
    done
}
write_hashes() {
    local path=$1
    shift
    pending_file=$(mktemp -- "${path%/*}/.docker-kit.XXXXXXXX")
    printf '%s\n' "$@" > "$pending_file"
    mv -fT -- "$pending_file" "$path"
    pending_file=
}
legacy_command() {
    # Exact copies shipped before the toolkit recorded its own checksums.
    case $1:$2 in
        docker-host:0c8e2d4f99d99b19ab4feaba6e57978a9383b3e5aa482645590a831479bc7ea3|\
        docker-host:509f5a03b71d214a8b54aec089b5a5f0e3deb80cad5fc0a23763eeaddb85ac4f|\
        docker-host:7b596e1d728845a9e120d8a8224b521229c57624448b4b47142086a12faa0a7a|\
        docker-host:350bac90e52c14471f25b6d6701489994a049dd4edd362926aedae89462e59ac|\
        docker-host:21f355f7e6b863628f77dab58ce5eb4ef2b6628602487f9530b9b4220e9048c9|\
        docker-cleanup:359842b841bde3a126a188530dfcdc7b1a65a8111d71c06d91eccbb4451d59ec|\
        docker-cleanup:5330b19199b19626e0e1923d66f4aaaed96bf2edceb2763fa16eb74e4013f4ed|\
        docker-cleanup:83c80bd0c925ee4ec5d7980fce0310dc0db999f49249ee2bf7dbce0d1ae0d739|\
        docker-backup:6ebbb8cd441ce5450c36429cb0c045ff52b2a9aa59366b37acfd56a57adce4c3|\
        docker-backup:8c13ce9240780a2863192e822678306238f91c3ceae193e1f6395bac54a59ff9|\
        docker-backup:b540e197397e3a8b70aca82baec87898c58e0fc93c7640038e6ac7274a1e046c|\
        docker-restore:f9885cf2025bbef54f345723f6a67ecd98981bdb6ed7ddcfb996c49a3b1877ea|\
        docker-monitor:2c7aaebfc74cd2d62883bf4386fd33ba28fbee69ab6e80cf259079df4fd3a4ff|\
        docker-monitor:5c69c2af264d2b070d42d0b56dc870c4abf4557ac87a614d681eb0db78c0c75b|\
        docker-monitor:643cd4968309f81c35d4c29e9cef991831b14aa4adefc4d76b1b70bdd7c72ed0|\
        docker-monitor:f5d4120cda0683c9f2298b5fdbf3977880782a0754e264b7702351cb0221003e)
            return 0 ;;
        *) return 1 ;;
    esac
}
retire_host_command() {
    local old=$destination/docker-host record=$tool_state/docker-host.sha256 digest
    if [[ ! -e $old && ! -L $old ]]; then return 0; fi
    if [[ ! -L $old && -f $old && $(stat -c '%a:%u:%g' -- "$old") == 755:0:0 ]]; then
        digest=$(checksum "$old")
        read_hashes "$record" 2
        if record_contains "$digest" || legacy_command docker-host "$digest"; then
            rm -- "$old"
            rm -f -- "$record"
            printf '%s\n' 'Replaced the old docker-host command with docker-kit.'
            return 0
        fi
    fi
    printf 'install.sh: Review the old command at %s. Use docker-kit for host management.\n' "$old" >&2
}
record_contains() {
    local hash
    for hash in "${hashes[@]}"; do
        [[ $hash != "$1" ]] || return 0
    done
    return 1
}
check_destinations() {
    local tool target current
    check_directory "$kit_state"
    check_directory "$kit_state/host"
    check_directory "$tool_state"
    read_hashes "$host_record" 1
    host_hash=${hashes[0]:-}
    for tool; do
        target=$destination/$tool
        read_hashes "$tool_state/$tool.sha256" 2
        installed[$tool]=
        if [[ -e $target || -L $target ]]; then
            [[ ! -L $target && -f $target && $(stat -c '%a:%u:%g' -- "$target") == 755:0:0 ]] ||
                die "Review the existing command at $target before retrying."
            current=$(checksum "$target")
            if [[ $tool == docker-kit && -n $host_hash ]]; then
                if [[ $current != "$host_hash" ]] &&
                    ! { record_contains "$current" && record_contains "$host_hash"; }; then
                    die "The managed checksum differs from $target. Review the existing command before retrying."
                fi
            elif [[ $current != "${incoming[$tool]}" ]] && ! record_contains "$current" &&
                ! { (( ${#hashes[@]} == 0 )) && legacy_command "$tool" "$current"; }; then
                die "Review the existing command at $target before retrying."
            fi
            installed[$tool]=$current
        fi
    done
}
publish_tools() {
    local tool current next record previous old_revision new_revision
    local changed=0
    local -a pending
    [[ -d $kit_state ]] || install -d -m 0700 -- "$kit_state"
    [[ -d $tool_state ]] || install -d -m 0700 -- "$tool_state"
    for tool; do
        current=${installed[$tool]}
        next=${incoming[$tool]}
        record=$tool_state/$tool.sha256
        if [[ $tool == docker-kit && -n $host_hash && -n $current && $host_hash != "$current" ]]; then
            # Finish the previous refresh before recording a new pair.
            write_hashes "$host_record" "$current"
            host_hash=$current
        fi
        if [[ $current != "$next" ]]; then
            old_revision=missing
            if [[ -n $current ]]; then old_revision=$(script_revision "$destination/$tool"); fi
            new_revision=$(script_revision "$stage/$tool")
            previous=$current
            if [[ $tool == docker-kit && -n $host_hash ]]; then previous=$host_hash; fi
            # Recognize both sides of an interrupted executable replacement.
            pending=("$next")
            if [[ -n $previous && $previous != "$next" ]]; then pending+=("$previous"); fi
            write_hashes "$record" "${pending[@]}"
            if [[ -n $current ]]; then
                mv -fT -- "$stage/$tool" "$destination/$tool"
            else
                ln -T -- "$stage/$tool" "$destination/$tool"
            fi
            if [[ $tool == docker-kit && -n $host_hash && $host_hash != "$next" ]]; then
                write_hashes "$host_record" "$next"
            fi
        fi
        read_hashes "$record" 2
        if (( ${#hashes[@]} != 1 )) || [[ ${hashes[0]} != "$next" ]]; then
            write_hashes "$record" "$next"
        fi
        if [[ $current != "$next" ]]; then
            changed=1
            if [[ -z $current ]]; then
                printf 'Installed %s (missing -> %s).\n' "$tool" "$new_revision"
            elif [[ $old_revision == "$new_revision" ]]; then
                printf 'Updated %s (%s -> %s, contents changed).\n' "$tool" "$old_revision" "$new_revision"
            else
                printf 'Updated %s (%s -> %s).\n' "$tool" "$old_revision" "$new_revision"
            fi
        fi
    done
    if (( ! changed )); then printf '%s\n' 'All Docker Kit scripts are already current.'; fi
}
install_prerequisites() {
    local package
    local -a missing=()
    if ! command -v dpkg-query >/dev/null || ! command -v apt-get >/dev/null; then
        die 'Prerequisite installation requires APT and dpkg.'
    fi
    for package in jq iproute2 util-linux curl ca-certificates python3 acl; do
        if [[ $(dpkg-query -W -f='${db:Status-Status}' -- "$package" 2>/dev/null) != installed ]]; then
            missing+=("$package")
        fi
    done
    (( ${#missing[@]} )) || return 0

    if [[ $action == preview ]]; then
        die "Would install missing prerequisites: ${missing[*]}. To get a full Docker preview, run sudo ./install.sh --tools-only first."
    fi
    # shellcheck source=/dev/null
    . /etc/os-release
    [[ $ID == debian && ${VERSION_ID:-} == 13 && ${VERSION_CODENAME:-} == trixie ]] ||
        die 'Automatic prerequisite installation requires Debian 13 Trixie.'

    printf 'Installing missing Docker Kit prerequisites: %s\n' "${missing[*]}"
    local -a apt_options=(-o DPkg::Lock::Timeout=30 -o Acquire::http::Timeout=20
        -o Acquire::https::Timeout=20 -o Acquire::Retries=2)
    apt-get "${apt_options[@]}" -o APT::Update::Error-Mode=any update </dev/null ||
        die 'APT could not refresh package indexes for the Docker Kit prerequisites.'
    DEBIAN_FRONTEND=noninteractive apt-get "${apt_options[@]}" -y --no-remove --no-install-recommends \
        -o Dpkg::Options::=--force-confold install "${missing[@]}" </dev/null ||
        die 'APT could not install the Docker Kit prerequisites.'
}

if [[ $action != preview ]] && command -v flock >/dev/null; then lock_setup; fi
if [[ $action == tools ]]; then
    work=$1
    shift
    check_directory "$destination"
    [[ -d $destination ]] || install -d -m 0755 -- "$destination"
    stage=$(mktemp -d -- "$destination/.docker-kit.XXXXXXXX")
    trap 'rm -rf -- "$stage"; if [[ -n $pending_file ]]; then rm -f -- "$pending_file"; fi' EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    for tool; do
        install -o 0 -g 0 -m 0755 -- "$work/$tool" "$stage/$tool"
        [[ -s $stage/$tool ]] || die "$tool is empty."
        bash -n "$stage/$tool"
        incoming[$tool]=$(checksum "$stage/$tool")
    done
    check_destinations "$@"
fi
install_prerequisites
[[ $action == tools ]] || exit 0
if [[ ! -v lock_fd ]]; then
    lock_setup
    check_destinations "$@"
fi
publish_tools "$@"
retire_host_command
if [[ ! -f $kit_state/host/identity ]]; then
    printf '%s\n' 'To configure Docker, run:' '  sudo docker-kit install'
fi
ROOT_SETUP
}

install_tools() (
    local source=$1 work tool
    work=$(mktemp -d)
    trap 'rm -rf -- "$work"' EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    if [[ -z $source ]]; then
        curl -fsSL --proto '=https' --proto-redir '=https' --connect-timeout 10 --max-time 60 \
            -o "$work/main.tar.gz" https://codeload.github.com/bobapplemac/docker-kit/tar.gz/refs/heads/main
    fi
    for tool in "${toolkit_tools[@]}"; do
        if [[ -n $source ]]; then
            cp -- "$source/bin/$tool" "$work/$tool"
        else
            tar -xOzf "$work/main.tar.gz" -- "docker-kit-main/bin/$tool" > "$work/$tool"
        fi
    done

    root_setup tools "$work" "${toolkit_tools[@]}"
)

toolkit_present() {
    local tool path
    [[ ! -d $kit_state/tools && ! -d $kit_state/host ]] || return 0
    for tool in "${toolkit_tools[@]}"; do
        path=/usr/local/sbin/$tool
        [[ ! -e $path && ! -L $path ]] || return 0
    done
    return 1
}

main() {
    local script=$1 root='' action=apply arg
    shift
    if [[ -n $script && -f $script ]]; then
        root=$(cd -- "$(dirname -- "$script")" && pwd -P)
        [[ -x $root/bin/docker-kit ]] || root=''
    fi
    case ${1:-} in
        --tools-only)
            if (( $# != 1 )); then
                printf '%s\n' 'install.sh: Use --tools-only without Docker host options.' >&2
                exit 2
            fi
            install_tools "$root" ;;
        -h|--help)
            if [[ -n $root ]]; then
                "$root/bin/docker-kit" install --help
                printf '\n%s\n' 'Use ./install.sh --tools-only to install or refresh the commands from this checkout.' \
                    'With no arguments, ./install.sh refreshes the commands when Docker Kit is already installed.'
            else
                printf '%s\n' 'Usage: bash install.sh [--tools-only]' \
                    'Install or refresh the Docker Kit commands and their prerequisites.' \
                    'To configure Docker for the first time, run sudo docker-kit install.' \
                    'From a checkout, ./install.sh --help shows the Docker installer options.'
            fi ;;
        *)
            if [[ -n $root ]]; then
                if (( $# == 0 )) && toolkit_present; then
                    install_tools "$root"
                    return
                fi
                for arg; do
                    case $arg in
                        -h|--help) exec "$root/bin/docker-kit" install "$@" ;;
                        --dry-run) action=preview ;;
                    esac
                done
                if (( EUID == 0 )); then root_setup "$action"; fi
                exec "$root/bin/docker-kit" install "$@"
            fi
            if (( $# )); then
                printf '%s\n' 'install.sh: Run the bootstrap without arguments, then pass options to sudo docker-kit install.' >&2
                exit 2
            fi
            install_tools '' ;;
    esac
}

main "${BASH_SOURCE[0]:-}" "$@"
