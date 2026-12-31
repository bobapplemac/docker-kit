# File:        lib/backup_run.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Current operational inputs and guarded cold-stack recovery.
# SPDX-License-Identifier: 0BSD
"""Capture before downtime. A lifecycle transaction owns exactly its original running set."""
import argparse
from contextlib import contextmanager
from pathlib import Path
import signal
import subprocess
import sys
import tempfile

import checks
import config
import image_identity
import images
import live_storage
import localfiles
import native
import receiver as fs
import runtime
import settings
import show
from receiver import Refusal, require
from storage import deadline

MARKER = native.RESTORE_MARKER
incomplete = native.incomplete


class Interrupted(BaseException):
    def __init__(self, signum):
        self.code = 128+signum


def handle(signum, _):
    raise Interrupted(signum)


def signals():
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, handle)


def host():
    # Use original events even for host-only inventory and maintenance.
    config.load()
    state = settings.Settings()
    state.file = str(config.HOST)
    raw = native.read_local(config.HOST, optional=True)
    if raw:
        doc = settings.document(raw, state.file)
        if doc and "defaults" in doc.fields():
            state.apply("host", state.file, doc.fields()["defaults"])
    state.validate()
    if not state.valid:
        raise ValueError("Review the host defaults with docker-kit show --config.")
    return state


def select(root, value):
    if value in (None, "."):
        return Path.cwd()
    if "/" in value:
        return Path(value).absolute()
    if not fs.STACK.fullmatch(value):
        raise ValueError("Select an installed stack or an explicit directory.")
    return root/value


def candidate(base):
    return (not base.is_symlink() and base.is_dir()
            and (native.conventional(base, native.BASES) or incomplete(base)))


def discover(root):
    if not root.exists():
        return
    for base in sorted(root.iterdir()):
        if candidate(base):
            yield base


class Stack:
    def __init__(self, base):
        if not fs.STACK.fullmatch(base.name):
            raise ValueError("Use an unambiguous stack directory name.")
        with fs.folder(base, secure=True):
            pass
        require(not incomplete(base), "An incomplete restoration requires manual review.")
        self.base = base
        self.files = native.operational_files(base)
        self.docs = [show.read_document(path) for path in self.files]
        self.args = argparse.Namespace(file=self.files[0], env_file=None, stage="operation", profile=[])
        self.state = settings.resolve(self.docs, self.args)
        require(self.state.trusted, "Check administrator ownership of Compose inputs.")
        if not self.state.valid or self.state.ambiguous:
            raise ValueError("Cannot establish policy. Review docker-kit show --config and lint.")
        self.policy = self.state.values["backup"]
        self.inputs = dict(self.state.inputs)

    def profiles(self):
        env = self.inputs.get(self.base/".env")
        if not env or b"COMPOSE_PROFILES" not in env:
            return []
        selected, _ = native.preview_values(self.base, self.base.name, env, {"COMPOSE_PROFILES"}, {})
        return sorted({name.strip() for name in selected.get("COMPOSE_PROFILES", "").split(",") if name.strip()})

    def models(self):
        command, inputs, _, _ = native.prepare(self.docs, self.args)
        require(all(self.inputs.get(p, raw) == raw for p, raw in inputs.items()), "Selected inputs changed.")
        self.inputs.update(inputs)
        full, missing = native.render(self.base, command, ["*"], definitions=True)
        native.verify_paths(full, inputs, self.base)
        active, partial = native.render(self.base, command, [])
        require(not missing and not partial, "Resolve unset deployment variables before backing up.")
        native.expand_profiles(full, active, self.base, command)
        if reason := checks.backup_identifiers(self.state):
            raise Refusal(reason)
        self.check()
        return full, active

    def check(self):
        localfiles.private_directory(self.base)
        require(not incomplete(self.base) and native.operational_files(self.base) == self.files
                and all(path.resolve() == path and native.read_local(path, True) == raw
                        for path, raw in self.inputs.items()),
                "Deployment inputs changed. Check project files before proceeding.")


def action(verb, ids):
    if not ids:
        return
    require(all(len(ident) == 64 and set(ident) <= set("0123456789abcdef") for ident in ids),
            "Invalid original container identity.")
    native.require_runtime()
    with tempfile.TemporaryDirectory(dir="/tmp") as home:
        result = subprocess.run([*images.DOCKER, "container", verb, *ids], timeout=300, cwd="/",
                                env=dict(HOME=home, PATH="/usr/bin:/bin", LC_ALL="C", DOCKER_CONFIG=home),
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                                start_new_session=True)
    if result.returncode:
        raise OSError(f"Container {verb} failed. Check Docker and original container states.")


@contextmanager
def lifecycle():
    """Let a submitted Engine operation settle before handling a terminal signal."""
    pending = []
    previous = {sig:signal.signal(sig, lambda s, _: pending.append(s))
                for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    try:
        yield
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
    if pending:
        raise Interrupted(pending[0])


def mounts(row):
    keys = ("Type", "Name", "Source", "Destination", "Mode", "RW", "Propagation", "Driver")
    return sorted(tuple(m.get(k) for k in keys) for m in row["Mounts"])


class Deployment:
    def __init__(self, stack, warn, *, cold=None):
        self.stack = stack
        self.full, self.active = stack.models()
        self.project = stack.base.name
        self.rows = native.inventory(self.project)
        layouts = []
        if cold is None:
            cold = stack.policy["mode"] == "cold"
        facts = checks.inspect(self.full, self.project, stack.base, self.rows, phase="backup",
                               active_model=self.active, files=stack.files, preferences=stack.state,
                               layouts=layouts, cold=cold)
        for row in facts:
            if row["status"] != "pass" and row["required_by"]:
                context = []
                if row["check"] == "live-storage" and row["status"] == "fail":
                    if bind := row.get("bind"):
                        context.extend(["Host      " + bind["host"], "Target    " + bind["target"]])
                    context.append(checks.LIVE_GUIDANCE)
                label = "Live storage" if row["check"] == "live-storage" else row["check"]
                warn(" · ".join(filter(None, [label, row["service"], row["message"]])), *context)
        require(checks.outcome(facts, {"backup"}) == "ready" and len(layouts) == 1,
                "Mandatory backup evidence failed. No containers stopped.")
        self.layout = layouts[0]
        self.original = {row["Id"]:row for row in self.rows}
        self.running = [key for key, row in self.original.items() if row["State"]["Status"] == "running"]
        if cold:
            self.owners, self.layers = checks.restart_order(self.rows)
            self.running = [ident for layer in self.layers for ident in layer]
        self.unsafe = self.recovered = False
        self.resumed = set()
        self.attempted = set()
        local = image_identity.Lookup().collect(self.full, self.active, self.rows, stack.state.private_fields)
        report = runtime.evaluate(self.full, self.active, self.rows, local)
        changes = report["changes"]
        if changes:
            warn("Configuration drift: " + ", ".join(changes) + ". Saving files and deployed image IDs.")
        if report["partial"]:
            warn("Supplementary drift comparison incomplete. Review docker-kit lint --verbose.")
        profiles = stack.profiles()
        drift = True if changes else None if report["partial"] or not images.regular(self.rows) else False
        self.compose = dict(project=self.project, files=[f.name for f in stack.files],
                            profiles=profiles, drift=drift)

    def guard(self, phase, stopped=()):
        """Check membership and storage last. Latch unavailable evidence across exception paths."""
        require(not self.unsafe, "Recovery blocked by a previous identity failure.")
        try:
            rows = {row["Id"]:row for row in native.inventory(self.project, defaults=False)}
            require(rows.keys() == self.original.keys(), "Project membership or original IDs changed.")
            states = {}
            for ident, before in self.original.items():
                now = rows[ident]
                current = states[ident] = now["State"]["Status"]
                initial = before["State"]["Status"]
                require(checks.consistent_state(now["State"]) and
                        (current == initial or ident in self.attempted and current == "exited"),
                        "Unexpected container state change.")
                require(mounts(now) == mounts(before) and all(now.get(key) == before.get(key)
                        for key in ("Image", "Config", "Name", "HostConfig")),
                        "Original container configuration changed.")
                if ident not in self.resumed:
                    require(now["State"].get("StartedAt") == before["State"].get("StartedAt") and
                            (current != "running" or now["State"]["Pid"] == before["State"]["Pid"]),
                            "Container restarted outside this backup. Recheck the deployment.")
                if phase in ("before", "after"):
                    require(current == ("exited" if ident in stopped else initial) and
                            (ident in stopped or now["NetworkSettings"]["Networks"] == before["NetworkSettings"]["Networks"]),
                            "Deployment changed during preflight.")
            with deadline(30):
                self.stack.check()
                self.layout.check()
                if phase in ("before", "after"):
                    for row in rows.values():
                        live_storage.verify(row, self.layout, private=True)
                    if self.layout.live:
                        # Looking through several namespaces takes time. Check that
                        # the first task and the full set still match at the end.
                        latest = {r["Id"]:r for r in native.inventory(self.project, defaults=False)}
                        require(latest.keys() == rows.keys() and all(
                            checks.consistent_state(item["State"]) and mounts(item) == mounts(rows[key])
                            and all(item.get(k) == rows[key].get(k) for k in ("Image", "Config", "Name", "HostConfig"))
                            and item["NetworkSettings"]["Networks"] == rows[key]["NetworkSettings"]["Networks"]
                            and all(item["State"].get(k) == rows[key]["State"].get(k)
                                    for k in ("Pid", "StartedAt", "Status"))
                            for key, item in latest.items()), "Deployment changed during live storage inspection.")
                    self.stack.check()
                    self.layout.check()
        except Exception:
            self.unsafe = True
            raise
        if phase == "cold":
            require(all(states[i] == "exited" for i in self.running), "Could not confirm all containers stopped.")
        return states

    def recover(self):
        if self.recovered:
            return
        self.recovered = True
        states = {}
        try:
            with lifecycle():
                states = self.guard("resume")
                stopped = [ident for ident in self.running if states[ident] == "exited"]
                for ident in stopped:
                    states = self.guard("resume")
                    if states[ident] == "exited":
                        require(all(states[i] == "running" for i in self.owners[ident]),
                                "Required namespace owner is not running.")
                        action("start", [ident])
                        self.resumed.add(ident)
                states = self.guard("resume")
                require(all(states[i] == "running" for i in self.running), "Could not verify the original running set.")
                print("Original running set verified.")
        except BaseException:
            remaining = [i for i in self.running if states.get(i) == "exited"]
            print("Recovery incomplete. Originally running IDs:", *self.running,
                  "\nLast observed stopped IDs:", *(remaining or ["check Docker for current state"]),
                  "\nVerify mounts, links, canaries, bind sources and original container identities."
                  "\nCheck docker compose ps --all. Resume only verified stopped originals after resolving the cause.",
                  file=sys.stderr)
            raise

    @contextmanager
    def capture(self, hot):
        if not hot and self.running:
            print(f"Checking {len(self.running)} running container{'s' if len(self.running)!=1 else ''} before downtime.",
                  flush=True)
        self.guard("before")
        if hot or not self.running:
            yield
            self.guard("after" if hot else "cold")
            return
        try:
            # The CLI can stop several IDs in parallel. Stop consumers first.
            for layer in reversed(self.layers):
                if self.attempted:
                    self.guard("before", self.attempted)
                with lifecycle():
                    self.attempted.update(layer)
                    action("stop", layer)
            self.guard("cold")
            yield
            self.guard("cold")
        except BaseException:
            try:
                self.recover()
            except BaseException:
                pass  # Recovery already reported. Preserve the original error or signal.
            raise
        self.recover()
