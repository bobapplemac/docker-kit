#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        install.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Launch the Docker Kit installer from a checkout or GitHub archive.
# SPDX-License-Identifier: 0BSD
# -----------------------------------------------------------------------------
set -euo pipefail
umask 077

run_installer() (
    local script=$1 tty_fd
    local -a as_root=()
    shift
    if (( EUID != 0 )); then
        command -v sudo >/dev/null || { printf '%s\n' 'install.sh: Run as root or install sudo.' >&2; exit 1; }
        as_root=(sudo --)
    fi
    # A streamed script consumes stdin. Give its installer the terminal instead.
    if [[ ! -t 0 ]] && { exec {tty_fd}</dev/tty; } 2>/dev/null; then
        "${as_root[@]}" bash "$script" install "$@" <&"$tty_fd"
    else
        "${as_root[@]}" bash "$script" install "$@"
    fi
)

main() (
    local script=$1 root='' work member listing
    shift
    if [[ -n $script && -f $script ]]; then
        root=$(cd -- "$(dirname -- "$script")" && pwd -P)
        if [[ -x $root/bin/docker-kit ]]; then
            if [[ ${1:-} == -h || ${1:-} == --help ]]; then
                "$root/bin/docker-kit" install --help
            else
                run_installer "$root/bin/docker-kit" "$@"
            fi
            return
        fi
    fi
    if [[ ${1:-} == -h || ${1:-} == --help ]]; then
        printf '%s\n' 'Usage: bash install.sh [--tools-only | --with-engine | --engine-only] [--replace-modified] [ENGINE OPTIONS]' \
            '       bash install.sh --repair-networkless [--dry-run | --replace-modified]' \
            '       bash install.sh --uninstall [--purge [--confirm-stack-root PATH]] [--dry-run] [--yes] [--replace-modified]' \
            'Install Docker Kit. With a terminal, offer Engine setup or adoption.' \
            'Use --with-engine to request Engine setup explicitly. Without a terminal, the default installs the toolkit only.'
        return
    fi
    command -v curl >/dev/null || { printf '%s\n' 'install.sh: Install the prerequisite: curl.' >&2; exit 1; }
    work=$(mktemp -d)
    trap 'rm -rf -- "$work"' EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    curl --disable -fsSL --proto '=https' --proto-redir '=https' --connect-timeout 10 --max-time 60 --max-filesize 16777216 \
        -o "$work/main.tar.gz" https://codeload.github.com/bobapplemac/docker-kit/tar.gz/refs/heads/main
    mkdir "$work/bin" "$work/lib"
    for member in bin/docker-kit lib/install.py REVISION; do
        # Check all bootstrap files before executing either one. GNU tar writes
        # only the named regular file to stdout, never archive paths to disk.
        listing=$(LC_ALL=C timeout 30 tar --numeric-owner -tvzf "$work/main.tar.gz" -- "docker-kit-main/$member")
        if [[ $listing != -* || $listing == *$'\n'* || $listing != *" docker-kit-main/$member" ]]; then
            printf 'install.sh: Invalid or duplicate archive member %s.\n' "$member" >&2
            exit 1
        fi
        (ulimit -f 4096; timeout 30 tar -xOzf "$work/main.tar.gz" -- "docker-kit-main/$member") > "$work/$member"
        [[ -s $work/$member ]] || { printf 'install.sh: Empty archive member %s.\n' "$member" >&2; exit 1; }
    done
    run_installer "$work/bin/docker-kit" --archive "$work/main.tar.gz" "$@"
)

main "${BASH_SOURCE[0]:-}" "$@"
