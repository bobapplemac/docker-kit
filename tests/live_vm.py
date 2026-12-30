# File:        tests/live_vm.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Exercise pre-existing live mount splits and exact-ID recovery inside a disposable guest.
# SPDX-License-Identifier: 0BSD
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import tempfile
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root/"lib"))
import backup
import backup_run
import live_storage
import yaml

if not (sys.argv[1:] == ["--disposable-vm"] and not os.geteuid() and __debug__
        and subprocess.run(["systemd-detect-virt", "--vm", "--quiet"]).returncode == 0
        and not os.environ.get("DOCKER_HOST") and not os.environ.get("DOCKER_CONTEXT")
        and subprocess.check_output(["docker", "context", "show"]).strip() == b"default"):
    sys.exit("Use an isolated Debian guest and --disposable-vm.")

os.umask(0o077)
members = 5
work = Path(tempfile.mkdtemp(dir="/srv"))
base = Path("/opt/kit-live-proof")
base.mkdir()
vault = work/"vault"
subprocess.run([sys.executable, "-IB", root/"tests/vault.py", "--disposable-vm", vault, base], check=True)
local = base/".docker-kit/config.yaml"
policy = yaml.safe_load(local.read_bytes())
policy["backup"].update(targets=["test"], mode="hot")
policy["backup"]["destinations"]["test"]["min_free_space"] = 0
policy["lint"] = {"waivers":{"STOR-04":True}}
blue, green, mounted = [work/p for p in ("blue", "green", "mounted")]
for path in (blue, green, mounted, base/"dir"):
    path.mkdir()
    (path/".online").touch()
(base/"live").symlink_to(mounted)
(base/"link").symlink_to(blue)
(base/"file").write_text("initial")
(base/"secret").write_text("synthetic")
(base/"config").write_text("initial")
policy["directories"] = {"./live":dict(symlink=str(mounted), require_mount=True, canary=".online", backup="symlink")}
local.write_text(yaml.safe_dump(policy))
service = dict(image="busybox:1.37", network_mode="none", command=["sleep","3600"], stop_grace_period="1s")
app = dict(service, volumes=["./dir:/data", "./file:/config:ro", "./link:/link:ro", "./live:/mnt:ro",
                            f"{blue}:/external", dict(type="bind", source="./live/.online", target="/online",
                                                    read_only=True, bind=dict(create_host_path=False))],
           configs=["cfg"], secrets=["sec"])
peer = dict(service, network_mode="service:owner")
model = dict(name=base.name, services=dict(app=app, owner=service, peer=peer,
             manual=dict(service, profiles=["manual"], volumes=["./dir:/alt"]), idle=service.copy()),
             configs={"cfg":dict(file="./config")}, secrets={"sec":dict(file="./secret")})
(base/"compose.yaml").write_text(yaml.safe_dump(model, sort_keys=False))


def cmd(*args):
    return subprocess.check_output(args, text=True, cwd=base, timeout=90).strip()


def state():
    ids = cmd("docker", "ps", "-aq", "--no-trunc", "--filter", "label=com.docker.compose.project="+base.name).split()
    assert len(ids) == members
    return {r["Id"]:(r["State"]["Status"], r["State"]["StartedAt"]) for r in
            json.loads(cmd("docker", "inspect", *ids))}


def attempt(label, *, valid=False, cold=True, dry=False, expected="blocked"):
    before = state()
    points = set((vault/"stacks"/base.name).glob("*"))
    calls = []
    original = backup_run.action

    def act(verb, ids):
        calls.append((verb, list(ids)))
        assert valid and not dry and cold, (label, verb)
        original(verb, ids)

    if not valid and expected:
        check = subprocess.run([root/"bin/docker-kit","lint",".","--for","backup","-j"],cwd=base,
                               stdout=subprocess.PIPE,timeout=45)
        report = json.loads(check.stdout)
        assert report["readiness"]["backup"] == expected, (label, report["prerequisites"])
        assert any(r["check"] == "live-storage" and r["status"] != "pass" for r in report["prerequisites"])
        if expected == "blocked":
            finding = next(r for r in report["findings"] if r["check"] == "live-storage")
            assert finding["bind"]["host"] and finding["bind"]["target"] and "restart" in finding["action"]
    flags = (["--cold"] if cold else []) + (["--dry-run"] if dry else [])
    with patch.object(backup_run,"action",act), contextlib.redirect_stdout(io.StringIO()) as log, (
            contextlib.redirect_stderr(log)):
        rc = backup.main([base.name,"--max-size","10G",*flags])
    after = state()
    assert rc == (0 if valid else 5), (label, rc, log.getvalue())
    assert before.keys() == after.keys()
    if valid and cold and not dry:
        running = {i for i in before if before[i][0]=="running"}
        for action in ("start","stop"):
            assert sorted(i for a,ids in calls if a==action for i in ids)==sorted(running)
        assert all(after[k][0]=="running" and after[k]!=before[k] if k in running else
                   after[k]==before[k] for k in before)
    else:
        assert before == after and not calls
    new = set((vault/"stacks"/base.name).glob("*")) - points
    assert len(new) == (2 if valid and not dry else 0)
    print(f"PASS {label} · exit {rc} · lifecycle calls {len(calls)} · new files {len(new)}"
          f" · original IDs {len(before)} · start times unchanged {before == after}", flush=True)
    if not valid:
        print("  "+" ".join(line for line in log.getvalue().splitlines() if "Live storage" in line))


cmd("mount", "--bind", blue, mounted)
cmd("docker","compose","--profile","manual","up","-d","--pull","never")
cmd("docker","compose","stop","idle")
attempt("stable hot", valid=True, cold=False)
time.sleep(1.05)  # Recovery point names have second precision.
(base/"file").write_text("in-place change")
attempt("in-place + manual profile + shared namespace + stopped service", valid=True)
for key in ("file","config","secret"):
    (base/"new").write_text("replacement")
    (base/"new").replace(base/key)
    attempt("atomic "+key)
    cmd("docker", "compose", "restart", "-t", "1", "app")
(base/"link").unlink()
(base/"link").symlink_to(green)
attempt("redirected symlink", dry=True)
attempt("redirected symlink")
attempt("redirected symlink hot", cold=False)
(base/"link").unlink()
(base/"link").symlink_to(blue)
(base/"dir").rename(base/"old")
(base/"dir").mkdir()
attempt("replaced directory")
(base/"dir").rmdir()
(base/"old").rename(base/"dir")
cmd("umount",mounted)
cmd("mount","--bind",green,mounted)
attempt("replacement with valid canary")
cmd("umount",mounted)
cmd("mount","--bind",blue,mounted)
# The same object is again bound before inspection. A remount *during*
# capture is covered by recovery_vm.py's unique mount generation test.
attempt("same object before inspection", valid=True, dry=True)
(mounted/"nested").mkdir()
cmd("mount","--bind",green,mounted/"nested")
attempt("unexpected nested mount under external data")
cmd("umount",mounted/"nested")
with patch.object(live_storage, "process", side_effect=PermissionError):
    attempt("inaccessible process", expected=None)
with patch.object(live_storage, "process", side_effect=ProcessLookupError):
    attempt("process vanished", cold=False, expected=None)
verify = live_storage.verify


def fail_final(row, layout, **options):
    if row["Id"] in layout.live:
        raise live_storage.Mismatch("Late mismatch.")
    verify(row,layout,**options)


with patch.object(live_storage,"verify", fail_final):
    attempt("final guard", expected=None)
post_seen = 0


def fail_post(row, layout, **options):
    global post_seen
    if row["Id"] in layout.live and row["Config"]["Labels"]["com.docker.compose.service"] == "app":
        post_seen += 1
        if post_seen > 1:
            raise live_storage.Mismatch("Hot storage changed.")
    verify(row,layout,**options)


with patch.object(live_storage,"verify", fail_post):
    attempt("hot post-capture guard", cold=False, expected=None)
    assert post_seen == 2
# Existing replica consumes blue. An added replica sees a different host object.
blue.rename(work/"original")
blue.mkdir()
cmd("docker","compose","up","-d","--no-recreate","--scale","app=2","--pull","never")
# Keep the inventory size explicit as this is now a six-member project.
members = 6
attempt("one stale replica with excluded external data")
cmd("docker","compose","--profile","manual","down","-t","1")
cmd("umount",mounted)
base.rename(work/"tested")
print("PASS live storage and cold recovery")
