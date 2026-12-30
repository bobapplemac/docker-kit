# File:        lib/live_storage.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Verify live bind objects against an independently checked host layout.
# SPDX-License-Identifier: 0BSD
"""Linux rootful Docker. No namespace entry, payload reads or container commands."""
from contextlib import ExitStack
import os
from pathlib import Path
import re
import select
import stat

import filesystem
import receiver as fs


class Mismatch(fs.Refusal):
    """Positive evidence of different live storage."""
    def __init__(self, message, bind=None):
        super().__init__(message)
        self.bind = bind


def process(proc, ident):
    """Require the inspected Docker cgroup, a stable task, mount namespace and root."""
    with (proc/"cgroup").open("rb") as stream:
        group = stream.read(4097)
    fs.require(len(group) <= 4096 and group.startswith(b"0::/") and group.count(b"\n") == 1
               and group.endswith((f"/docker-{ident}.scope\n".encode(), f"/{ident}\n".encode())),
        "Cannot associate the process with its Docker cgroup.")
    with (proc/"stat").open("rb") as stream:
        # The task name in parentheses can contain spaces and closing parentheses.
        start = int(stream.read(4096).rsplit(b")", 1)[1].split()[19])
    namespace = (proc/"ns/mnt").stat()
    root = (proc/"root").stat()
    fs.require(namespace.st_ino != os.stat("/proc/self/ns/mnt").st_ino,
               "Expected a private container mount namespace.")
    return start, namespace.st_ino, root.st_dev, root.st_ino


def compare(layout, live, root, target, evidence, *, boundary=True):
    """Resolve each mount number in its own namespace. Compare the backing objects."""
    actual, mid, dev, ino, details, kind, _ = evidence
    host = layout.table[mid]
    with filesystem.pinned(target, root_fd=root) as fd:
        mount = live[fs.mount_id(fd)]
        info = os.fstat(fd)
        mode = {"directory": stat.S_IFDIR, "file": stat.S_IFREG}.get(kind, kind)
        # An atomic rename can leave a perfectly observable "(deleted)"
        # dentry on a live file bind. Compare objects before checking spelling.
        if (info.st_dev, info.st_ino, stat.S_IFMT(info.st_mode)) != (dev, ino, mode):
            label = kind if isinstance(kind, str) else "object"
            raise Mismatch(f"Live {label} mismatch.")
        fs.require(os.readlink(f"/proc/self/fd/{fd}") == str(target), "Live mount target moved.")
        if boundary and mount["point"] != str(target):
            raise Mismatch("The deployed target is no longer the expected bind mount.")
        backing = Path(host["root"])/actual.relative_to(host["point"])
        relative = target.relative_to(mount["point"])
        if host["fs"] != mount["fs"] or backing != Path(mount["root"])/relative:
            raise Mismatch("The live and host mount roots differ.")
        generation, born = fs.generation(fd)
        fs.require(generation is not None and born == details[2], "Inconclusive live object generation.")
        return generation


def bind(layout, table, root, source, target, destinations):
    expected = layout.proof[0][source]
    actual = expected[0]
    stamps = [compare(layout, table, root, target, expected)]
    if expected[5] != "directory":
        return stamps
    # A separate explicit child bind or tmpfs owns its own subtree.
    children = [p for p in destinations if p != target and p.is_relative_to(target)]

    def visible(path):
        return not any(path.is_relative_to(child) for child in children)

    nested = {target / row[0].relative_to(actual): row for row in layout.proof[1].values()
              if row[0] != actual and row[0].is_relative_to(actual)}
    points = [Path(m["point"]) for m in table.values()]
    observed = [p for p in points if p.is_relative_to(target) and visible(p)]
    if sorted(observed) != sorted([target, *filter(visible, nested)]):
        raise Mismatch("Live nested mount boundaries differ from the current host.")
    for path, row in sorted(nested.items()):
        if visible(path):
            stamps.append(compare(layout, table, root, path, row))
    for path, row in layout.proof[0].items():
        if path in layout.canaries and row[0].is_relative_to(actual):
            inside = target / row[0].relative_to(actual)
            stamps.append(compare(layout, table, root, inside, row, boundary=False))
    return stamps


def verify(row, layout, *, private=False):
    """Check all live binds, including archive exclusions. Retain only transaction-local proof."""
    binds = [m for m in row["Mounts"] if m["Type"] == "bind"]
    if row["State"]["Status"] != "running" or not binds:
        return
    ident = row["Id"]
    state = row["State"]
    pid = state["Pid"]
    fs.require(re.fullmatch("[a-f0-9]{64}", ident) and type(pid) is int and pid > 1
               and state["Running"] is True and state["StartedAt"] and layout is not None,
               "Live process identity unavailable.")
    proc = Path("/proc")/str(pid)
    destinations = [Path(m["Destination"]) for m in row["Mounts"]]
    temporary = {Path(m["Destination"]) for m in row["Mounts"] if m["Type"] == "tmpfs"}
    for name in row["HostConfig"].get("Tmpfs") or {}:
        if Path(name) not in temporary:
            temporary.add(Path(name))
            destinations.append(Path(name))
    fs.require(len(set(destinations)) == len(destinations) <= 1024 and
               all(p.anchor == "/" and ".." not in p.parts and p != Path("/") for p in destinations),
               "Ambiguous container mount targets.")
    with ExitStack() as stack:
        handle = os.pidfd_open(pid)
        stack.callback(os.close, handle)
        poll = select.poll()
        poll.register(handle, select.POLLIN)
        before = process(proc, ident)
        root = os.open(proc/"root", os.O_PATH | os.O_DIRECTORY)
        stack.callback(os.close, root)
        table = fs.mounts(proc/"mountinfo")
        stamps = {}
        mismatch = None
        for point in temporary:
            if not any(point.is_relative_to(m["Destination"]) for m in binds):
                continue
            with filesystem.pinned(point, root_fd=root) as fd:
                boundary = table[fs.mount_id(fd)]
                fs.require(boundary["point"] == str(point) and boundary["fs"] == "tmpfs"
                           and boundary["root"] == "/" and sum(Path(m["point"]).is_relative_to(point)
                                                               for m in table.values()) == 1,
                           "Ambiguous temporary mount inside a bind.")
        for mount in binds:
            source, target = Path(mount["Source"]), Path(mount["Destination"])
            try:
                stamps[target] = bind(layout, table, root, source, target, destinations)
            except Mismatch as exc:
                paths = None if private else dict(host=ascii(str(source)), target=ascii(str(target)))
                mismatch = Mismatch(f"{ident[:12]} · {exc}", paths)
                break
        key = pid, state["StartedAt"], before, stamps
        fs.require(before == process(proc, ident) and table == fs.mounts(proc/"mountinfo")
                   and not poll.poll(0), "Process or live mount evidence changed. Recheck the deployment.")
        if mismatch:
            raise mismatch
        fs.require(key == layout.live.setdefault(ident, key),
                   "Process or live mount evidence changed. Recheck the deployment.")
