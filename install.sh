#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        install.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Revision:    r3
# Modified:    2026-12-14
# Description: Install Docker Kit commands, or configure Docker from a checkout.
# SPDX-License-Identifier: 0BSD
# -----------------------------------------------------------------------------
set -euo pipefail

bootstrap() (
    if [[ ${1:-} == --help || ${1:-} == -h ]]; then
        printf '%s\n' 'Usage: bash install.sh' \
            'Install the Docker Kit commands, then run sudo docker-host install.' \
            'From a checkout, ./install.sh --help shows the Docker installer options.'
        exit 0
    fi
    if (( $# )); then
        printf '%s\n' 'install.sh: Run the bootstrap without arguments, then pass options to sudo docker-host install.' >&2
        exit 2
    fi

    local work tool
    local -a as_root=()
    if (( EUID != 0 )); then
        command -v sudo >/dev/null || { printf '%s\n' 'install.sh: Run as root or install sudo.' >&2; exit 1; }
        as_root=(sudo)
    fi

    work=$(mktemp -d)
    trap 'rm -rf -- "$work"' EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    curl -fsSL --proto '=https' --proto-redir '=https' --connect-timeout 10 --max-time 60 \
        -o "$work/main.tar.gz" https://codeload.github.com/bobapplemac/docker-kit/tar.gz/refs/heads/main
    for tool in docker-host docker-cleanup docker-backup docker-restore docker-monitor; do
        tar -xOzf "$work/main.tar.gz" -- "docker-kit-main/bin/$tool" > "$work/$tool"
        [[ -s $work/$tool ]] || { printf 'install.sh: Downloaded %s is empty.\n' "$tool" >&2; exit 1; }
        bash -n "$work/$tool"
    done

    "${as_root[@]}" bash -s -- "$work" <<'INSTALL_TOOLS'
set -euo pipefail
work=$1
destination=/usr/local/sbin
tools=(docker-host docker-cleanup docker-backup docker-restore docker-monitor)

# Share docker-host's lock so its install and uninstall cannot race this step.
exec {lock_fd}</var/lib
flock -xn "$lock_fd" || { printf '%s\n' 'install.sh: Another Docker Kit installation or host operation is running.' >&2; exit 1; }
for tool in "${tools[@]}"; do
    target=$destination/$tool
    if [[ -e $target || -L $target ]]; then
        if [[ -L $target || ! -f $target || ! -x $target ]] || ! cmp -s -- "$work/$tool" "$target"; then
            printf 'install.sh: Review the existing command at %s before retrying.\n' "$target" >&2
            exit 1
        fi
    fi
done

[[ -d $destination ]] || install -d -m 0755 -- "$destination"
stage=$(mktemp -d -- "$destination/.docker-kit.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
for tool in "${tools[@]}"; do
    if [[ ! -e $destination/$tool ]]; then
        install -m 0755 -- "$work/$tool" "$stage/$tool"
        ln -T -- "$stage/$tool" "$destination/$tool"
    fi
done
INSTALL_TOOLS
    printf '%s\n' 'Docker Kit commands installed. To configure Docker, run:' '  sudo docker-host install'
)

main() {
    local script=$1 root
    shift
    if [[ -n $script && -f $script ]]; then
        root=$(cd -- "$(dirname -- "$script")" && pwd -P)
        if [[ -x $root/bin/docker-host ]]; then
            exec "$root/bin/docker-host" install "$@"
        fi
    fi
    bootstrap "$@"
}

main "${BASH_SOURCE[0]:-}" "$@"
