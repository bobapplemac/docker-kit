#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        tests/bootstrap-vm.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Revision:    r3
# Modified:    2026-12-14
# Description: Check streamed and checkout toolkit installation and refresh on a clean VM.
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
packages=(jq iproute2 util-linux curl ca-certificates python3 acl)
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

package_status() {
    local package
    for package in "${packages[@]}"; do
        printf '%s %s\n' "$package" "$(dpkg-query -W -f='${db:Status-Status} ${Version}' -- "$package" 2>/dev/null)"
    done
}

reject() {
    if "$@"; then printf 'Expected installer rejection.\n' >&2; exit 1; fi
}

assert_absent
[[ ! -x /usr/bin/docker && ! -e /var/lib/docker-kit/host/identity ]]
before_packages=$(package_status)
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

if ! command -v jq >/dev/null; then
    reject ./install.sh --dry-run > "$work/missing-preview" 2>&1
    grep -Fq 'Would install missing prerequisites:' "$work/missing-preview"
    grep -Fq 'jq' "$work/missing-preview"
    [[ $(package_status) == "$before_packages" ]]
fi

conflict=$destination/docker-cleanup
printf '#!/bin/sh\nexit 0\n' > "$conflict"
chmod 0755 "$conflict"
before=$(sha256sum < "$conflict")
reject ./install.sh --tools-only
reject bash < install.sh
[[ $(sha256sum < "$conflict") == "$before" && ! -e $destination/docker-host ]]
[[ $(package_status) == "$before_packages" ]]
rm -- "$conflict" "$work/downloaded"
assert_absent

bash < install.sh
assert_tools_installed
[[ -f $work/downloaded ]]
for package in "${packages[@]}"; do
    [[ $(dpkg-query -W -f='${db:Status-Status}' -- "$package") == installed ]]
done
docker-host install --profile regular --dry-run > "$work/ready-preview"
grep -Fq 'Plan: install' "$work/ready-preview"
[[ ! -x /usr/bin/docker && ! -e /var/lib/docker-kit/host/identity ]]

# Start over with the same VM fixture to exercise the fresh checkout path.
paths=("${tools[@]/#/$destination/}")
rm -- "${paths[@]}" "$work/downloaded"
assert_absent
./install.sh --tools-only
assert_tools_installed
[[ ! -e $work/downloaded ]]
inodes=$(stat -c '%n %i' -- "${paths[@]}")
after_packages=$(package_status)
./install.sh --tools-only > "$work/repeat"
[[ $(stat -c '%n %i' -- "${paths[@]}") == "$inodes" && ! -e $work/downloaded ]]
[[ $(package_status) == "$after_packages" ]]
if grep -Fq 'Installing missing Docker Kit prerequisites' "$work/repeat"; then exit 1; fi

# Publish a changed archive on a VM with commands from an older bootstrap.
rm -r -- /var/lib/docker-kit/tools
printf '\n# Updated fixture\n' >> "$work/docker-kit-main/bin/docker-host"
printf '\n# Updated fixture\n' >> "$work/docker-kit-main/bin/docker-cleanup"
tar -C "$work" -czf "$work/main.tar.gz" docker-kit-main/bin
bash < install.sh
cmp -- "$work/docker-kit-main/bin/docker-host" "$destination/docker-host"
cmp -- "$work/docker-kit-main/bin/docker-cleanup" "$destination/docker-cleanup"
[[ ! -x /usr/bin/docker && ! -e /var/lib/docker-kit/host/identity ]]

# A changed local command blocks the entire refresh, even for unrelated tools.
printf '\n# Local edit\n' >> "$destination/docker-cleanup"
before=$(sha256sum < "$destination/docker-cleanup")
reject ./install.sh
[[ $(sha256sum < "$destination/docker-cleanup") == "$before" ]]
cmp -- "$work/docker-kit-main/bin/docker-host" "$destination/docker-host"
install -m 0755 -- "$work/docker-kit-main/bin/docker-cleanup" "$destination/docker-cleanup"
./install.sh
assert_tools_installed
[[ $(package_status) == "$after_packages" ]]
printf '%s\n' 'Checkout and streamed bootstrap installation and refresh passed.'
