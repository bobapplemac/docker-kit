#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        tests/monitor-notify-vm.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Revision:    r1
# Modified:    2026-12-14
# Description: Verify TLS mail delivery, notification retries, and release tags.
# SPDX-License-Identifier: 0BSD
# -----------------------------------------------------------------------------
set -euo pipefail
umask 077
export LC_ALL=C
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
if [[ $# != 1 || $1 != --disposable-vm || $EUID != 0 || $(uname -m) != x86_64 ]] ||
    ! systemd-detect-virt --vm --quiet; then
    printf '%s\n' 'Usage on a fresh disposable Debian amd64 VM: sudo tests/monitor-notify-vm.sh --disposable-vm' >&2
    exit 2
fi

kit=$PWD/bin/docker-monitor
state=/var/lib/docker-kit/monitor
stack=/opt/kit-notify-proof
registry='kit-registry.test:5058'
repo=$registry/kit/app
baseline=$repo:v1.2.9-apache
docker_ca=/etc/docker/certs.d/$registry
skopeo_ca=/etc/containers/certs.d/$registry
[[ ! -e $stack && ! -L $stack && ! -e $state && ! -L $state && ! -e $docker_ca && ! -e $skopeo_ca ]]
if getent hosts kit-registry.test >/dev/null; then exit 1; fi
printf '127.0.0.1 kit-registry.test\n' >> /etc/hosts
work=$(mktemp -d)
registry_pid=''
smtp_pid=''
cleanup() {
    for pid in "$registry_pid" "$smtp_pid"; do
        if [[ -n $pid ]]; then kill "$pid" 2>/dev/null || true; fi
    done
    printf 'Fixture directory: %s\n' "$work"
}
trap cleanup EXIT
reject() {
    if "$@"; then printf 'Expected %s to fail.\n' "$1" >&2; exit 1; fi
}
monitor() { "$kit" updates --config "$1"; }
sent_count() { find "$work/received" -maxdepth 1 -type f -name '*.eml' | wc -l; }
mail_count() { [[ $(sent_count) == "$1" ]]; }

openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj /CN=Docker-Kit-Test-CA \
    -keyout "$work/ca.key" -out "$work/ca.crt" > "$work/openssl.log" 2>&1
openssl req -new -newkey rsa:2048 -nodes -subj /CN=localhost \
    -keyout "$work/tls.key" -out "$work/tls.csr" >> "$work/openssl.log" 2>&1
printf '%s\n' 'subjectAltName=IP:127.0.0.1,DNS:kit-registry.test' 'extendedKeyUsage=serverAuth' > "$work/server.ext"
openssl x509 -req -days 2 -in "$work/tls.csr" -CA "$work/ca.crt" -CAkey "$work/ca.key" \
    -CAcreateserial -extfile "$work/server.ext" -out "$work/tls.crt" >> "$work/openssl.log" 2>&1
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj /CN=Wrong-CA \
    -keyout "$work/wrong.key" -out "$work/wrong.crt" >> "$work/openssl.log" 2>&1
install -d -m 0755 -- "$docker_ca" "$skopeo_ca"
install -m 0644 -- "$work/ca.crt" "$docker_ca/ca.crt"
install -m 0644 -- "$work/ca.crt" "$skopeo_ca/ca.crt"

openssl rand -hex 18 > "$work/registry-password"
htpasswd -iBn fixture < "$work/registry-password" > "$work/htpasswd"
cat > "$work/registry.yml" <<CFG
version: 0.1
log:
  level: error
storage:
  filesystem:
    rootdirectory: $work/store
http:
  addr: 127.0.0.1:5058
  tls:
    certificate: $work/tls.crt
    key: $work/tls.key
auth:
  htpasswd:
    realm: fixture
    path: $work/htpasswd
CFG
docker-registry serve "$work/registry.yml" > "$work/registry.log" 2>&1 &
registry_pid=$!
for _ in {1..30}; do
    if [[ $(curl -s --noproxy kit-registry.test --cacert "$work/ca.crt" -o /dev/null -w '%{http_code}' "https://$registry/v2/") == 401 ]]; then break; fi
    sleep .2
done
export DOCKER_CONFIG=$work/docker
export SSL_CERT_FILE=$work/ca.crt
mkdir -m 0700 "$DOCKER_CONFIG" "$work/received"
docker login --username fixture --password-stdin "$registry" < "$work/registry-password" > "$work/login" 2>&1

openssl rand -hex 18 > "$work/smtp-password"
python3 - "$work" <<'PY' > "$work/smtp.log" 2>&1 &
import hmac
from pathlib import Path
import ssl
import sys
import threading

from aiosmtpd.controller import Controller
from aiosmtpd.smtp import AuthResult

work = Path(sys.argv[1])
password = (work / "smtp-password").read_bytes().strip()


def authenticate(server, session, envelope, mechanism, data):
    if hmac.compare_digest(data.login, b"fixture") and hmac.compare_digest(data.password, password):
        return AuthResult(success=True)
    return AuthResult(success=False, handled=False)


class Store:
    async def handle_DATA(self, server, session, envelope):
        with (work / "smtp-attempts").open("a") as attempts:
            attempts.write("DATA\n")
        if (work / "reject-mail").exists():
            return "451 Temporary fixture failure"
        out = work / "received"
        index = len(list(out.glob("*.eml"))) + 1
        (out / f"{index}.eml").write_bytes(envelope.original_content)
        return "250 Stored"


context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.load_cert_chain(work / "tls.crt", work / "tls.key")
starttls = Controller(Store(), hostname="127.0.0.1", port=5587, tls_context=context,
                      require_starttls=True, auth_required=True, authenticator=authenticate)
implicit = Controller(Store(), hostname="127.0.0.1", port=5465, ssl_context=context,
                      auth_require_tls=False, auth_required=True, authenticator=authenticate)
starttls.start()
implicit.start()
(work / "smtp-ready").touch()
threading.Event().wait()
PY
smtp_pid=$!
for _ in {1..30}; do
    if [[ -e $work/smtp-ready ]]; then break; fi
    sleep .2
done
[[ -e $work/smtp-ready ]]

mkdir -p "$work/root/bin" "$stack"
install -m 0755 /usr/bin/busybox "$work/root/bin/busybox"
publish() {
    local image_tag=$1 platform=${2:-linux/amd64}
    printf '%s\n' "${3:-$image_tag}" > "$work/root/version"
    tar -C "$work/root" -c . | docker import --platform "$platform" - "$repo:$image_tag" >/dev/null
    docker push "$repo:$image_tag" >/dev/null
}
publish v1.2.9-apache linux/amd64 'original deployed image'
publish v1.2.10-apache
publish v1.2.20-apache linux/arm64
publish v1.2.99-fpm
publish v1.2.99-rc.1-apache
publish 1.2.99-apache
publish v01.2.100-apache
publish v1.3.0-apache
publish v2.1.0-apache
docker pull --platform linux/amd64 "$baseline" >/dev/null
cat > "$stack/compose.yaml" <<YAML
name: kit-notify-proof
services:
  app:
    image: $baseline
    platform: linux/amd64
    command: ["/bin/busybox", "sleep", "86400"]
    network_mode: none
    scale: 2
    stop_grace_period: 1s
YAML
docker compose --project-directory "$stack" -f "$stack/compose.yaml" up -d --pull never
printf '{}\n' > "$work/default.json"
monitor "$work/default.json" > "$work/default"
if grep -Fq SUGGEST "$work/default"; then exit 1; fi
mail_count 0

jq -n --arg repo "$repo" --arg ca "$work/ca.crt" --arg password_file "$work/smtp-password" '
    {updates:{
        versions:{policy:"same-minor",variants:["apache"],repositories:[$repo]},
        email:{enabled:true,host:"127.0.0.1",port:5587,tls:"starttls",ca_file:$ca,
            from:"docker-kit@example.test",recipients:["ops@example.test","backup@example.test"],
            username:"fixture",password_file:$password_file}
    }}' > "$work/config.json"
jq --arg ca "$work/wrong.crt" '.updates.email.ca_file=$ca' "$work/config.json" > "$work/untrusted.json"
reject monitor "$work/untrusted.json" > "$work/rejected-tls" 2>&1
grep -Fq 'SMTP delivery failed' "$work/rejected-tls"
[[ ! -e $state/email-delivered.json && ! -e $work/smtp-attempts ]]
mail_count 0
"$kit" outdated > "$work/cached"
grep -Fq -- "-> $repo:v1.2.10-apache" "$work/cached"

touch "$work/reject-mail"
reject monitor "$work/config.json" > "$work/rejected-data" 2>&1
grep -Fq 'SMTP delivery failed' "$work/rejected-data"
[[ ! -e $state/email-delivered.json && $(wc -l < "$work/smtp-attempts") == 1 ]]
mail_count 0
rm -- "$work/reject-mail"
monitor "$work/config.json" > "$work/delivered"
mail_count 1
grep -Fq 'To: ops@example.test,' "$work/received/1.eml"
grep -Fq ' backup@example.test' "$work/received/1.eml"
grep -Fq "Version suggestion: $repo:v1.2.10-apache" "$work/received/1.eml"
grep -Fq "Review: docker buildx imagetools inspect $repo@sha256:" "$work/received/1.eml"
[[ $(grep -Fc 'Version suggestion:' "$work/received/1.eml") == 1 ]]
monitor "$work/config.json" > "$work/deduplicated"
mail_count 1

publish v1.2.11-apache
monitor "$work/config.json" > "$work/new-release"
mail_count 2
grep -Fq "Version suggestion: $repo:v1.2.11-apache" "$work/received/2.eml"
publish v1.2.9-apache linux/amd64 'changed image for the same tag'
monitor "$work/config.json" > "$work/new-digest"
mail_count 3
grep -Fq "Same-tag update: $baseline" "$work/received/3.eml"
if grep -Fq 'Version suggestion:' "$work/received/3.eml"; then exit 1; fi

for policy in same-major latest-stable; do
    jq --arg policy "$policy" '.updates.versions.policy=$policy | .updates.email.enabled=false' \
        "$work/config.json" > "$work/$policy.json"
    monitor "$work/$policy.json" > "$work/$policy"
done
grep -Fq -- "-> $repo:v1.3.0-apache" "$work/same-major"
grep -Fq -- "-> $repo:v2.1.0-apache" "$work/latest-stable"
jq '.updates.versions.variants=[] | .updates.email.enabled=false' "$work/config.json" > "$work/unlisted.json"
monitor "$work/unlisted.json" > "$work/unlisted"
if grep -Fq SUGGEST "$work/unlisted"; then exit 1; fi
mail_count 3

jq '.updates.email.mode="daily"' "$work/config.json" > "$work/daily.json"
monitor "$work/daily.json" > "$work/daily-wait"
mail_count 3
jq '.sent_at -= 86400' "$state/email-delivered.json" > "$state/.fixture-old"
mv -fT -- "$state/.fixture-old" "$state/email-delivered.json"
monitor "$work/daily.json" > "$work/daily-digest"
mail_count 4
grep -Fq 'Same-tag update:' "$work/received/4.eml"
grep -Fq 'Version suggestion:' "$work/received/4.eml"

jq '.updates.email.tls="implicit" | .updates.email.port=5465 | .updates.email.mode="always"' \
    "$work/config.json" > "$work/implicit.json"
monitor "$work/implicit.json" > "$work/implicit"
monitor "$work/implicit.json" > "$work/implicit-repeat"
mail_count 6
publish v1.2.12-apache
jq '.updates.email.exclude.services=["kit-notify-proof/app"]' "$work/config.json" > "$work/excluded.json"
monitor "$work/excluded.json" > "$work/excluded"
grep -Fq -- "-> $repo:v1.2.12-apache" "$work/excluded"
mail_count 6
if grep -Fqf "$work/smtp-password" "$work"/received/*.eml "$work/rejected-tls" "$work/rejected-data" "$work/delivered"; then exit 1; fi
printf '%s\n' 'SMTP delivery, deduplication, and platform-aware version suggestions passed.'
