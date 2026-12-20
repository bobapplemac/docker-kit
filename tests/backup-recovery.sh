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
fixture=$(mktemp -d)
trap 'rm -rf -- "$fixture"' EXIT
# Load only the recovery functions. No privileged command or production test hook.
sed -n '/^check_mounts() {/,/^trap cleanup EXIT$/{ /^trap cleanup EXIT$/!p; }' bin/docker-backup > "$fixture/functions"
# shellcheck source=/dev/null
source "$fixture/functions"
declare -F cleanup resume check_storage >/dev/null
verify_inputs() { [[ ${scenario:-} != lost-canary ]]; }

# Augment the real table in a private copy, leaving actual fd mount IDs intact.
work=$fixture
(
    mounts=()
    mkdir "$work/stack"
    : > "$work/binds"
    printf '%s\0' "$work/stack" > "$work/roots"
    sed 's@"/proc/self/mountinfo"@work / "table"@' "$fixture/functions" > "$fixture/synthetic"
    # shellcheck source=/dev/null
    source "$fixture/synthetic"
    cat /proc/self/mountinfo > "$work/table"
    printf '99999 1 0:1 / %s/stack-other/data rw - tmpfs tmpfs rw\n' "$work" >> "$work/table"
    storage_identity > /dev/null
    printf '99998 1 0:1 / %s/stack/sub\\040directory rw - tmpfs tmpfs rw\n' "$work" >> "$work/table"
    if storage_identity > /dev/null 2> "$work/error"; then exit 1; fi
    grep -Fq 'stack/sub directory' "$work/error"
    printf 'PASS synthetic mount boundaries\n'
)

docker_local() {
    case $3 in
        ls)
            if [[ $scenario == replacement ]]; then printf 'a\nx\nc\n'; else printf 'c\na\nb\n'; fi ;;
        inspect)
            [[ $scenario != timeout ]] || return 124
            cat "$work/state" ;;
        start)
            printf '%s\n' "${@:4}" >> "$fixture/starts"
            [[ $scenario != start-failure ]] || return 47
            jq --arg id "$4" '(.[] | select(.Id == $id)).State.Status = "running"' "$work/state" > "$work/next"
            mv "$work/next" "$work/state"
            if [[ $scenario == between ]]; then mv "$fixture/data" "$fixture/old"; fi ;;
        *) return 2 ;;
    esac
}

# The sourced recovery functions consume these fixture variables.
# shellcheck disable=SC2034
run_case() (
    set -e
    scenario=$1
    stack=fixture
    work=$(mktemp -d "$fixture/work.XXXXXX")
    stage=
    recovery=none
    trap cleanup EXIT
    ids=$'a\nb\nc'
    containers=(a b c)
    running=(a b)
    mounts=(/)
    mkdir "$fixture/data" "$work/other"
    ln -s "$fixture/data" "$work/link"
    printf '%s\0' "$work/link" > "$work/binds"
    printf '%s\0' "$fixture/data" > "$work/roots"
    storage_identity > "$work/storage"
    cat > "$work/containers.json" <<'JSON'
[{"Id":"a","State":{"Status":"running"}},{"Id":"b","State":{"Status":"running"}},{"Id":"c","State":{"Status":"exited"}}]
JSON
    if [[ $scenario == normal ]]; then
        cp "$work/containers.json" "$work/state"
        check_project preflight
        jq '.[0].HostConfig.RestartPolicy.Name = "always"' "$work/containers.json" > "$work/state"
        if check_project preflight; then exit 1; fi
        echo 'PASS same-ID configuration change'
    fi
    jq '.[].State.Status = "exited"' "$work/containers.json" > "$work/state"
    recovery=pending
    case $scenario in
        partial)
            jq '.[0].State.Status = "exited"' "$work/containers.json" > "$work/state"
            exit 37 ;;
        storage-timeout)
            # Invoked by check_storage in the EXIT trap.
            # shellcheck disable=SC2317
            storage_identity() { return 124; }
            exit 143 ;;
        redirected) ln -sfn "$work/other" "$work/link" ;;
        replaced-source) mv "$fixture/data" "$fixture/old"; mkdir "$fixture/data" ;;
        missing) mv "$fixture/data" "$fixture/old"; exit 143 ;;
        missing-mount) mounts+=("$fixture/data"); exit 143 ;;
        tar-failure) exit 38 ;;
    esac
    resume || exit 1
)

for scenario in normal partial tar-failure lost-canary redirected replaced-source missing missing-mount storage-timeout replacement timeout start-failure between; do
    : > "$fixture/starts"
    expected=1
    calls=''
    case $scenario in
        normal) expected=0; calls=$'a\nb' ;;
        partial) expected=37; calls=a ;;
        tar-failure) expected=38; calls=$'a\nb' ;;
        missing|missing-mount|storage-timeout) expected=143 ;;
        start-failure|between) calls=a ;;
    esac
    set +e
    run_case "$scenario" > "$fixture/log" 2>&1
    result=$?
    set -e
    if [[ $result != "$expected" || $(cat "$fixture/starts") != "$calls" ]]; then
        cat "$fixture/log" >&2
        printf 'Unexpected recovery for %s (status %s, starts %s)\n' "$scenario" "$result" "$(cat "$fixture/starts")" >&2
        exit 1
    fi
    if [[ $calls == '' || $scenario == between || $scenario == start-failure ]]; then
        grep -Fq 'Restart failed or unsafe' "$fixture/log"
    else
        grep -Fq 'Original running set verified' "$fixture/log"
    fi
    rm -rf -- "$fixture/data" "$fixture/old"
    printf 'PASS %s\n' "$scenario"
done
