#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        tests/bootstrap-vm.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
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
packages=(jq iproute2 util-linux curl ca-certificates python3 python3-yaml python3-prompt-toolkit python3-croniter acl pigz)
destination=/usr/local/bin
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
        [[ $(runuser -u nobody -- "$destination/$tool" --version) == "$tool · Docker Kit $(<REVISION)" ]]
        runuser -u nobody -- "$destination/$tool" --help | grep -F "Docker Kit $(<REVISION)" >/dev/null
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
cp -r REVISION lib standards "$work/docker-kit-main/"
snapshot() { tar -C "$work" -czf "$work/main.tar.gz" docker-kit-main; }
snapshot
cat > "$work/mock-bin/curl" <<'MOCK'
#!/usr/bin/env bash
set -euo pipefail
[[ $# == 15 && $1 == --disable && ${13} == -o  ]]
case ${15} in
    https://codeload.github.com/bobapplemac/docker-kit/tar.gz/refs/heads/main) file=main ;;
    https://codeload.github.com/bobapplemac/docker-kit/tar.gz/0123456789abcdef0123456789abcdef01234567) file=exact ;;
    *) exit 1 ;;
esac
if (( EUID == 0 )); then touch -- "$KIT_BOOTSTRAP_FIXTURE/downloaded"; fi
cp -- "$KIT_BOOTSTRAP_FIXTURE/$file.tar.gz" "${14}"
MOCK
chmod +x "$work/mock-bin/curl"

head -n -1 install.sh | bash
assert_absent
[[ ! -e $work/downloaded ]]
tar -C "$work" -czf "$work/main.tar.gz" docker-kit-main docker-kit-main/bin/docker-kit
reject bash -s -- --tools-only < install.sh
snapshot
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
output=$(printf '2\n' | script -qec 'cat install.sh | bash' /dev/null)
grep -F 'Verify installation' <<< "$output"
grep -F 'Toolkit commands and prerequisites passed.' <<< "$output"
assert_tools_installed
for package in "${packages[@]}"; do
    [[ $(dpkg-query -W -f='${db:Status-Status}' -- "$package") == installed ]]
done
docker-kit engine install --profile regular --dry-run > "$work/ready-preview"
grep -Fq 'Plan: install' "$work/ready-preview"
[[ ! -x /usr/bin/docker && ! -e /var/lib/docker-kit/host/identity ]]

# Verify readable installation, source isolation, lock and absence of Docker.
state=/var/lib/docker-kit
paths=("${tools[@]/#/$destination/}")
runuser -u nobody -- cat "$state/installed.json" | jq -e '.commit == null and .ruleset and .digest'
reject runuser -u nobody -- cat "$state/tools/integrity.json"
source_dir=$(mktemp -d)
install -m 0644 "$(find standards/examples -name compose.yaml -print -quit)" "$source_dir/compose.yaml"
chmod 755 "$source_dir"
runuser -u nobody -- docker-kit lint --source --strict "$source_dir/compose.yaml"
printf 'services: {web: {image: busybox:1.37}}\n' > "$source_dir/compose.yaml"
runuser -u nobody -- docker-kit show --no-runtime "$source_dir/compose.yaml" | cmp - "$source_dir/compose.yaml"
rm "$source_dir/compose.yaml"
rmdir "$source_dir"
reject flock -s /var/lib ./install.sh --tools-only
reject flock -x /var/lib docker-kit doctor --check

# Start over to exercise the fresh checkout path.
docker-kit uninstall --yes
reject bin/docker-kit engine install --profile regular
mkdir -p "$state"
printf '{}\n' > "$state/installed.json"
reject ./install.sh --tools-only
rm "$state/installed.json"
assert_absent
[[ -f /etc/docker-kit.yaml ]]
rm "$work/downloaded"
./install.sh --tools-only
assert_tools_installed
[[ ! -e $work/downloaded ]]
inodes=$(stat -c '%n %i' -- "${paths[@]}" "$state/installed.json")
after_packages=$(package_status)
./install.sh --tools-only
[[ $(stat -c '%n %i' -- "${paths[@]}" "$state/installed.json") == "$inodes" ]]
[[ $(package_status) == "$after_packages" ]]

# One archive per update. Check mode must never execute a candidate module.
curl_fixture=$destination/curl
[[ ! -e $curl_fixture && ! -L $curl_fixture ]]
install -m 0755 -- "$work/mock-bin/curl" "$curl_fixture"
trap 'rm -f -- "$curl_fixture"; rm -rf -- "$work"' EXIT
echo 'documentation only' > "$work/docker-kit-main/README.md"
tar --format=pax --pax-option=comment=0123456789abcdef0123456789abcdef01234567 \
    -C "$work" -czf "$work/main.tar.gz" docker-kit-main
docker-kit update --check --json | jq -e '.available.commit == "0123456789abcdef0123456789abcdef01234567"'
public=$(mktemp -d)
install -m 0644 "$work/main.tar.gz" "$public/main.tar.gz"
chmod 755 "$public"
runuser -u nobody -- env KIT_BOOTSTRAP_FIXTURE="$public" /usr/local/bin/docker-kit update --check --json |
    jq -e '.update_available == false'
rm "$public/main.tar.gz"
rmdir "$public"
docker-kit update --yes
[[ $(stat -c '%n %i' -- "${paths[@]}" "$state/installed.json") == "$inodes" ]]
cp "$work/main.tar.gz" "$work/baseline"
printf '\nopen("%s/executed","w").close()\n' "$work" >> "$work/docker-kit-main/lib/config.py"
printf '\n# Same revision\n' >> "$work/docker-kit-main/bin/docker-cleanup"
snapshot
docker-kit update --check --json | jq -e '.changed_components == ["bin/docker-cleanup","lib/config.py"]'
[[ ! -e $work/executed ]]
mv "$work/main.tar.gz" "$work/held"
reject docker-kit update --yes
[[ ! -e $work/executed ]]
mv "$work/held" "$work/main.tar.gz"
script -qec 'cat install.sh | bash' /dev/null <<< $'3\nn'
reject script -qec 'cat install.sh | bash' /dev/null <<< $'1\nn'
[[ ! -e $work/executed ]]
reject docker-kit update </dev/null
docker-kit update --yes
[[ -e $work/executed ]]
cmp "$conflict" "$work/docker-kit-main/bin/docker-cleanup"
cp "$work/baseline" "$work/main.tar.gz"
bash -s -- --tools-only < install.sh
assert_tools_installed

# A newer revision on main never authorizes an unattended upgrade during repair.
commit=0123456789abcdef0123456789abcdef01234567
tar --format=pax --pax-option=comment=$commit --transform="s/^docker-kit-main/docker-kit-$commit/" \
    -C "$work" -czf "$work/exact.tar.gz" docker-kit-main
# Reject even a matching commit claim if component hashes differ.
cp -r lib bin "$work/docker-kit-main/"
printf 'r99999\n' > "$work/docker-kit-main/REVISION"
snapshot
docker-kit update --check --json | jq -e --arg rev "$(<REVISION)" \
    '.installed.revision == $rev and .available.revision == "r99999" and .changed_components == ["REVISION"]'
rm "$destination/docker-monitor"
reject docker-kit doctor --repair --yes
[[ ! -e $destination/docker-monitor ]]
cp REVISION "$work/docker-kit-main/"
tar --format=pax --pax-option=comment=$commit --transform="s/^docker-kit-main/docker-kit-$commit/" \
    -C "$work" -czf "$work/exact.tar.gz" docker-kit-main
docker-kit doctor --repair --yes
assert_tools_installed
mv "$work/exact.tar.gz" "$work/held"
rm "$destination/docker-monitor"
reject docker-kit doctor --repair --yes
reject script -qec 'docker-kit doctor --repair' /dev/null <<< ''
[[ ! -e $destination/docker-monitor ]]
script -qec 'docker-kit doctor --repair' /dev/null <<< $'y\ny'
[[ $(docker-kit --version) == *r99999 ]]
mv "$work/held" "$work/exact.tar.gz"
cp "$work/baseline" "$work/main.tar.gz"
docker-kit update --yes
assert_tools_installed

# Isolated future snapshot. Exercise additions, rename, edits and retirement
# without touching the real publication channel.
lib=/usr/local/lib/docker-kit
source_lib=$work/docker-kit-main/lib
for module in obsolete renamed missing edited; do echo 'value = 1' > "$source_lib/$module.py"; done
snapshot
docker-kit update --yes
cp "$work/main.tar.gz" "$work/extended"
printf 'unmanaged\n' > "$lib/operator.txt"
printf '# local\n' >> "$lib/edited.py"
printf '# local\n' >> "$lib/native.py"
rm "$lib/missing.py"
mv "$source_lib/renamed.py" "$source_lib/successor.py"
rm "$source_lib"/{obsolete,edited,missing}.py
printf 'value = 2\n' > "$source_lib/extra.py"
printf '# future\n' >> "$source_lib/native.py"
revision=$(<REVISION)
future="r$((${revision#r} + 1))"
printf '%s\n' "$future" > "$work/docker-kit-main/REVISION"
snapshot
docker-kit update --check --json | jq -e '
    .retired_components == ["lib/edited.py","lib/missing.py","lib/obsolete.py","lib/renamed.py"]
    and .changed_components == ["REVISION","lib/extra.py","lib/native.py","lib/successor.py"]'
ln -s "$work/baseline" "$lib/extra.py"
reject docker-kit update --yes --replace-modified
unlink "$lib/extra.py"
mkfifo "$lib/extra.py"
reject docker-kit update --yes --replace-modified
unlink "$lib/extra.py"
printf '# collision\n' > "$lib/extra.py"
cp "$state/tools/integrity.json" "$work/integrity"
reject docker-kit update --yes
reject script -qec 'docker-kit update' /dev/null <<< n
cmp "$state/tools/integrity.json" "$work/integrity"
grep -Fx '# collision' "$lib/extra.py"
grep -Fx '# local' "$lib/edited.py"
[[ ! -e $lib/successor.py ]]
docker-kit update --yes --replace-modified
for module in obsolete renamed missing edited; do [[ ! -e $lib/$module.py ]]; done
for module in extra successor native; do cmp "$lib/$module.py" "$source_lib/$module.py"; done
jq -e --arg future "$future" '.revision == $future and (.components | has("lib/successor.py") and has("lib/extra.py")
    and (has("lib/renamed.py")|not) and (has("lib/edited.py")|not))' "$state/installed.json"
cmp "$state/installed.json" "$state/tools/integrity.json"
jq -r '.components | to_entries[] | select(.key | startswith("lib/")) |
       .value + "  /usr/local/lib/docker-kit/" + (.key | split("/")[1])' "$state/installed.json" | sha256sum -c -
docker-kit doctor --check
docker-kit show --help >/dev/null
docker-kit lint --source --help >/dev/null
grep -Fx unmanaged "$lib/operator.txt"

# Revert the fixture, then terminate a publisher after its first retirement.
cp "$work/extended" "$work/main.tar.gz"
docker-kit update --yes
sed -i "/print('  Retired', path)/a\\            if Path(__file__).parent != LIB: os.kill(os.getpid(), 9)" "$source_lib/install.py"
snapshot
reject bash -s -- --tools-only < install.sh
[[ -f $state/in-progress.json && ! -e $lib/edited.py ]]
reject docker-kit show --help
reject docker-kit update --check
reject docker-kit doctor --check
cp "$work/extended" "$work/main.tar.gz"
docker-kit doctor --repair --yes
[[ -f $lib/edited.py && ! -e $lib/successor.py && ! -e $lib/extra.py ]]
cp "$work/baseline" "$work/main.tar.gz"
docker-kit update --yes
grep -Fx unmanaged "$lib/operator.txt"
rm "$lib/operator.txt"
tar -xzf "$work/baseline" -C "$work"
rm "$source_lib"/{extra,successor}.py
assert_tools_installed
echo 'Future inventory, explicit replacement, interrupted retirement and rollback passed.'
# A public receipt cannot authorize discarding local implementation edits.
printf '\n# Local change\n' >> "$conflict"
cp "$conflict" "$work/local-edit"
digest=$(sha256sum < "$conflict" | cut -d ' ' -f1)
jq --arg hash "$digest" '.components["bin/docker-cleanup"] = $hash' "$state/installed.json" > "$work/receipt"
cat "$work/receipt" > "$state/installed.json"
reject docker-kit update --yes
reject docker-kit uninstall --yes
reject docker-kit doctor --repair --yes
reject ./install.sh --tools-only </dev/null
cmp "$conflict" "$work/local-edit"
reject script -qec 'cat install.sh | bash -s -- --tools-only' /dev/null <<< ''
cmp "$conflict" "$work/local-edit"
printf 'y\ny\n' | script -qec 'cat install.sh | bash -s -- --tools-only' /dev/null
assert_tools_installed
dpkg --remove acl pigz python3-croniter
reject docker-kit doctor --check
reject docker-kit doctor --json > "$work/without-calendar"
jq -e '(.healthy == false) and (.missing_packages | index("python3-croniter") != null)' "$work/without-calendar"
docker-kit doctor --repair --yes
rm "$destination/docker-monitor"
reject docker-kit doctor --check
docker-kit doctor --repair --yes
docker-kit doctor --json | jq -e '.healthy'
assert_tools_installed

# Stop after the first replacement, then verify recovery with a different candidate.
sed -i '/atomic(path, files\[name\], mode(name))/a\            os.kill(os.getpid(), 9)' "$work/docker-kit-main/lib/install.py"
printf '\n# Mid-flight edit\n' >> "$work/docker-kit-main/bin/docker-kit"
snapshot
reject bash -s -- --tools-only < install.sh
[[ -e $state/in-progress.json ]]
reject docker-kit lint --source --help
reject docker-kit doctor --check
cp "$work/baseline" "$work/main.tar.gz"
docker-kit doctor --repair --yes
[[ ! -e $state/in-progress.json ]]
assert_tools_installed
[[ $(package_status) == "$after_packages" ]]

# Suspicious paths and ownership are never automatic repairs.
mv "$conflict" "$work/owned"
ln -s "$work/owned" "$conflict"
reject ./install.sh --tools-only
unlink "$conflict"
mv "$work/owned" "$conflict"
chown nobody "$conflict"
reject docker-kit update --yes --replace-modified
chown root "$conflict"
docker-kit doctor --check
# Public receipts cannot confer ownership. Damaged protected evidence blocks changes.
cp "$state/tools/integrity.json" "$work/original-ledger"
echo '{}' > "$state/tools/integrity.json"
reject docker-kit doctor --check
reject docker-kit update --yes --replace-modified
cat "$work/original-ledger" > "$state/tools/integrity.json"
printf '# import shadow\\n' > "$lib/yaml.py"
reject docker-kit doctor --check
rm "$lib/yaml.py"
touch "$lib/retired.pyc"
reject docker-kit update --yes --replace-modified
rm "$lib/retired.pyc"
touch "$lib/untrusted.py"
chown nobody "$lib/untrusted.py"
reject docker-kit doctor --check
rm "$lib/untrusted.py"
echo '{}' > "$state/in-progress.json"
chmod 600 "$state/in-progress.json"
reject docker-kit doctor --check
reject docker-kit update --check
rm "$state/in-progress.json"
docker-kit doctor --check
# Simulate a settings edit between the purge preview and approval.
cp /etc/docker-kit.yaml "$work/before-purge"
(
    for ((i=0; i<100; i++)); do
        if grep -q 'Type uninstall' "$work/preview" 2>/dev/null; then break; fi
        sleep 0.1
    done
    echo '# modified concurrently' >> /etc/docker-kit.yaml
    echo uninstall
) | reject timeout 15 script -qefc 'docker-kit uninstall --purge' "$work/preview"
grep -F 'Concurrent change' "$work/preview"
assert_tools_installed
cp "$work/before-purge" /etc/docker-kit.yaml
touch "$state/unknown"
bash -s -- --uninstall --purge --dry-run < install.sh
assert_tools_installed
./install.sh --uninstall --purge --yes
assert_absent
[[ ! -e /etc/docker-kit.yaml && -e $state/unknown ]]
[[ -z $(find "$state" -name "saved-*" -print -quit) ]]
printf '%s\n' 'Streamed and checkout lifecycle, update, interruption, doctor and purge passed.'
