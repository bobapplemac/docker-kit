#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        tests/backup-recovery.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Exercise recovery with real path evidence and a fake Docker inventory.
# SPDX-License-Identifier: 0BSD
# -----------------------------------------------------------------------------
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
exec /usr/bin/python3 -I -B tests/recovery.py
