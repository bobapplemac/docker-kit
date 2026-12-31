#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        tests/run.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Run local regressions or one explicitly designated guest scenario.
# SPDX-License-Identifier: 0BSD
# -----------------------------------------------------------------------------
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

usage() {
    echo 'Usage: tests/run.sh [--offline | --native]'
    echo '       tests/run.sh --integration|--all --disposable-vm SCENARIO'
    echo 'Native includes offline. Integration runs one isolated scenario. All combines both.'
    echo 'Scenarios: bootstrap setup settings validate consistency drift backup restore backup-scope cleanup monitor monitor-updates monitor-notify miniflux engine-safety engine-management networkless'
}
fail() { echo "FAIL: $*" >&2; exit 2; }
need() { command -v "$1" >/dev/null || fail "Missing prerequisite: $1"; }

tier=${1:---offline}
if (( $# )); then shift; fi
case $tier in
    -h|--help) usage; exit 0 ;;
    --offline|--native) (( $# == 0 )) || fail 'Unexpected arguments. See --help.' ;;
    --integration|--all)
        [[ $# == 2 && $1 == --disposable-vm ]] || fail 'Specify --disposable-vm SCENARIO. See --help.'
        scenario=$2
        case $scenario in
            bootstrap|setup|settings|validate|consistency|drift|backup|restore|backup-scope|cleanup|monitor|monitor-updates|monitor-notify|miniflux|engine-safety|engine-management|networkless) ;;
            *) fail 'Unknown guest scenario. See --help.' ;;
        esac
        [[ $EUID == 0 ]] || fail 'Root required inside the disposable VM.'
        systemd-detect-virt --vm --quiet || fail 'Dedicated disposable VM required.'
        [[ -z ${DOCKER_HOST:-} && -z ${DOCKER_CONTEXT:-} ]] || fail 'Remove Docker endpoint overrides.'
        if [[ $scenario != bootstrap ]]; then
            need docker
            case $scenario in
                monitor-updates|monitor-notify) need htpasswd; need docker-registry ;;
            esac
            [[ $(docker context show) == default ]] || fail 'Local default Docker context required.'
            docker info >/dev/null || fail 'Local test Engine unavailable.'
        fi ;;
    *) usage >&2; exit 2 ;;
esac

echo "Docker Kit tests · ${tier#--}"
suite() {
    local label=$1 rc
    shift
    echo "Running $label"
    "$@" || { rc=$?; echo "FAIL: $label (exit $rc)" >&2; exit "$rc"; }
    echo "PASS: $label"
}
if [[ $tier != --integration ]]; then
    for tool in bash python3 jq shellcheck; do need "$tool"; done
    /usr/bin/python3 -I -B -c 'import yaml' || fail 'Install python3-yaml.'
    export KIT_NATIVE_TESTS=0
    if [[ $tier != --offline ]]; then
        need unshare
        [[ -x /usr/bin/docker ]] || fail 'Install the Docker CLI and Compose plugin.'
        /usr/bin/python3 -I -B - <<'PY'
import sys
sys.path.insert(0, "lib")
import native

try:
    out, _ = native.run(["compose", "version"])
except (OSError, native.Failure):
    sys.exit("FAIL: Check the system Compose plugin and network namespace isolation.")
print(out.decode().strip())
PY
        export KIT_NATIVE_TESTS=1
    fi
    scripts=(install.sh bin/docker-* tests/*.sh)
    for file in "${scripts[@]}"; do bash -n "$file" || fail "$file syntax"; done
    echo 'PASS: Bash syntax'
    suite ShellCheck shellcheck "${scripts[@]}"
    suite 'Python regressions' /usr/bin/python3 -B -m unittest discover -s tests -v
    suite 'Backup recovery' bash tests/backup-recovery.sh
fi
if [[ $tier == --integration || $tier == --all ]]; then
    suite "$scenario integration" bash "tests/$scenario-vm.sh" --disposable-vm
fi
echo 'Selected checks passed.'
