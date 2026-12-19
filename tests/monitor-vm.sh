#!/usr/bin/env bash
# -----------------------------------------------------------------------------
# File:        tests/monitor-vm.sh
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Verify Compose health, scheduled checks, and real Kuma pushes.
# SPDX-License-Identifier: 0BSD
# -----------------------------------------------------------------------------
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
if [[ $# != 1 || $1 != --disposable-vm || $EUID != 0 ]] || ! systemd-detect-virt --vm --quiet; then
    printf '%s\n' 'Usage on a fresh disposable Debian VM: sudo tests/monitor-vm.sh --disposable-vm' >&2
    exit 2
fi

kit=$PWD/bin/docker-monitor
stack=/opt/docker-kit-health-proof
missing_stack=/opt/.docker-kit-health-proof-missing
work=$(mktemp -d)
state=/var/lib/docker-kit/monitor
cron_file=/etc/cron.d/docker-kit-monitor-vm
wrapper=/usr/local/bin/docker
image='kit-monitor-fixture:local'
kuma='kit-monitor-vm-kuma'
[[ ! -e $stack && ! -e $missing_stack && ! -L $missing_stack && ! -e $state &&
   ! -e $cron_file && ! -L $cron_file && ! -e $wrapper && ! -L $wrapper ]]
if docker container inspect "$kuma" >/dev/null 2>&1 || docker image inspect "$image" >/dev/null 2>&1; then exit 1; fi
trap 'rm -f -- "$cron_file" "$wrapper"; printf "Fixture directory: %s\n" "$work"' EXIT
compose() { docker compose --project-directory "$stack" --file "$stack/compose.yaml" "$@"; }
monitor() { "$kit" "$1" --config "$work/config.json"; }
reject() {
    if "$@"; then printf 'Unexpected success for %s\n' "$*" >&2; exit 1; fi
}
wait_state() {
    local format=$1 id=$2 wanted=$3
    for _ in {1..40}; do
        if [[ $(docker inspect -f "$format" "$id") == "$wanted" ]]; then return; fi
        sleep 0.25
    done
    printf 'Timed out waiting for %s\n' "$wanted" >&2
    return 1
}

mkdir -p "$work/rootfs/bin" "$work/kuma" "$stack/probes"
install -m 0755 /usr/bin/busybox "$work/rootfs/bin/busybox"
tar -C "$work/rootfs" -c . | docker import - "$image" >/dev/null
printf '%s\n' '{"type":"sqlite"}' > "$work/kuma/db-config.json"
docker image inspect louislam/uptime-kuma:2 >/dev/null
docker run -d --name "$kuma" --pull never -p 127.0.0.1:3002:3001 \
    --mount "type=bind,src=$work/kuma,dst=/app/data" louislam/uptime-kuma:2 >/dev/null
for _ in {1..30}; do
    if curl -fsS -o /dev/null http://127.0.0.1:3002/ 2>/dev/null; then break; fi
    sleep 1
done

# Create actual Push monitors in this disposable Kuma instance only.
python3 - "$work" <<'PY'
import json
from pathlib import Path
import secrets
import sys

import socketio

work = Path(sys.argv[1])
base = "http://127.0.0.1:3002"
client = socketio.Client()
client.connect(base, transports=["polling"], wait_timeout=10)
password = "Fixture!" + secrets.token_urlsafe(24)
assert client.call("setup", ("monitor-fixture", password), timeout=10)["ok"], "Kuma setup failed"
assert client.call("login", {"username": "monitor-fixture", "password": password}, timeout=10)["ok"], "Kuma login failed"

pushers = []
for name, include, exclude in (
    ("host", {}, {}),
    ("plain", {"services": ["docker-kit-health-proof/plain"]}, {}),
    ("filtered", {"stacks": ["docker-kit-health-proof"]}, {"services": ["docker-kit-health-proof/web"]}),
    ("named", {"containers": ["docker-kit-health-proof-plain-2"]}, {}),
):
    token = secrets.token_hex(12)
    monitor = {
        "name": name, "type": "push", "interval": 180, "retryInterval": 180,
        "maxretries": 0, "active": True, "accepted_statuscodes": ["200-299"],
        "notificationIDList": {}, "conditions": [], "kafkaProducerBrokers": [],
        "kafkaProducerSaslOptions": {}, "rabbitmqNodes": [], "pushToken": token,
    }
    assert client.call("add", monitor, timeout=10)["ok"], "Kuma monitor creation failed"
    pushers.append({"name": name, "url": f"{base}/api/push/{token}", "include": include, "exclude": exclude})
client.disconnect()
config = {"health": {
    "jobs": ["docker-kit-health-proof/init"],
    "exclude": {"services": ["docker-kit-health-proof/ignored"]},
    "pushers": pushers,
}}
(work / "config.json").write_text(json.dumps(config), encoding="utf-8")
PY

beat() {
    python3 - "$work/kuma/kuma.db" "$@" <<'PY'
import sqlite3
import sys

path, name, expected, text = sys.argv[1:]
with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as db:
    beat = db.execute("""
        SELECT heartbeat.status, heartbeat.msg FROM heartbeat
        JOIN monitor ON monitor.id = heartbeat.monitor_id WHERE monitor.name = ?
        ORDER BY heartbeat.id DESC LIMIT 1
    """, (name,)).fetchone()
assert beat and beat[0] == int(expected) and text in beat[1], (name, beat)
PY
}

cat > "$stack/compose.yaml" <<'YAML'
name: docker-kit-health-proof
services:
  web:
    image: kit-monitor-fixture:local
    depends_on:
      init:
        condition: service_completed_successfully
    command: ["/bin/busybox", "sleep", "86400"]
    stop_grace_period: 1s
    network_mode: none
    healthcheck:
      test: ["CMD", "/bin/busybox", "test", "-f", "/probes/up"]
      interval: 1s
      retries: 1
      start_period: 30s
    volumes: ["./probes:/probes:ro"]
  plain:
    image: kit-monitor-fixture:local
    command: ["/bin/busybox", "sleep", "86400"]
    network_mode: none
    restart: unless-stopped
    stop_grace_period: 1s
    scale: 2
  init:
    image: kit-monitor-fixture:local
    command: ["/bin/busybox", "sh", "-c", "if /bin/busybox test -f /probes/job-fail; then exit 7; fi"]
    network_mode: none
    volumes: ["./probes:/probes:ro"]
  ignored:
    image: kit-monitor-fixture:local
    command: ["/bin/busybox", "false"]
    network_mode: none
  flap:
    image: kit-monitor-fixture:local
    command: ["/bin/busybox", "false"]
    network_mode: none
    restart: always
    healthcheck:
      disable: true
    profiles: ["chaos"]
YAML

compose up -d --pull never
web=$(compose ps -q web)
job=$(compose ps -aq init)
wait_state '{{.State.Status}}' "$job" exited
monitor status > "$work/status"
grep -Fq 'starting within grace' "$work/status"
grep -Fq 'running without healthcheck' "$work/status"
grep -Fq 'WARN LIFE-01 docker-kit-health-proof/plain' "$work/status"
grep -Eq '^SKIP .*one-shot completed' "$work/status"
jq 'del(.health.jobs)' "$work/config.json" > "$work/inferred.json"
"$kit" status --config "$work/inferred.json" > "$work/inferred"
grep -Eq '^SKIP .*init .*one-shot completed' "$work/inferred"
if grep -Eq '^WARN LIFE-01 .*/(init|web)' "$work/inferred"; then exit 1; fi
if grep -Eq 'docker-kit-health-proof/(ignored|flap)' "$work/status"; then exit 1; fi
[[ ! -e $state ]]
jq '.health.startup_grace_seconds=0' "$work/config.json" > "$work/no-grace.json"
reject "$kit" status --config "$work/no-grace.json" > "$work/expired"
grep -Fq 'startup grace expired' "$work/expired"

touch "$stack/probes/up"
wait_state '{{.State.Health.Status}}' "$web" healthy
monitor health > "$work/initial"
beat host 1 '3 up | 1 completed jobs ignored'
beat plain 1 '2 up |'
beat filtered 1 '2 up |'
beat named 1 '1 up |'
test -f "$state/health-expected.json"
stat -c '%a' "$state/health-expected.json" | grep -Fxq 600

# Only check the Docker-declared health; changing the probe produces real DOWN.
rm -- "$stack/probes/up"
wait_state '{{.State.Health.Status}}' "$web" unhealthy
reject monitor health > "$work/unhealthy"
beat host 0 'docker-kit-health-proof/web (docker-kit-health-proof-web-1): health unhealthy'
beat plain 1 '2 up |'
beat filtered 1 '2 up |'

touch "$stack/probes/up"
wait_state '{{.State.Health.Status}}' "$web" healthy
docker pause "$web" >/dev/null
reject monitor status > "$work/paused"
grep -Fq 'container paused' "$work/paused"
docker unpause "$web" >/dev/null
compose stop web
reject monitor status > "$work/stopped"
grep -Fq 'container exited' "$work/stopped"
compose rm -f web
reject monitor health > "$work/removed"
beat host 0 'docker-kit-health-proof/web: expected 1, found 0 containers'
compose up -d --pull never web
web=$(compose ps -q web)
wait_state '{{.State.Health.Status}}' "$web" healthy
docker rm -f docker-kit-health-proof-plain-2 >/dev/null
reject monitor health > "$work/replica"
beat host 0 'docker-kit-health-proof/plain: expected 2, found 1 containers'
beat named 0 'docker-kit-health-proof-plain-2: selected container is missing'
compose up -d --pull never plain

touch "$stack/probes/job-fail"
compose up -d --pull never --force-recreate init
job=$(compose ps -aq init)
wait_state '{{.State.Status}}' "$job" exited
reject monitor status > "$work/job"
grep -Fq 'one-shot exit 7' "$work/job"
rm -- "$stack/probes/job-fail"
compose up -d --pull never --force-recreate init

printf '%s\n' 'COMPOSE_PROFILES=chaos' > "$stack/.env"
compose up -d --pull never flap
flap=$(compose ps -aq flap)
wait_state '{{.State.Status}}' "$flap" restarting
# A flapping container can briefly be running when the monitor samples it.
for _ in {1..10}; do
    if ! monitor status > "$work/flap" && grep -Fq 'container restarting' "$work/flap"; then break; fi
    sleep 0.25
done
grep -Fq 'container restarting' "$work/flap"
compose stop flap
rm -- "$stack/.env"
reject monitor status > "$work/manual-profile"
grep -Fq 'DOWN docker-kit-health-proof/flap' "$work/manual-profile"
grep -Fq 'WARN LIFE-01 docker-kit-health-proof/flap | Deployed health check is disabled.' "$work/manual-profile"
compose --profile chaos rm -f flap
monitor status > "$work/without-profile"
if grep -Fq 'docker-kit-health-proof/flap' "$work/without-profile"; then exit 1; fi

# Break just Docker inventory, keeping Kuma alive on the same test host.
cat > "$wrapper" <<'WRAPPER'
#!/usr/bin/env bash
if [[ ${KIT_MONITOR_TEST_FAIL:-} == 1 && ${3:-} == container && ${4:-} == ls ]]; then exit 42; fi
exec /usr/bin/docker "$@"
WRAPPER
chmod 0755 "$wrapper"
export KIT_MONITOR_TEST_FAIL=1
reject monitor health > "$work/docker-failed"
unset KIT_MONITOR_TEST_FAIL
beat host 0 'Docker inventory unavailable'
beat plain 0 'Docker inventory unavailable'

# Bad endpoints fail independently. Secrets stay out of monitor logs.
jq '.health.pushers |= ([{name:"bad", url:"http://127.0.0.1:1/api/push/fixture-secret-do-not-print"}] + .)' \
    "$work/config.json" > "$work/bad.json"
reject "$kit" health --config "$work/bad.json" > "$work/delivery" 2>&1
grep -Fq 'Kuma push failed for bad' "$work/delivery"
grep -Fq 'Pushed plain up' "$work/delivery"
if grep -Fq 'fixture-secret-do-not-print' "$work/delivery"; then exit 1; fi
jq '.health.pushers[0].url += "\nfixture-invalid-url"' "$work/config.json" > "$work/bad-url.json"
reject "$kit" health --config "$work/bad-url.json" > "$work/config-error" 2>&1
grep -Fq 'Invalid monitor config' "$work/config-error"
jq -r '.health.pushers[].url | split("/") | last' "$work/config.json" > "$work/tokens"
if grep -Fqf "$work/tokens" "$work/delivery" "$work/initial" "$work/unhealthy" "$work/config-error"; then exit 1; fi

mv -T "$stack/compose.yaml" "$stack/compose.fixture"
printf '%s\n' 'services: [' > "$stack/compose.yaml"
reject monitor health > "$work/invalid-compose"
beat host 0 'docker-kit-health-proof: cannot render compose.yaml'
mv -T "$stack/compose.fixture" "$stack/compose.yaml"

mv -T "$stack" "$missing_stack"
reject monitor health > "$work/missing-status"
beat host 0 'docker-kit-health-proof: missing regular compose.yaml'
beat plain 0 'docker-kit-health-proof: missing regular compose.yaml'
mv -T "$missing_stack" "$stack"
monitor status > "$work/restored"

# Hold the health lock and verify a second run makes no pushes.
(
    exec {lock_fd}<"$state"
    flock -xn "$lock_fd"
    reject monitor health > "$work/lock" 2>&1
)
grep -Fq 'Another health run is active' "$work/lock"

systemctl start cron
printf '* * * * * root %q health --config %q > %q 2>&1\n' \
    "$kit" "$work/config.json" "$work/cron.log" > "$cron_file"
chmod 0644 "$cron_file"
for _ in {1..75}; do
    if [[ -f $work/cron.log ]] && grep -Fq 'Pushed host up' "$work/cron.log"; then break; fi
    sleep 1
done
grep -Fq 'Pushed host up' "$work/cron.log"
beat host 1 '3 up | 1 completed jobs ignored'
printf '%s\n' 'Compose health, real Kuma pushes, and cron VM acceptance passed.'
