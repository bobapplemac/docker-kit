#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        install.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Revision:    r4
# Modified:    2026-12-14
# Description: Install Docker Kit commands, or configure Docker from a checkout.
# SPDX-License-Identifier: 0BSD
# -----------------------------------------------------------------------------
set -euo pipefail

readonly -a toolkit_tools=(docker-host docker-cleanup docker-backup docker-restore docker-monitor)

install_tools() (
    local source=$1 work tool
    local -a as_root=()
    if (( EUID != 0 )); then
        command -v sudo >/dev/null || { printf '%s\n' 'install.sh: Run as root or install sudo.' >&2; exit 1; }
        as_root=(sudo)
    fi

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

    "${as_root[@]}" bash -s -- "$work" "${toolkit_tools[@]}" <<'INSTALL_TOOLS'
set -euo pipefail
work=$1
shift
destination=/usr/local/sbin

# Share docker-host's lock so its install and uninstall cannot race this step.
exec {lock_fd}</var/lib
flock -xn "$lock_fd" || { printf '%s\n' 'install.sh: Another Docker Kit installation or host operation is running.' >&2; exit 1; }
for tool; do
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
for tool; do
    if [[ ! -e $destination/$tool ]]; then
        install -m 0755 -- "$work/$tool" "$stage/$tool"
        ln -T -- "$stage/$tool" "$destination/$tool"
    fi
done
INSTALL_TOOLS
    printf '%s\n' 'Docker Kit commands installed. To configure Docker, run:' '  sudo docker-host install'
)

main() {
    local script=$1 root=''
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
                printf '\n%s\n' 'Use ./install.sh --tools-only to install the commands from this checkout.'
            else
                printf '%s\n' 'Usage: bash install.sh [--tools-only]' \
                    'Install the Docker Kit commands, then run sudo docker-host install.' \
                    'From a checkout, ./install.sh --help shows the Docker installer options.'
            fi ;;
        *)
            if [[ -n $root ]]; then exec "$root/bin/docker-host" install "$@"; fi
            if (( $# )); then
                printf '%s\n' 'install.sh: Run the bootstrap without arguments, then pass options to sudo docker-host install.' >&2
                exit 2
            fi
            install_tools '' ;;
    esac
}

main "${BASH_SOURCE[0]:-}" "$@"
