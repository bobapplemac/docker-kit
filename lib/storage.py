# File:        lib/storage.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Identify significant archive boundaries and required startup storage.
# SPDX-License-Identifier: 0BSD
"""Resolve storage from current observations. Never use a setup result or lint waiver."""
from contextlib import contextmanager
import os
from pathlib import Path
import signal
import stat

import filesystem
import receiver as fs
import repository
from receiver import Refusal, require


@contextmanager
def deadline(seconds):
    """Stop the entire observation, even when a single file error is recoverable."""
    class Expired(Exception):
        pass

    def timeout(*_):
        raise Expired
    old = signal.signal(signal.SIGALRM, timeout)
    try:
        signal.alarm(seconds)
        yield
    except Expired:
        raise Refusal("Storage inspection timed out. Verify mount and device access.") from None
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)


def clean(text):
    require(text and text.isprintable() and len(text) <= 4096, "Unsupported path or link text.")
    return text


def relative(path, root):
    return "./" + str(path.relative_to(root))


def kind(info):
    if stat.S_ISDIR(info.st_mode):
        return "directory"
    if stat.S_ISREG(info.st_mode):
        return "file"
    raise Refusal("Expected a regular file or directory.")


def sources(model):
    for service, spec in model.get("services", {}).items():
        for mount in spec.get("volumes", []):
            if mount["type"] == "bind":
                yield service, Path(mount["source"]), bool(mount.get("read_only") and
                    mount.get("bind", {}).get("create_host_path") is False)
        for section in ("secrets", "configs"):
            for item in spec.get(section, []):
                if file := model.get(section, {}).get(item["source"], {}).get("file"):
                    yield service, Path(file), False


def snapshot(path, table):
    """Include link bytes and the actual object, independent of archive inclusion."""
    actual = path.resolve(strict=True)
    fd = os.open(path, os.O_PATH)
    try:
        require(os.readlink(f"/proc/self/fd/{fd}") == str(actual), "Storage moved during inspection.")
        evidence = fs.identity(fd, table)
        require(evidence[-1][1] is not None, "Linux 6.8+ unique mount evidence required for safe recovery.")
        link = (os.readlink(path), fs.token(path.lstat())) if path.is_symlink() else None
        mode = os.fstat(fd).st_mode
        return (actual, *evidence, "directory" if stat.S_ISDIR(mode) else
                "file" if stat.S_ISREG(mode) else stat.S_IFMT(mode), link)
    finally:
        os.close(fd)


def physical(path, table):
    with filesystem.opened(path) as (fd, _):
        mount = table[fs.mount_id(fd)]
        return dict(identity=fs.identity(fd, table),
                    backing=str(Path(mount["root"])/path.relative_to(mount["point"])))


def boundaries(table, consumed):
    """Identify nested mounts without traversing their contents."""
    result = {}
    for mid, row in table.items():
        path = Path(row["point"])
        if any(path.is_relative_to(root) for root in consumed):
            observed = snapshot(path, table)
            require(observed[1] == mid, "Cannot identify overlaid storage. Review mount points.")
            result[mid] = observed
    return result


class Layout:
    """Inspect only declared resources, mounts, bind components and first-level links."""
    def __init__(self, base, model=None, state=None, binds=()):
        self.base = base
        require(base.resolve(strict=True) == base and base.is_dir(), "Use a real stack directory.")
        self.table = fs.mounts()
        self.required = {base, *binds}
        self.declared = {}
        self.canaries = set()
        self.excluded = set()
        self.uses = {}
        self.review = set()
        self.records = {}
        self.roots = {base:base}
        self.domains = [physical(base, self.table)]
        self.protected = set(binds)
        if state is not None:
            resources = filesystem.declarations(base, model, state, complete=True)
            filesystem.storage_identity(resources)
            seen = set()
            for item in resources:
                path = item.path
                observed = snapshot(path, self.table)
                require(observed[5] == ("directory" if item.directory else "file"), "Declared storage has the wrong type.")
                require(observed[2:4] not in seen, "Duplicate resolved resource. Use one authoritative declaration.")
                seen.add(observed[2:4])
                self.declared[path] = item
                self.protected.add(path)
                self.required.add(path)
                if item.canary:
                    self.canaries.add(item.canary)
                    self.required.add(item.canary)
                if item.mount:
                    self.required.add(item.mount)
                if not path.is_relative_to(base) and "backup" in item.spec:
                    raise ValueError("Apply backup policy at a stack-relative path. External binds are excluded.")
        for service, path, possible_canary in sources(model or {}):
            require(path.anchor == "/" and ".." not in path.parts, "Unresolved bind source.")
            self.required.add(path)
            self.uses.setdefault(path, set()).add(service)
            self.protected.add(path)
            if possible_canary and path.is_file():
                self.canaries.add(path)
            if not path.is_relative_to(base):
                self.excluded.add(clean(str(path)))
        self.canaries.update({p.resolve(strict=True) for p in self.canaries})
        # Include parents of deep binds, even if several services share a link.
        links = set()
        for path in sorted(self.required):
            if path.is_relative_to(base):
                for part in path.relative_to(base).parents:
                    parent = base/part
                    if parent.is_symlink():
                        links.add(parent)
                if path.is_symlink():
                    links.add(path)
        with os.scandir(base) as children:
            for entry in children:
                if entry.is_symlink() and not Path(entry.path).resolve().is_relative_to(base):
                    links.add(Path(entry.path))
        self.links = sorted(links)
        for path in self.links:
            target = clean(os.readlink(path))
            obj = self.declared.get(path)
            if obj and not obj.link and "backup" not in obj.spec:
                raise Refusal("Unexpected link at a declared resource. Review its target.")
            mode = self.define(path, "symlink", target=target)
            if mode == "contents":
                real = path.resolve(strict=True)
                filesystem.allowed(real, base)
                require(not real.is_relative_to(base), "Materializing an internal link would duplicate stack data.")
                self.add_root(path, real)
        # A link targeting a mount is still a link. Only descendant mounts are new boundaries.
        mounts = {}
        for logical, real in list(self.roots.items()):
            for row in self.table.values():
                point = Path(row["point"])
                if point != real and point.is_relative_to(real):
                    location = logical/point.relative_to(real)
                    require(location not in mounts, "Overlaid mounts need manual review.")
                    mounts[location] = point
        for path in sorted(mounts):
            if self.covered(path):
                real = mounts[path]
                with filesystem.opened(real) as (fd, _):
                    require(self.table[fs.mount_id(fd)]["point"] == str(real), "Ambiguous mount boundary.")
                mode = self.define(path, "mountpoint", source=str(real))
                if mode == "contents":
                    self.add_root(path, real)
                elif path in self.canaries or real in self.canaries:
                    self.records[path]["omitted"] = True
        for path, obj in self.declared.items():
            if not path.is_relative_to(base):
                continue
            if path not in self.records and obj.spec.get("backup", "contents") != "contents":
                raise ValueError("Storage policy does not match the observed resource.")
            if "backup" in obj.spec and not self.covered(path):
                raise ValueError("An excluded ancestor prevents the selected backup policy.")
            if path not in self.records and (obj.canary or obj.mount or "backup" in obj.spec):
                self.define(path, "contents")
        # A bind can traverse several links. Keep the entire chain as startup
        # evidence, but only describe and offer policies for reachable members.
        self.records = {p:record for p, record in self.records.items() if self.covered(p)}
        self.review.intersection_update(self.records)
        for path, item in self.records.items():
            if item["backup"] == "contents":
                self.required.add(path)
            if obj := self.declared.get(path):
                for key in ("canary", "require_mount"):
                    if key in obj.spec:
                        item[key] = str(Path(obj.spec[key])) if key == "canary" else obj.spec[key]
            if uses := sorted({service for p, services in self.uses.items()
                                if p.is_relative_to(path) for service in services}):
                item["services"] = uses
        # Required mounts themselves can contain independent, sibling archive storage.
        # Protect consumed datasets, including excluded links and nested bind mounts.
        self.protected.update(path for path, rec in self.records.items()
                              if rec["type"] != "symlink" or path in self.required)
        # Recursive container binds consume nested mounts even outside archive scope.
        # Inspect their mount points, never enumerate the excluded datasets.
        self.consumed = {p.resolve(strict=True) for p in self.protected} | set(self.roots.values())
        self.protected = [physical(p, self.table) for p in sorted(self.consumed)]
        self.unsafe = False
        self.live = {}
        self.proof = self.evidence(self.table)
        for point in self.proof[1].values():
            if point[0] not in self.consumed:
                self.protected.append(physical(point[0], self.table))

    def add_root(self, logical, real):
        ids = physical(real, self.table)
        require(not any(repository.overlap(ids, prev) for prev in self.domains),
                "Archive roots overlap or alias one another. Review backup inclusion.")
        self.domains.append(ids)
        self.roots[logical] = real

    def covered(self, path):
        return all(self.records[parent]["backup"] == "contents"
                   for parent in path.parents if parent in self.records)

    def define(self, path, category, **info):
        spec = self.declared[path].spec if path in self.declared else {}
        mode = spec.get("backup", category)
        if mode not in (category, "contents"):
            raise ValueError("Backup policy does not match the observed resource.")
        if category != "contents" and "backup" not in spec:
            self.review.add(path)
        clean(str(path))
        if category != "symlink" or mode == "contents" or path in self.required:
            info["kind"] = kind(path.stat())
            self.required.add(path)
        self.records[path] = dict(type=category, backup=mode, **info)
        return mode

    def evidence(self, table):
        return ({path:snapshot(path, table) for path in self.required}, boundaries(table, self.consumed),
                {p:(os.readlink(p), fs.token(p.lstat())) for p in self.links})

    def check(self):
        try:
            require(not self.unsafe and self.proof == self.evidence(fs.mounts()),
                    "Required storage changed. Check links, canaries, filesystems and bind sources.")
        except Exception:
            self.unsafe = True
            raise

    def separate(self, info):
        path = Path(info["directory"])
        require(not any(repository.overlap(info, domain) for domain in (*self.domains, *self.protected))
                and not any(path.is_relative_to(real) for real in self.roots.values()),
                "Staging or repository storage overlaps application data.")
