#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        tests/bootstrap-vm.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Revision:    r8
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

tools=(docker-kit docker-cleanup docker-backup docker-restore docker-monitor)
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
[[ $# == 13 && $1 == --disable && ${11} == -o && ${13} == https://codeload.github.com/bobapplemac/docker-kit/tar.gz/refs/heads/main ]]
touch -- "$KIT_BOOTSTRAP_FIXTURE/downloaded"
cp -- "$KIT_BOOTSTRAP_FIXTURE/main.tar.gz" "${12}"
MOCK
chmod +x "$work/mock-bin/curl"

head -n -1 install.sh | bash
assert_absent
[[ ! -e $work/downloaded ]]
reject ./install.sh --tools-only --profile regular
assert_absent

if ! command -v jq >/dev/null; then
    reject ./install.sh --with-engine --dry-run > "$work/missing-preview" 2>&1
    grep -Fq 'Install the prerequisite: jq' "$work/missing-preview"
    [[ $(package_status) == "$before_packages" ]]
fi

conflict=$destination/docker-cleanup
printf '#!/bin/sh\nexit 0\n' > "$conflict"
chmod 0755 "$conflict"
before=$(sha256sum < "$conflict")
reject ./install.sh --tools-only
reject bash < install.sh
[[ $(sha256sum < "$conflict") == "$before" && ! -e $destination/docker-kit ]]
[[ $(package_status) == "$before_packages" ]]
rm -- "$conflict" "$work/downloaded"
assert_absent

bash < install.sh > "$work/noninteractive"
assert_tools_installed
grep -Fq 'To configure Docker Engine, run sudo docker-kit engine install.' "$work/noninteractive"
[[ -f $work/downloaded ]]
output=$(printf '\n' | script -qec 'cat install.sh | bash' /dev/null)
grep -F 'Install Docker Engine now? [y/N]' <<< "$output"
grep -F 'Docker Engine setup skipped.' <<< "$output"
assert_tools_installed
for package in "${packages[@]}"; do
    [[ $(dpkg-query -W -f='${db:Status-Status}' -- "$package") == installed ]]
done
docker-kit engine install --profile regular --dry-run > "$work/ready-preview"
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

# Publish a changed archive after the bootstrap has recorded the installed commands.
printf '\n# Updated fixture\n' >> "$work/docker-kit-main/bin/docker-kit"
printf '\n# Updated fixture\n' >> "$work/docker-kit-main/bin/docker-cleanup"
tar -C "$work" -czf "$work/main.tar.gz" docker-kit-main/bin
bash < install.sh
cmp -- "$work/docker-kit-main/bin/docker-kit" "$destination/docker-kit"
cmp -- "$work/docker-kit-main/bin/docker-cleanup" "$destination/docker-cleanup"
[[ ! -x /usr/bin/docker && ! -e /var/lib/docker-kit/host/identity ]]

# A changed local command blocks the entire refresh, even for unrelated tools.
printf '\n# Local edit\n' >> "$destination/docker-cleanup"
before=$(sha256sum < "$destination/docker-cleanup")
reject ./install.sh
[[ $(sha256sum < "$destination/docker-cleanup") == "$before" ]]
cmp -- "$work/docker-kit-main/bin/docker-kit" "$destination/docker-kit"
install -m 0755 -- "$work/docker-kit-main/bin/docker-cleanup" "$destination/docker-cleanup"
./install.sh
assert_tools_installed
[[ $(package_status) == "$after_packages" ]]
printf '%s\n' 'Checkout and streamed bootstrap installation and refresh passed.'

# The installed command uses a fixed PATH and downloads a single snapshot.
curl_fixture=$destination/curl
[[ ! -e $curl_fixture && ! -L $curl_fixture ]]
cat > "$work/update-curl" <<'MOCK'
#!/usr/bin/env bash
set -euo pipefail
[[ $# == 13 && $1 == --disable && ${11} == -o &&
    ${13} == https://codeload.github.com/bobapplemac/docker-kit/tar.gz/refs/heads/main ]]
printf 'download\n' >> "$KIT_BOOTSTRAP_FIXTURE/downloads"
cp -- "$KIT_BOOTSTRAP_FIXTURE/update.tar.gz" "${12}"
MOCK
install -m 0755 -- "$work/update-curl" "$curl_fixture"
trap 'rm -f -- "$curl_fixture"; rm -rf -- "$work"' EXIT

# Only the downloaded executable can leave the marker. Check mode never executes it.
awk 'NR == 2 {print "touch -- \"$KIT_BOOTSTRAP_FIXTURE/update-installer-ran\""} 1' bin/docker-kit |
    sed 's/^# Revision:    r[0-9]\+$/# Revision:    r900/' > "$work/docker-kit-main/bin/docker-kit"
tar -C "$work" -czf "$work/update.tar.gz" docker-kit-main
state=/var/lib/docker-kit/tools
before=$(sha256sum -- "${paths[@]}" "$state"/*.sha256)
docker-kit update --check > "$work/check"
grep -Eq '^docker-kit: r[0-9]+ -> r900 \(differs from main\)$' "$work/check"
grep -Eq '^docker-cleanup: (r[0-9]+) -> \1 \(differs from main\)$' "$work/check"
grep -Eq '^docker-monitor: (r[0-9]+) -> \1 \(current\)$' "$work/check"
[[ $(sha256sum -- "${paths[@]}" "$state"/*.sha256) == "$before" ]]
[[ ! -e $work/update-installer-ran ]]

mv -- "$work/update.tar.gz" "$work/held.tar.gz"
reject docker-kit update
[[ $(sha256sum -- "${paths[@]}" "$state"/*.sha256) == "$before" ]]
[[ ! -e $work/update-installer-ran ]]
mv -- "$work/held.tar.gz" "$work/update.tar.gz"

printf '\n# Local edit\n' >> "$conflict"
before=$(sha256sum -- "${paths[@]}" "$state"/*.sha256)
reject docker-kit update
[[ $(sha256sum -- "${paths[@]}" "$state"/*.sha256) == "$before" ]]
install -m 0755 -- bin/docker-cleanup "$conflict"
rm -- "$destination/docker-restore"
docker-kit update --check > "$work/check"
grep -Eq '^docker-restore: missing -> r[0-9]+ \(missing\)$' "$work/check"

: > "$work/downloads"
docker-kit update > "$work/summary"
[[ $(wc -l < "$work/downloads") == 1 && -f $work/update-installer-ran ]]
grep -Fx "Updated docker-kit ($(awk '/^# Revision:/ {print $3}' bin/docker-kit) -> r900)." "$work/summary"
cleanup_revision=$(awk '/^# Revision:/ {print $3}' bin/docker-cleanup)
grep -Fx "Updated docker-cleanup ($cleanup_revision -> $cleanup_revision, contents changed)." "$work/summary"
grep -Fx "Installed docker-restore (missing -> $(awk '/^# Revision:/ {print $3}' bin/docker-restore))." "$work/summary"
[[ $(grep -Ec '^(Updated|Installed) ' "$work/summary") == 3 ]]
if grep -Fq 'already current' "$work/summary"; then exit 1; fi
for tool in "${tools[@]}"; do cmp -- "$work/docker-kit-main/bin/$tool" "$destination/$tool"; done
inodes=$(stat -c '%n %i' -- "${paths[@]}")
docker-kit update > "$work/summary"
grep -Fx 'All Docker Kit scripts are already current.' "$work/summary"
if grep -Eq '^(Updated|Installed) ' "$work/summary"; then exit 1; fi
[[ $(stat -c '%n %i' -- "${paths[@]}") == "$inodes" ]]
docker-kit update --check > "$work/check"
if grep -Evq ' \(current\)$' "$work/check"; then exit 1; fi
[[ $(wc -l < "$work/check") == "${#tools[@]}" ]]
[[ ! -x /usr/bin/docker && ! -e /var/lib/docker-kit/host/identity ]]
[[ $(package_status) == "$after_packages" ]]
docker-kit doctor > "$work/doctor"
grep -F 'Toolkit commands and prerequisites passed.' "$work/doctor"
rm -- "$destination/docker-monitor"
reject docker-kit doctor > "$work/doctor"
grep -F 'Missing toolkit command' "$work/doctor"
docker-kit repair --dry-run > "$work/repair"
grep -F 'Would refresh the toolkit' "$work/repair"
[[ ! -e $destination/docker-monitor ]]
docker-kit repair
cmp -- "$work/docker-kit-main/bin/docker-monitor" "$destination/docker-monitor"
docker-kit doctor
printf '%s\n' 'Self-update, check, and toolkit repair passed.'
