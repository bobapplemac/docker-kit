#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        install.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Revision:    r5
# Modified:    2026-12-14
# Description: Install Docker Kit commands, or configure Docker from a checkout.
# SPDX-License-Identifier: 0BSD
# -----------------------------------------------------------------------------
set -euo pipefail

readonly -a toolkit_tools=(docker-host docker-cleanup docker-backup docker-restore docker-monitor)

root_setup() {
    local -a as_root=()
    if (( EUID != 0 )); then
        command -v sudo >/dev/null || { printf '%s\n' 'install.sh: Run as root or install sudo.' >&2; exit 1; }
        as_root=(sudo)
    fi

    "${as_root[@]}" bash -s -- "$@" <<'ROOT_SETUP'
set -euo pipefail
export LC_ALL=C
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
action=$1
shift
destination=/usr/local/sbin

die() { printf 'install.sh: %s\n' "$*" >&2; exit 1; }
lock_setup() {
    # Share docker-host's lock with toolkit and prerequisite installation.
    exec {lock_fd}</var/lib
    flock -xn "$lock_fd" || die 'Another Docker Kit installation or host operation is running.'
}
check_destinations() {
    local tool target
    for tool; do
        target=$destination/$tool
        if [[ -e $target || -L $target ]]; then
            if [[ -L $target || ! -f $target || ! -x $target ]] || ! cmp -s -- "$work/$tool" "$target"; then
                die "Review the existing command at $target before retrying."
            fi
        fi
    done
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
    check_destinations "$@"
fi
install_prerequisites
[[ $action == tools ]] || exit 0
if [[ ! -v lock_fd ]]; then
    lock_setup
    check_destinations "$@"
fi
[[ -d $destination ]] || install -d -m 0755 -- "$destination"
stage=$(mktemp -d -- "$destination/.docker-kit.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
for tool; do
    if [[ ! -e $destination/$tool ]]; then
        install -m 0755 -- "$work/$tool" "$stage/$tool"
        ln -T -- "$stage/$tool" "$destination/$tool"
    fi
done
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
        [[ -s $work/$tool ]] || { printf 'install.sh: %s is empty.\n' "$tool" >&2; exit 1; }
        bash -n "$work/$tool"
    done

    root_setup tools "$work" "${toolkit_tools[@]}"
    printf '%s\n' 'Docker Kit commands installed. To configure Docker, run:' '  sudo docker-host install'
)

main() {
    local script=$1 root='' action=apply arg
    shift
    if [[ -n $script && -f $script ]]; then
        root=$(cd -- "$(dirname -- "$script")" && pwd -P)
        [[ -x $root/bin/docker-host ]] || root=''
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
                "$root/bin/docker-host" install --help
                printf '\n%s\n' 'Use ./install.sh --tools-only to install the commands and their prerequisites from this checkout.'
            else
                printf '%s\n' 'Usage: bash install.sh [--tools-only]' \
                    'Install the Docker Kit commands and their prerequisites, then run sudo docker-host install.' \
                    'From a checkout, ./install.sh --help shows the Docker installer options.'
            fi ;;
        *)
            if [[ -n $root ]]; then
                for arg; do
                    case $arg in
                        -h|--help) exec "$root/bin/docker-host" install "$@" ;;
                        --dry-run) action=preview ;;
                    esac
                done
                if (( EUID == 0 )); then root_setup "$action"; fi
                exec "$root/bin/docker-host" install "$@"
            fi
            if (( $# )); then
                printf '%s\n' 'install.sh: Run the bootstrap without arguments, then pass options to sudo docker-host install.' >&2
                exit 2
            fi
            install_tools '' ;;
    esac
}

main "${BASH_SOURCE[0]:-}" "$@"
