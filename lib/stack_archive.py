# File:        lib/stack_archive.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Bounded inventory, nonrecursive GNU tar capture and gzip validation.
# SPDX-License-Identifier: 0BSD
"""Only an explicitly enumerated object reaches GNU tar. No recursive dereference."""
from collections import Counter
import gzip
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess
import tarfile
import tempfile
from typing import NamedTuple

import native
import receiver as fs
from receiver import Refusal, require
from storage import clean, relative


def iec(value, *, spaced=False):
    for suffix in ("B", "KiB", "MiB", "GiB", "TiB", "PiB", "EiB"):
        if value < 1024 or suffix == "EiB":
            if spaced:
                return f"{value:.2f}".rstrip("0").rstrip(".")+" "+suffix
            return f"{value}B" if suffix == "B" else f"{value:.2f}{suffix}"
        value /= 1024


class Entry(NamedTuple):
    source: Path
    name: str
    kind: str
    link: str
    stamp: list
    uid: int
    gid: int
    mode: int


DEPLOYMENT_INPUTS = {Path(n) for n in (*native.BASES, *native.OVERRIDES)}


def reserved(files):
    return {p.with_name(p.name+".incomplete") for p in files} | {Path(native.RESTORE_MARKER)}


def estimate(data, entries=0):
    # Allow for headers, block alignment, compressor overhead and the paired metadata.
    result = data + entries*2048 + fs.MAX_JSON + (1 << 20)
    return result + result//20


class Inventory:
    def __init__(self, layout, collect=True):
        self.layout = layout
        self.reserved = reserved(DEPLOYMENT_INPUTS)
        self.entries = [] if collect else None
        self.count = self.size = 0
        self.groups = Counter()
        self.directories = set()
        self.files = {}
        self.links = {}
        self.placeholders = {}
        self.storage = {relative(path, layout.base):dict(record) for path, record in layout.records.items()}
        self.roots = {real:str(logical.relative_to(layout.base.parent))
                      for logical, real in layout.roots.items()}
        with fs.folder(layout.base) as (fd, _):
            self.walk(fd, ".", layout.base, layout.base, fs.mount_id(fd), 0)
        self.estimate = estimate(self.size, self.count)
        require(all("size" in item for item in self.storage.values()),
                "Archive inventory did not reach every selected storage resource.")
        for path in layout.declared:
            if path.is_relative_to(layout.base) and layout.covered(path):
                require(path in self.visited, "A declared object was not reached by the inventory.")
        layout.check()

    def walk(self, parent, child, path, real, mid, depth):
        if not depth:
            self.visited = set()
        require(depth < 512, "Nesting limit exceeded. Narrow the archive scope.")
        clean(str(real))
        local = path.relative_to(self.layout.base)
        require(local not in self.reserved, "Reserved restore filename exists. Review incomplete artifacts.")
        fd = os.open(child, os.O_PATH | os.O_NOFOLLOW, dir_fd=parent)
        try:
            require(os.readlink(f"/proc/self/fd/{fd}") == str(real), "Path changed during inventory.")
            info = os.fstat(fd)
            link = stat.S_ISLNK(info.st_mode)
            if local in DEPLOYMENT_INPUTS:
                require(stat.S_ISREG(info.st_mode) and fs.mount_id(fd) == mid,
                        "Deployment inputs must be ordinary files on the stack filesystem.")
            if link:
                self.links[path] = clean(os.readlink("", dir_fd=fd))
                require(info.st_nlink == 1, "Hard-linked symlinks cannot be preserved safely.")
            if path in self.layout.declared:
                self.visited.add(path)
            policy = self.storage.get(relative(path, self.layout.base))
            before = self.size
            actual = fs.mount_id(fd)
            if actual != mid:
                require(policy and policy["type"] == "mountpoint" and
                        self.layout.table.get(actual, {}).get("point") == str(real),
                        "Unclassified filesystem boundary. Reinspect the stack.")
                if policy.get("omitted"):
                    policy["size"] = 0
                    return
            elif policy:
                require(policy["type"] != "mountpoint" and link == (policy["type"] == "symlink"),
                        "Reviewed storage no longer matches the archive scope.")
            if link and policy and policy["backup"] == "contents":
                target = self.layout.roots[path]
                require(real.resolve(strict=True) == target, "Materialized link changed.")
                with fs.folder(target.parent) as (base, _):
                    opened = os.open(target.name, os.O_PATH | os.O_NOFOLLOW, dir_fd=base)
                    try:
                        require(fs.identity(opened) == list(self.layout.proof[0][path][1:5]),
                                "Materialized target changed.")
                        self.take(opened, path, target, os.fstat(opened), depth, False)
                    finally:
                        os.close(opened)
            else:
                self.take(fd, path, real, info, depth, bool(policy and policy["backup"] == "mountpoint"))
            if policy:
                policy["size"] = self.size-before
        finally:
            os.close(fd)

    def take(self, fd, path, real, info, depth, placeholder):
        name = str(path.relative_to(self.layout.base.parent))
        inode = info.st_dev, info.st_ino
        link = ""
        if stat.S_ISDIR(info.st_mode):
            require(inode not in self.directories, "Repeated directory or storage loop.")
            self.directories.add(inode)
            kind = "dir"
        elif stat.S_ISLNK(info.st_mode):
            kind = "sym"
            link = self.links[path]
        elif stat.S_ISREG(info.st_mode):
            require(not info.st_mode & 0o6000, "Setuid or setgid files require manual review.")
            if placeholder:
                kind = "empty"
                self.placeholders[real] = name
            elif inode in self.files:
                kind = "hard"
                link = self.files[inode]
            else:
                kind = "file"
                if info.st_nlink > 1:
                    self.files[inode] = name
                self.size += info.st_size
                parts = path.relative_to(self.layout.base).parts
                self.groups["/".join(parts[:max(1, min(2, len(parts)-1))])] += info.st_size
        else:
            raise Refusal(f"Unsupported special file at {name!r}.")
        self.count += 1
        if self.entries is not None:
            self.entries.append(Entry(real, name, kind, link, fs.token(info),
                                      info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)))
        if kind == "dir" and not placeholder:
            mid = fs.mount_id(fd)
            with os.scandir(f"/proc/self/fd/{fd}") as stream:
                for item in sorted(stream, key=lambda row: row.name):
                    self.walk(fd, item.name, path/item.name, real/item.name, mid, depth+1)

    def contributors(self):
        return sorted(self.groups.items(), key=lambda item: (-item[1], item[0]))[:5]

    def authorize(self, limit, *, interactive=False, confirm=None):
        print(f"Included file data: {iec(self.size)} (limit {iec(limit)})")
        if self.size <= limit:
            return limit
        print(f"Size limit exceeded ({self.size} bytes > {limit} bytes). Largest contributors:")
        for name, amount in self.contributors():
            print(f"  {iec(amount):>12}  {name!r}")
        if interactive:
            raised = self.size + self.size//20
            if confirm(f"Allow up to {iec(raised)} ({raised} bytes, 5% headroom) for this backup?"):
                return raised
        raise Refusal("Review archive scope and authorize a sufficient bounded --max-size before downtime.")

    def unchanged(self):
        for entry in self.entries:
            require(fs.token(entry.source.lstat()) == entry.stamp,
                    f"Cold source changed during capture at {entry.name!r}.")

    def capture(self, work, compression, hot=False):
        """Map exact physical source roots to logical names. Never rewrite symlink text."""
        paths = {}
        roots = dict(self.roots)
        for number, (real, name) in enumerate(self.placeholders.items()):
            empty = work.path/f"empty-{number}"
            placeholder(empty, real)
            paths[real] = empty.resolve(strict=True)
            roots[paths[real]] = name
        args = ["/usr/bin/tar", "--create", "--file=-", "--format=pax", "--numeric-owner",
                "--acls", "--xattrs", "--xattrs-include=*", "--no-recursion", "--null"]
        # The separator cannot occur in a validated path. In GNU BRE an escaped
        # vertical bar would introduce alternation instead of a literal delimiter.
        sep = "\x1f"
        for source, target in sorted(roots.items(), key=lambda pair: -len(pair[0].parts)):
            pattern = re.sub(r"([\\.*\[^$])", r"\\\1", "."+clean(str(source)))
            replacement = re.sub(r"([\\&])", r"\\\1", clean(target))
            args.append("--transform=flags=rh;s"+sep+"^"+pattern+r"\(/.*\)\?$"+sep+replacement+r"\1"+sep)
        with (work.path/"members").open("x+b") as names:
            for entry in self.entries:
                names.write(b"."+os.fsencode(paths.get(entry.source, entry.source))+b"\0")
            names.seek(0)
            work.check()
            self.layout.check()
            changed = compress(args+["--files-from=-"], work.path/"stack.tar.gz", compression,
                               stdin=names, hot=hot)
        if not hot:
            self.unchanged()
        self.layout.check()
        work.check()
        return changed

    def verify(self, path, limit, hot=False):
        expected = iter(self.entries)
        total = 0
        if hot:
            for item in self.storage.values():
                item["size"] = 0
        with path.open("rb") as compressed:
            reader = HashReader(compressed)
            with gzip.GzipFile(fileobj=reader, mode="rb") as plain:
                with tarfile.open(fileobj=plain, mode="r:", stream=True) as archive:
                    for member in archive:
                        entry = next(expected, None)
                        require(entry and member.name == entry.name, "Unexpected archive member or order.")
                        require(not member.sparse and member.size >= 0 and
                                (member.uid, member.gid, member.mode) == (entry.uid, entry.gid, entry.mode),
                                "Unexpected metadata in stack archive.")
                        types = {"dir":tarfile.DIRTYPE, "sym":tarfile.SYMTYPE, "hard":tarfile.LNKTYPE,
                                 "empty":tarfile.REGTYPE, "file":tarfile.REGTYPE}
                        require(member.type == types[entry.kind] and member.linkname == entry.link,
                                "Archive type or link target changed.")
                        if entry.kind == "file":
                            require(hot or member.size == entry.stamp[-1], "Cold member size changed.")
                            total += member.size
                            if hot and self.storage:
                                name = Path(member.name).relative_to(self.layout.base.name)
                                for ancestor in (name, *name.parents):
                                    if item := self.storage.get("./"+str(ancestor)):
                                        item["size"] += member.size
                        else:
                            require(not member.size, "Unexpected data in placeholder or link.")
                require(next(expected, None) is None, "Archive missing planned members.")
                while block := plain.read(fs.CHUNK):
                    require(not any(block), "Unexpected data follows the stack archive.")
        require(total <= limit and (hot or self.size == total), "Archive exceeds size authorization or changed.")
        return dict(**reader.result(), uncompressed_size=total)


class HashReader:
    def __init__(self, stream):
        self.stream = stream
        self.sha256 = hashlib.sha256()
        self.size = 0

    def read(self, n=-1):
        chunk = self.stream.read(n)
        self.sha256.update(chunk)
        self.size += len(chunk)
        return chunk

    def result(self):
        return dict(sha256=self.sha256.hexdigest(), size=self.size)


def placeholder(empty, real):
    """Capture a file mount's metadata without reading its data."""
    info = real.lstat()
    require(stat.S_ISREG(info.st_mode), "File mount changed type.")
    empty.touch(mode=0o600, exist_ok=False)
    os.chown(empty, info.st_uid, info.st_gid)
    os.chmod(empty, stat.S_IMODE(info.st_mode))
    for name in os.listxattr(real, follow_symlinks=False):
        if name.startswith("user.") or name == "system.posix_acl_access":
            os.setxattr(empty, name, os.getxattr(real, name, follow_symlinks=False))
    os.utime(empty, ns=(info.st_atime_ns, info.st_mtime_ns))


def compress(command, path, compression, *, stdin=subprocess.DEVNULL, hot=False, env=None, budget=None):
    """Stream one producer into pigz. No shell, inherited tar options or ignored pipe failures."""
    env = env or dict(PATH="/usr/bin:/bin", LC_ALL="C")
    threads = compression["threads"]
    if threads == "auto":
        threads = max(1, len(os.sched_getaffinity(0))//2)
    pigz = ["/usr/bin/nice", "-n", str(compression["nice"]), "/usr/bin/pigz",
            "-n", "-"+str(compression["level"]), "-p", str(threads), "-c"]
    if budget is not None:
        # Bound the optional compressed file in the writer itself. Never set a
        # process-wide limit on the backup supervisor or stack archive.
        require(budget > 0, "No staging space for the image above the stack reserve.")
        pigz = ["/usr/bin/prlimit", f"--fsize={budget}:{budget}", "--", *pigz]
    with path.open("xb") as out, tempfile.TemporaryFile(dir=path.parent) as errors:
        source = pack = None
        try:
            source = subprocess.Popen(command, cwd="/", env=env, stdin=stdin, stdout=subprocess.PIPE,
                                      stderr=errors if budget is None else subprocess.DEVNULL, start_new_session=True)
            pack = subprocess.Popen(pigz, cwd="/", env=dict(PATH="/usr/bin:/bin", LC_ALL="C"),
                                    stdin=source.stdout, stdout=out,
                                    stderr=subprocess.DEVNULL, start_new_session=True)
            source.stdout.close()
            status = source.wait(timeout=86400)
            if pack.wait(timeout=600):
                raise OSError("Compression failed. Check free space and pigz.")
            out.flush()
            os.fsync(out.fileno())
        finally:
            for process in (pack, source):
                if process is not None:
                    if process.poll() is None:
                        process.kill()
                        process.wait()
                    if process.stdout:
                        process.stdout.close()
        errors.seek(0)
        log = errors.read(65537)
        if hot and status == 1 and log and len(log) <= 65536 and all(
                line.endswith(b": file changed as we read it") for line in log.splitlines()):
            return True
        if status or command[0] == "/usr/bin/tar" and log:
            raise OSError("Archive producer failed or reported an unexpected warning. Check data access and capacity.")
        return False
