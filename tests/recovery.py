# File:        tests/recovery.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Inject partial stops, interrupts, identity changes and unsafe recovery evidence.
# SPDX-License-Identifier: 0BSD
import copy
import io
from pathlib import Path
import signal
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"lib"))
import backup_run as run
import native
import storage
import receiver as fs


def scenario(fault):
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)/"stack"
        base.mkdir()
        store = Path(tmp)/"store"
        store.mkdir()
        marker = store/".online"
        marker.touch()
        link = base/"data"
        link.symlink_to(store)
        deployment = run.Deployment.__new__(run.Deployment)
        deployment.stack = run.Stack.__new__(run.Stack)
        deployment.stack.check = lambda:None
        deployment.layout = storage.Layout(base, binds=[link, marker])
        deployment.unsafe = deployment.recovered = False
        deployment.resumed = set()
        deployment.attempted = set()
        deployment.project = "stack"
        items = [dict(Id=k, State=dict(Status=status,StartedAt="original",Pid=123 if status=="running" else 0),
                      Mounts=[], HostConfig={"Config":1}, NetworkSettings={"Networks":{}})
                 for k, status in (("a","running"), ("b","running"), ("c","exited"), ("d","created"))]
        deployment.original = copy.deepcopy({r["Id"]:r for r in items})
        deployment.running = ["a","b"]
        deployment.layers = [deployment.running]
        deployment.owners = {"a":set(), "b":set()}
        starts, stops = [], []
        readings = 0
        late = fault.startswith(("scan-", "post-"))
        if late:
            deployment.layout.live["a"] = True  # Force the inventory after the namespace walk.
        if fault == "owner-exit":
            deployment.layers = [["b"], ["a"]]
            deployment.owners["a"].add("b")
        if fault == "before":
            items[0]["HostConfig"]["Config"] = 2

        def damage():
            if fault == "new-bind":
                items[1]["Mounts"] = [{"Source":"/changed", "Type":"bind", "Destination":"/data", "RW":True}]
            if fault == "signal-stop":
                signal.raise_signal(signal.SIGTERM)
                items[1]["State"]["Status"] = "exited"
            if fault in ("partial", "late-exit"):
                raise OSError("Partial stop")
            if fault == "missing-canary":
                marker.unlink()
            if fault == "changed-input":
                deployment.stack.check = lambda: (_ for _ in ()).throw(fs.Refusal("Inputs changed"))
            if fault == "redirected":
                link.unlink()
                link.symlink_to(Path(tmp))
            if fault in ("replaced-source", "missing"):
                store.rename(Path(tmp)/"old")
                if fault == "replaced-source":
                    store.mkdir()
                    marker.touch()
            if fault in ("mount-loss","remount"):
                deployment.layout.proof[1][999999] = "lost"
            if fault == "replacement":
                items[1]["Id"] = "x"
            if fault == "additional":
                items.append(dict(Id="extra"))
            if fault == "paused":
                items[0]["State"]["Status"] = "paused"
            if fault == "storage-timeout":
                deployment.stack.check = lambda: signal.raise_signal(signal.SIGALRM)

        def action(verb, ids):
            if verb == "stop":
                assert ids == (["a"] if fault == "owner-exit" else ["a","b"])
                stops.extend(ids)
                items[0]["State"]["Status"] = "exited"
                if fault not in ("partial", "late-exit", "signal-stop"):
                    items[1]["State"]["Status"] = "exited"
                damage()
            elif verb == "start":
                starts.extend(ids)
                if fault == "start-failure":
                    raise OSError("Cannot start")
                next(x for x in items if x["Id"] == ids[0])["State"]["Status"] = "running"
                if fault == "late-exit":
                    items[1]["State"]["Status"] = "exited"
                if fault == "between":
                    marker.unlink()
            else:
                raise AssertionError(verb)

        def inventory(*args, **kwargs):
            nonlocal readings
            readings += 1
            if stops and fault == "timeout":
                raise native.Failure("inventory", "timeout")
            if late and readings == (2 if fault.startswith("scan-") else 4):
                if fault.endswith("pid"):
                    items[0]["State"]["StartedAt"] = "new"
                if fault.endswith("name"):
                    items[0]["Name"] = "/other"
                if fault.endswith("network"):
                    items[0]["NetworkSettings"]["Networks"]["extra"] = {}
                if fault.endswith("input"):
                    deployment.stack.check = lambda: (_ for _ in ()).throw(fs.Refusal("Inputs changed"))
                if fault.endswith("removed"):
                    return copy.deepcopy(items[1:])
            for row in items:
                if state := row.get("State"):
                    state.update(Running=state["Status"]=="running", Pid=123 if state["Status"]=="running" else 0)
            return copy.deepcopy(items)

        error = None
        with patch.object(native, "inventory", inventory), patch.object(run, "action", action), (
                redirect_stdout(io.StringIO())), redirect_stderr(io.StringIO()) as report:
            try:
                with deployment.capture(fault == "hot" or fault.startswith("post-")):
                    if fault in ("outside-restart", "outside-stopped"):
                        items[0 if fault == "outside-restart" else 2]["State"]["StartedAt"] = "restarted"
                    if fault in ("tar-failure", "interrupted"):
                        if fault == "interrupted":
                            raise run.Interrupted(signal.SIGTERM)
                        raise OSError("Original error")
            except (ValueError, OSError, native.Failure, run.Interrupted) as exc:
                error = exc
            if deployment.recovered:
                deployment.recover()
        if fault in ("normal","hot"):
            assert not error, error
        else:
            assert error, fault
        expected = (["a","b"] if fault in ("normal","tar-failure","interrupted","signal-stop") else
                    ["a"] if fault in ("between", "partial","start-failure","late-exit") else [])
        assert starts == expected, (fault, starts, error)
        if fault in ("before","hot") or late:
            assert not stops
        if fault == "owner-exit":
            assert stops == ["a"]
        if fault == "tar-failure":
            assert str(error) == "Original error"
        if fault in ("interrupted","signal-stop"):
            assert error.code == 143
        if not late and fault not in ("normal","hot","before","partial","tar-failure","interrupted","signal-stop"):
            assert "Recovery incomplete" in report.getvalue()
        assert items[2]["State"]["Status"] == "exited" and items[3]["State"]["Status"] == "created"
        print(f"PASS {fault} · starts {starts}")


if __name__ == "__main__":
    for name in ("normal","hot","before","partial","tar-failure","interrupted","missing-canary","changed-input",
                 "redirected","replaced-source","missing","mount-loss","remount","storage-timeout","replacement",
                 "additional","timeout","start-failure","between","paused","late-exit","new-bind","signal-stop",
                 "outside-restart","outside-stopped","owner-exit"):
        scenario(name)
    for when in ("scan", "post"):
        for change in ("pid","name","network","input","removed"):
            scenario(when+"-"+change)
