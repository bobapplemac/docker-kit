# File:        tests/recovery_vm.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Real Docker stop and recovery fault injection in an isolated guest.
# SPDX-License-Identifier: 0BSD
import contextlib
import io
import os
from pathlib import Path
import signal
import subprocess
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"lib"))
import backup
import backup_run
from stack_archive import Inventory

if not (len(sys.argv) == 3 and sys.argv[1] == "--disposable-vm" and not os.geteuid()
        and subprocess.run(["systemd-detect-virt", "--vm", "--quiet"]).returncode == 0):
    sys.exit("Run via tests/backup-scope-vm.sh inside a disposable VM.")
base = Path("/opt/kit-scope-proof")
work = Path(sys.argv[2])
store = base/"store"
archive = work/"vault/stacks"/base.name
data = base/"data/covered"
action = backup_run.action
capture = Inventory.capture
backup_run.signals()


def cmd(*args):
    return subprocess.check_output(args, text=True, cwd=base).strip()


ident = cmd("docker", "compose", "ps", "-q", "app")
assert ident


def trial(kind):
    starts = []
    before = set(archive.iterdir())

    nested = store/"database"
    if kind == "child-loss":
        nested.mkdir()
        cmd("mount","--bind",work/"other",nested)
        # Newly mounted on the host only. Confirm preflight refusal, then
        # deliberately attach it before testing loss *during* downtime.
        with patch.object(backup_run, "action", side_effect=AssertionError("unexpected downtime")):
            assert backup.main([str(base), "--max-size", "3M"]) == 5
        assert set(archive.iterdir()) == before
        cmd("docker", "restart", "-t", "1", ident)

    def disrupt(verb, ids):
        if verb == "start":
            starts.extend(ids)
        action(verb, ids)
        if verb == "stop":
            if kind == "child-loss":
                cmd("umount",nested)
            elif kind == "outside-restart":
                cmd("docker","start",ident)
                cmd("docker","stop",ident)
            elif kind == "remount":
                cmd("umount", store)
                cmd("mount", "--bind", work/"external", store)
            elif kind == "canary":
                (store/".online").rename(store/"offline")
            elif kind == "normal":
                with data.open("ab") as file:
                    file.write(b"checkpoint")
            elif kind == "size":
                with data.open("ab") as file:
                    file.truncate(4<<20)
            elif kind == "partial":
                raise OSError("Injected failure after a real stop.")
            elif kind == "scope":
                (base/"surprise").symlink_to(data)
            elif kind == "replace":
                cmd("docker", "rm", ident)
                cmd("docker", "compose", "create", "--pull", "never")

    def record(*args):
        if kind == "interrupt":
            os.kill(os.getpid(), signal.SIGTERM)
        if kind == "loss":
            cmd("umount", store)
            raise OSError("Unmounted")
        if kind == "tar":
            raise OSError("Compression failed.")
        return capture(*args)

    with (patch.object(backup_run, "action", disrupt), patch.object(Inventory, "capture", record),
            contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(out)):
        try:
            rc = backup.main([str(base), "--max-size", "3M"])
        except backup_run.Interrupted as exc:
            rc = exc.code
    refused = kind in ("loss", "remount", "canary", "replace", "child-loss", "outside-restart")
    assert starts == ([] if refused else [ident]), (kind, starts, out.getvalue())
    assert (rc == 0) == (kind == "normal"), (kind, rc, out.getvalue())
    if kind == "interrupt":
        assert rc == 143
    if kind != "normal":
        assert set(archive.iterdir()) == before
    if kind == "child-loss":
        nested.rmdir()
    elif kind == "loss":
        cmd("mount", "--bind", work/"external", store)
    elif kind == "canary":
        (store/"offline").rename(store/".online")
    elif kind == "size":
        with data.open("ab") as file:
            file.truncate(2<<20)
    elif kind == "scope":
        (base/"surprise").unlink()
    if refused and kind != "replace":
        assert cmd("docker", "inspect", "-f", "{{.State.Status}}", ident) == "exited"
        assert os.path.ismount(store) or cmd("mountpoint", "-q", store) == ""
        assert (store/".online").is_file() and store.samefile(work/"external")
        action("start", [ident])
    print(f"PASS {kind} · exit {rc} · attempted recovery starts {len(starts)}")


for name in ("normal", "size", "partial", "scope", "tar", "interrupt", "canary", "remount", "loss", "child-loss", "outside-restart", "replace"):
    trial(name)
