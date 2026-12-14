#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        install.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Revision:    r9
# Modified:    2026-12-14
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
    local script=$1 root='' work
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
        printf '%s\n' 'Usage: bash install.sh [--tools-only | --with-engine [ENGINE OPTIONS]]' \
            'Install Docker Kit. With a terminal, offer Engine setup or adoption.' \
            'Use --with-engine to request Engine setup explicitly. Without a terminal, the default installs the toolkit only.'
        return
    fi
    command -v curl >/dev/null || { printf '%s\n' 'install.sh: Install the prerequisite: curl.' >&2; exit 1; }
    work=$(mktemp -d)
    trap 'rm -rf -- "$work"' EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    curl --disable -fsSL --proto '=https' --proto-redir '=https' --connect-timeout 10 --max-time 60 \
        -o "$work/main.tar.gz" https://codeload.github.com/bobapplemac/docker-kit/tar.gz/refs/heads/main
    tar -xOzf "$work/main.tar.gz" -- docker-kit-main/bin/docker-kit > "$work/docker-kit"
    [[ -s $work/docker-kit ]] || { printf '%s\n' 'install.sh: The main archive is missing docker-kit.' >&2; exit 1; }
    run_installer "$work/docker-kit" --archive "$work/main.tar.gz" "$@"
)

main "${BASH_SOURCE[0]:-}" "$@"
