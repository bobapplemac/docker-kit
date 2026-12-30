# File:        tests/image_vm.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Exercise local image changes, exact-ID restart and image-limited recovery on Debian.
# SPDX-License-Identifier: 0BSD
from contextlib import nullcontext
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root/"lib"))
import backup
import backup_monitor
import images
import manifests
import repository
import yaml

if not (sys.argv[1:] == ["--disposable-vm"] and not os.geteuid() and __debug__
        and subprocess.run(["systemd-detect-virt", "--vm", "--quiet"]).returncode == 0
        and not os.environ.get("DOCKER_HOST") and not os.environ.get("DOCKER_CONTEXT")
        and subprocess.check_output(["docker", "context", "show"]).strip() == b"default"):
    sys.exit("Use an isolated Debian guest and --disposable-vm.")

os.umask(0o077)
base = Path("/opt/kit-image-proof")
base.mkdir()
work = Path(tempfile.mkdtemp(dir="/srv"))
print("Disposable image fixtures", work, flush=True)
kit = root/"bin/docker-kit"
cli = root/"bin/docker-backup"
name = base.name
compose = base/"compose.yaml"
local = base/".docker-kit/config.yaml"
destinations = {k:dict(path=str(work/k),min_free_space=0) for k in ("primary","second","third","limited")}
for entry in destinations.values():
    subprocess.run([sys.executable,"-IB",root/"tests/vault.py","--disposable-vm",entry["path"]],check=True)
local.parent.mkdir()
policy = dict(enabled=True, targets=["primary"], destinations=destinations)
local.write_text(yaml.safe_dump(dict(backup=policy)))
(base/"important").write_text("stack-data")


def run(*args, code=0):
    r = subprocess.run(args,cwd=base,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=120)
    assert r.returncode == code, (args,r.returncode,r.stdout[-600:],r.stderr[-600:])
    return r.stdout.strip()


def docker(*args):
    return run("docker", *args)


def lint(label):
    report = json.loads(run(kit,"lint",".","--for","backup","-j"))
    rt = report["runtime"]
    print(f"{label} · {report['readiness']['backup']} · {rt['changes']} · "
          f"{[(d['comparison'],d['severity']) for d in rt['differences'] if d['comparison']]}")
    assert report["readiness"]["backup"] in ("ready","ready_with_limitations")
    (work/(label+".json")).write_text(json.dumps(report, indent=2))
    return report


def state():
    row, = json.loads(docker("inspect",cid))
    assert row["State"]["Running"] and row["Image"] == original and row["Id"] == cid
    return row["State"]["StartedAt"]


def capture(label, targets, code, fault=None, hot=False):
    policy["mode"] = "hot" if hot else "cold"
    local.write_text(yaml.safe_dump(dict(backup=policy)))
    before = state()
    time.sleep(1.05)  # UTC recovery point filenames have second resolution.
    flags = [flag for key in targets for flag in ("--target", key)]
    print("\nTrial ·",label,flush=True)
    with fault or nullcontext():
        result = backup.main([name,*flags])
    assert result == code, (label,result)
    after = state()
    assert (before == after) == hot
    points = {}
    for key in targets:
        path = sorted((work/key/"stacks"/name).glob("*.json"))[-1]
        data = json.loads(path.read_bytes())
        manifests.validate(data)
        assert data["mode"] == policy["mode"]
        (work/(label+"-"+key+".json")).write_bytes(path.read_bytes())
        points[key] = data
        print("  ",key,path.stem,manifests.coverage(data),list(manifests.coverage_limits(data)))
    print("  Original",cid,original,before,after,flush=True)
    return points


def recipe(image=None, build=False, **extra):
    app = dict(network_mode="none", stop_grace_period="1s", **extra)
    if image:
        app.update(image=image)
    if build:
        app.update(build="./build")
    else:
        app.update(command=["sleep","3600"])
    compose.write_text(yaml.safe_dump(dict(name=name,services=dict(app=app)),sort_keys=False))


def deploy():
    docker("compose","up","-d","--pull","never","--no-build")
    cid = docker("compose","ps","-q","app")
    return cid,docker("inspect","-f","{{.Image}}",cid)


source = "busybox:1.37"
pinned = json.loads(docker("image","inspect",source))[0]
system = images.platform(pinned)
digest = pinned["RepoDigests"][0]
recipe(source)
cid, original = deploy()
baseline = state()
recipe("docker.io/library/"+source)
same = lint("equivalent")["runtime"]
assert not same["changes"] and not same["partial"] and same["considerations"][0]["check"] == "spelling"
alias = "kit-image-proof:alias"
docker("tag",source,alias)
recipe(alias)
diff = lint("alias")["runtime"]
assert diff["changes"] == ["image"] and diff["differences"][0]["facts"] == ["reference"]
docker("stop",cid)
preview = subprocess.run([kit,"show","."],cwd=base,capture_output=True,check=True,timeout=5)
assert preview.stdout == compose.read_bytes() and b"Running deployment differs" not in preview.stderr
docker("start",cid)
baseline = state()
docker("image","rm",alias)
unavailable = lint("missing")["runtime"]
assert unavailable["changes"] == ["image"] and unavailable["partial"]
assert any(d["comparison"]=="local-image" and d["severity"]=="warning" for d in unavailable["differences"])
assert state() == baseline
for ref, label in ((digest,"digest"),(original,"immutable"),(source,"platform")):
    recipe(ref,platform=system)
    cid, original = deploy()
    result = lint(label)["runtime"]
    assert not result["changes"] and not result["partial"],result["differences"]
docker("compose","down")

build = base/"build"
build.mkdir()
shutil.copy("/usr/bin/busybox",build)
(build/"Dockerfile").write_text("FROM scratch\nCOPY busybox /bin/busybox\nCOPY marker /marker\n"
                                'CMD ["/bin/busybox", "sleep", "3600"]\n')
for ref in (None, "kit-image-proof:custom"):
    label = "named" if ref else "generated"
    tag = ref or name+"-app"
    recipe(ref,build=True)
    (build/"marker").write_text(label+"-A")
    docker("compose","build")
    cid, original = deploy()
    baseline = state()
    (build/"marker").write_text(label+"-B")
    assert not lint(label+"-edit")["runtime"]["changes"]
    if ref:
        saved = capture("full",["primary"],0)["primary"]
        assert saved["images"][original]["archived"]
        baseline = state()
    docker("compose","build")
    current = docker("image","inspect","--format","{{.Id}}",tag)
    assert original != current
    observed = lint(label+"-rebuild")
    diff, = [r for r in observed["findings"] if r["check"]=="image"]
    assert "identity" in diff["facts"] and "reference" not in diff["facts"] and diff["deployedId"] == original and diff["localId"] == current
    assert diff["imageReference"] == tag and "reference" in diff
    assert state() == baseline
    inspect = subprocess.run(["docker","image","inspect",original],capture_output=True)
    print("Original image independently inspectable",not inspect.returncode,inspect.stderr.decode().strip())
    if not ref:
        code = 3 if inspect.returncode else 0
        point = capture("rebuilt",["third"],code)["third"]
        assert point["images"][original]["archived"] is (code == 0)
        assert point["compose"]["drift"] is True
        if code == 3:
            assert observed["readiness"]["backup"] == "ready_with_limitations"
            assert point["images"][original]["limitation"] == "unavailable"
            capture("hot",["third"],3,hot=True)
    else:
        no_export = patch.object(images, "export", side_effect=AssertionError("Expected cross-destination reuse"))
        copies = capture("reuse",["primary","second"],0,no_export)
        for key in copies:
            assert copies[key]["images"][original]["archived"]
            run(cli,"verify",name,"--target",key)
        assert docker("image","inspect","--format","{{.Id}}",tag) == current
        if inspect.returncode:
            run("docker","image","inspect",original,code=1)
    docker("cp",cid+":/marker",work/label)
    assert (work/label).read_text() == label+"-A"
    print(f"PASS {label} · {original} → {current} · original rootfs marker retained")
    docker("compose","down")

recipe(source)
cid, original = deploy()
broken = patch.object(images,"export",side_effect=OSError("injected"))
trial = capture("export",["limited"],3,broken)
assert trial["limited"]["images"][original]["limitation"] == "export"
publish = repository.Repository.publish


def transfer(dest, filename, *args):
    if filename.startswith("images/") and dest.path == str(work/"limited"):
        raise OSError("injected")
    return publish(dest,filename,*args)


result = capture("transfer",["primary","limited"],3,patch.object(repository.Repository,"publish",transfer))
assert result["primary"]["images"][original]["archived"]
assert result["limited"]["images"][original]["limitation"] == "transfer"
small = work/"small"
small.mkdir()
run("mount","-t","tmpfs","-o","size=6M,mode=0700","tmpfs",small)
try:
    run(sys.executable,"-IB",root/"tests/vault.py","--disposable-vm",small)
    destinations["small"] = dict(path=str(small),min_free_space=0)
    saved = capture("space",["small"],3)["small"]
    assert saved["images"][original]["limitation"] == "capacity"
    run(cli,"verify",name,"--target","small")
    assert not list((small/"images").glob("*.tar.gz"))
    print("PASS actual image-only capacity refusal with verified stack on 6 MiB tmpfs")
finally:
    run("umount",small)
    destinations.pop("small",None)
    local.write_text(yaml.safe_dump(dict(backup=policy)))
latest = sorted((work/"limited"/"stacks"/name).glob("*.json"))[-1]
run(cli,"verify",name,"--target","limited")
data = json.loads(run(cli,"list",name,"--target","limited","--json"))
latest_record = data["destinations"][0]["records"][0]
assert latest_record["integrity"] == "verified" and latest_record["image_coverage"] == "incomplete"
assert latest_record["limitations"] and latest_record["components"][1]["integrity"] == "unavailable"
status = json.loads(run(cli,"status",name,"--json"))
assert any(r.get("data_preserved") and r.get("image_coverage")=="incomplete" and r["state"]=="partial"
           for r in status["results"])
monitor = backup_monitor.snapshot(repository.Repository(destinations["limited"]))
assert monitor["stacks"][name]["image_incomplete"] and not monitor["stacks"][name]["damaged"]
print("PASS incomplete offline coverage with verified stack integrity, status and monitoring")
source_file = work/"primary"/"images"/(original[7:]+".tar.gz")
with source_file.open("r+b") as stream:
    first = stream.read(1)
    stream.seek(0)
    stream.write(bytes([first[0] ^ 1]))
bad = capture("damage",["primary","third"],3)
assert bad["primary"]["images"][original]["limitation"] == "damaged"
assert bad["third"]["images"][original]["archived"]
assert backup_monitor.snapshot(repository.Repository(destinations["primary"]))["bad_images"]
print("PASS same-size corruption persisted while independent exact-ID export succeeded")
docker("compose","down")
restored = work/"restore"/name
restored.parent.mkdir()
run(root/"bin/docker-restore",latest,restored,"--yes","--no-images")
assert (restored/"important").read_text() == "stack-data"
print("PASS actual data restore from image-incomplete point")
