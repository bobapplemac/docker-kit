#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        tests/bootstrap-vm.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Revision:    r1
# Modified:    2026-12-14
# Description: Check streamed and checkout toolkit installation on a clean VM.
# SPDX-License-Identifier: 0BSD
# -----------------------------------------------------------------------------
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
if [[ $# != 1 || $1 != --disposable-vm || $EUID != 0 ]] || ! systemd-detect-virt --vm --quiet; then
    printf '%s\n' 'Usage on a fresh disposable Debian VM: sudo tests/bootstrap-vm.sh --disposable-vm' >&2
    exit 2
fi

tools=(docker-host docker-cleanup docker-backup docker-restore docker-monitor)
destination=/usr/local/sbin
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
export KIT_BOOTSTRAP_FIXTURE=$work
export PATH="$work/mock-bin:$PATH"

assert_absent() {
    local tool
    for tool in "${tools[@]}"; do
        [[ ! -e $destination/$tool && ! -L $destination/$tool ]]
    done
}

assert_tools_installed() {
    local tool
    for tool in "${tools[@]}"; do
        cmp -- "bin/$tool" "$destination/$tool"
        [[ $(stat -c '%a:%u:%g' -- "$destination/$tool") == '755:0:0' ]]
        "$destination/$tool" --help >/dev/null
    done
    [[ ! -x /usr/bin/docker && ! -e /var/lib/docker-kit/host/identity ]]
}

reject() {
    if "$@"; then printf 'Expected installer rejection.\n' >&2; exit 1; fi
}

assert_absent
[[ ! -x /usr/bin/docker && ! -e /var/lib/docker-kit/host/identity ]]
mkdir -p "$work/docker-kit-main/bin" "$work/mock-bin"
for tool in "${tools[@]}"; do cp -- "bin/$tool" "$work/docker-kit-main/bin/$tool"; done
tar -C "$work" -czf "$work/main.tar.gz" docker-kit-main/bin
cat > "$work/mock-bin/curl" <<'MOCK'
#!/usr/bin/env bash
set -euo pipefail
[[ $# == 12 && ${10} == -o && ${12} == https://codeload.github.com/bobapplemac/docker-kit/tar.gz/refs/heads/main ]]
touch -- "$KIT_BOOTSTRAP_FIXTURE/downloaded"
cp -- "$KIT_BOOTSTRAP_FIXTURE/main.tar.gz" "${11}"
MOCK
chmod +x "$work/mock-bin/curl"

head -n -1 install.sh | bash
assert_absent
[[ ! -e $work/downloaded ]]
reject ./install.sh --tools-only --profile regular
assert_absent

conflict=$destination/docker-cleanup
printf '#!/bin/sh\nexit 0\n' > "$conflict"
chmod 0755 "$conflict"
before=$(sha256sum < "$conflict")
reject ./install.sh --tools-only
reject bash < install.sh
[[ $(sha256sum < "$conflict") == "$before" && ! -e $destination/docker-host ]]
rm -- "$conflict" "$work/downloaded"
assert_absent

./install.sh --tools-only
assert_tools_installed
[[ ! -e $work/downloaded ]]
paths=("${tools[@]/#/$destination/}")
inodes=$(stat -c '%n %i' -- "${paths[@]}")
./install.sh --tools-only
[[ $(stat -c '%n %i' -- "${paths[@]}") == "$inodes" && ! -e $work/downloaded ]]

# Start over with the same VM fixture to exercise the fresh streamed path.
rm -- "${paths[@]}"
assert_absent
bash < install.sh
assert_tools_installed
[[ -f $work/downloaded ]]
printf '%s\n' 'Checkout and streamed bootstrap VM acceptance passed.'
