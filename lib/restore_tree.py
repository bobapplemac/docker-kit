# File:        lib/restore_tree.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Preflight and stream a verified stack tree without following archive links.
# SPDX-License-Identifier: 0BSD
"""Exclusive creation beneath pinned directories. Never extract via a path supplied by tar."""
from collections import Counter
from contextlib import ExitStack, contextmanager
from decimal import Decimal, InvalidOperation
import errno
import gzip
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import tarfile

import backup_policy as policy
import backup_run as run
from backup_status import size as display_size, table, warn
import localfiles
import manifests as meta
import native
import receiver as fs
from receiver import Refusal, require
import repository as repo
from stack_archive import DEPLOYMENT_INPUTS, HashReader, reserved

PRIVATE = ".docker-kit"
MARK = Path(run.MARKER)
PROTECTED = {"bin","boot","dev","etc","lib","lib64","proc","root","run","sbin","sys","usr","home"}
CAPABILITY = {errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS, errno.EPERM}


def safe_target(path):
    require(policy.literal(str(path)) and len(path.parts) >= 3 and path.parts[1] not in PROTECTED
            and (path.parts[1] != "var" or path.parts[2] == "tmp")
            and not any(p.startswith(".") for p in path.parts[1:]),
            "Use a dedicated, absolute destination outside protected host paths.")


class Target:
    def __init__(self, path, kind="directory", external=False):
        safe_target(path)
        self.path, self.kind = path, kind
        self.new = not os.path.lexists(path)
        if not self.new:
            require(external and kind == "directory", "Destination exists. Select a new path.")
        self.parent = path.parent if self.new else path
        with fs.folder(self.parent, secure=True) as (fd, _):
            self.before = fs.facts(fd, self.parent, required=not self.new)
            require(self.before["writable"], "Restoration filesystem is not writable.")
            if not self.new:
                require(not os.listdir(fd), "Only an empty dedicated mount may be reused.")
        self.projected = repo.projected(path, self.before)
        self.fd = None

    def open(self, pool):
        parent, _ = pool.enter_context(fs.folder(self.parent, secure=True))
        require(fs.identity(parent) == self.before["identity"], "Destination filesystem changed.")
        if self.new:
            if self.kind == "file":
                self.fd = os.open(self.path.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                  0o600, dir_fd=parent)
                pool.callback(os.close, self.fd)
            else:
                os.mkdir(self.path.name, 0o700, dir_fd=parent)
                self.fd = pool.enter_context(fs.descend(parent, [self.path.name], secure=True))
            os.fsync(parent)
        else:
            require(not os.listdir(parent), "External mount no longer empty.")
            self.fd = parent
        self.identity = fs.identity(self.fd)
        require(self.identity[0] == self.before["identity"][0], "Destination mount changed.")
        self.check()

    def check(self):
        with fs.folder(self.path.parent, secure=True) as (parent, _):
            check = os.open(self.path.name, os.O_NOFOLLOW | os.O_PATH, dir_fd=parent)
            try:
                require(fs.identity(check) == self.identity, "Restore destination changed. Review mounts.")
            finally:
                os.close(check)


def external(data):
    return {Path(key):item for key, item in data["storage"].items()
            if item["type"] != "contents" and item["backup"] == "contents"}


def check_digest(actual, expected):
    require(actual["size"] == expected["size"] and actual["sha256"] == expected["sha256"],
            "Archive SHA-256 or length mismatch. Check the source and manifest.")


class Member(tarfile.TarInfo):
    """Limit extended headers before tarfile allocates them. r19 emits GNU tar PAX."""
    def _proc_member(self, archive):
        if self.type in (tarfile.XHDTYPE, tarfile.GNUTYPE_LONGNAME, tarfile.GNUTYPE_LONGLINK):
            require(0 <= self.size <= 8 << 20, "Oversized archive metadata.")
        else:
            require(self.type in (tarfile.DIRTYPE, tarfile.REGTYPE, tarfile.LNKTYPE, tarfile.SYMTYPE),
                    "Unsupported archive member type.")
        return super()._proc_member(archive)


def components(name, stack):
    require(meta.relative(name) and len(name.split("/")) <= 512, "Unsafe archive path.")
    root, *parts = name.split("/")
    require(root == stack and all(len(os.fsencode(p)) <= 255 for p in parts), "Unexpected root or long path.")
    return Path(*parts)


def acl(fd, entry, kind):
    key = "system.posix_acl_" + kind
    raw = entry.pax_headers.get("SCHILY.xattr."+key)
    if raw is not None:
        # Linux kernel validates the POSIX ACL and applies numeric qualifiers.
        os.setxattr(fd, key, os.fsencode(raw))
        require(os.getxattr(fd, key) == os.fsencode(raw), "Filesystem altered an archived ACL.")
        return
    value = entry.pax_headers.get("SCHILY.acl."+kind)
    if value is None:
        if key in os.listxattr(fd):
            os.removexattr(fd, key)
        return
    lines = []
    for line in re.split("[,\n]", value):
        if not line.strip():
            continue
        fields = line.strip().split(":")
        if len(fields) == 4 and fields[3].isdigit():
            fields = [fields[0], fields[3], fields[2]]
        line = ":".join(fields)
        require(re.fullmatch(r"(?:user|group|mask|other):[0-9]*:[r-][w-][x-]", line),
                "Cannot restore a nonnumeric ACL safely.")
        lines.append(line)
    flags = ["-d"] if kind == "default" else []
    proc = subprocess.run(["/usr/bin/setfacl", "-n", *flags, "--set-file=-", "--", f"/proc/self/fd/{fd}"],
                          pass_fds=[fd], input=("\n".join(lines)+"\n").encode(), timeout=15,
                          env=dict(LC_ALL="C"), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    if proc.returncode and b"Operation not supported" in proc.stderr:
        raise OSError(errno.ENOTSUP, "ACL support unavailable")
    require(not proc.returncode, "ACL restore failed. Check the destination filesystem.")


def times(entry, fd, link=None):
    value = Decimal(str(entry.pax_headers.get("mtime", entry.mtime)))
    if not value.is_finite() or abs(value) > 2**35:
        raise ValueError
    mtime = int(value * 10**9)
    if link is None:
        os.utime(fd, ns=(mtime, mtime))
    else:
        os.utime(link, ns=(mtime, mtime), dir_fd=fd, follow_symlinks=False)


class Tree:
    def __init__(self, data, path, mappings, *, allow_loss=False):
        self.data, self.loss = data, allow_loss
        self.files = [Path(name) for name in data["compose"]["files"]]
        self.held = set(self.files) | DEPLOYMENT_INPUTS
        self.reserved = reserved(self.held)
        self.published = False
        self.sources = {}
        self.edits = {}
        self.reviewed = {}
        self.uneditable = set()
        self.storage = {Path(name):record for name, record in data["storage"].items()}
        self.targets = {Path():Target(path)}
        self.root = self.targets[Path()]
        significant = external(data)
        for key, destination in mappings.items():
            require(key in significant and key.parts[0] != PRIVATE and key not in self.held,
                    "Only included external datasets may be mapped.")
            require(not any(key.is_relative_to(p) or p.is_relative_to(key) for p in self.targets if p.parts),
                    "Overlapping resource mappings.")
            item = significant[key]
            target = Target(destination, item["kind"], True)
            # An absent original mount may expose a perfectly writable directory
            # on the root disk. Deliberate relocation remains a separate choice.
            source = item.get("target") or item.get("source")
            mount = item.get("require_mount")
            base = Path(data["stack_path"])
            if source and mount and destination == Path(os.path.normpath(base/key.parent/source)):
                expected = destination if mount is True else base/mount
                require(target.before["mount"] == str(expected),
                        f"Required mount {expected} missing or different. Verify storage or choose a new mapping.")
            for other in self.targets.values():
                require(not (destination.is_relative_to(other.path) or other.path.is_relative_to(destination)
                             or repo.overlap(target.projected, other.projected)), "Overlapping restore destinations.")
            self.targets[key] = target
        self.warnings = set()
        self.marker = None
        self.started = False

    def capacity(self, extra=(), *, show=True):
        sizes = Counter()
        sizes[Path()] = self.data["archive"]["uncompressed_size"]
        for key in self.targets:
            if key.parts:
                sizes[key] = self.storage[key]["size"]
                sizes[Path()] -= sizes[key]
        require(sizes[Path()] >= 0, "Invalid mapped byte totals.")
        sizes[Path()] += sum(map(len,self.edits.values()))
        totals = Counter()
        devices = {}
        for key, target in self.targets.items():
            dev = target.before["identity"][1]
            totals[dev] += sizes[key]
            devices[dev] = target.before
        for path, size, purpose in extra:
            with fs.folder(path) as (fd, _):
                disk = fs.facts(fd, path)
            require(disk["writable"], "Image storage is not writable.")
            dev = disk["identity"][1]
            totals[dev] += size
            devices[dev] = disk
        if show:
            print("\n  Storage requirements")
            print(table(("Filesystem","Required","Available"),
                        [(devices[k]["mount"],display_size(v+(1<<20)),display_size(devices[k]["available"]))
                         for k,v in totals.items()], right=(1,2)))
        for dev, total in totals.items():
            disk = devices[dev]
            require(total + (1 << 20) <= disk["available"], "Insufficient restore space. Check free blocks and inodes.")

    def locate(self, path):
        for key, target in self.targets.items():
            if key.parts and path.is_relative_to(key):
                return target, path.relative_to(key)
        return self.root, path

    def validate(self, entry, seen):
        path = components(entry.name, self.data["stack"])
        require(path not in seen and path not in self.reserved, "Duplicate or reserved archive member.")
        kind = {tarfile.REGTYPE:"file", tarfile.DIRTYPE:"directory", tarfile.LNKTYPE:"hardlink",
                tarfile.SYMTYPE:"symlink"}.get(entry.type)
        require(kind and not entry.sparse and 0 <= entry.size and (kind == "file" or entry.size == 0)
                and all(0 <= n < 2**32-1 for n in (entry.uid, entry.gid))
                and 0 <= entry.mode <= 0o7777 and (kind == "directory" or not entry.mode & 0o6000),
                "Unsupported type, content or attributes.")
        if path.parts:
            require(seen.get(path.parent) == "directory" and
                    self.storage.get(path.parent, {}).get("backup") != "mountpoint",
                    "Missing real parent, path through a link or data below an excluded mount.")
        if path in (Path(), Path(PRIVATE)):
            require(kind == "directory" and entry.uid in (0, os.geteuid()) and not entry.mode & 0o022,
                    "Unsafe stack or private control directory.")
        if path in self.held:
            require(kind in ("file", "hardlink") and self.locate(path)[0] is self.root,
                    "Deployment inputs must be regular stack files.")
        if kind == "symlink":
            require(meta.text(entry.linkname), "Unsafe symlink text.")
        elif kind == "hardlink":
            earlier = components(entry.linkname, self.data["stack"])
            require(path not in self.targets and earlier not in self.targets,
                    "A mapped file is part of a hardlink set. Restore locally.")
            require(seen.get(earlier) == "file",
                    "Hardlink must reference a prior ordinary file.")
            require(self.locate(earlier)[0].before["identity"][:2] == self.locate(path)[0].before["identity"][:2],
                    "Cannot restore a hardlink across mounts.")
        if record := self.storage.get(path):
            require(not record.get("omitted"), "Archive contains a withheld canary.")
            if record["backup"] == "symlink":
                require(kind == "symlink" and record["target"] == entry.linkname, "Link differs from its manifest.")
            else:
                real_kind = "file" if kind == "hardlink" else kind
                require(real_kind == record["kind"] and (record["backup"] != "mountpoint" or
                        not entry.size and kind != "hardlink"), "Storage member differs from its manifest.")
        seen[path] = kind
        return path, kind

    def notice(self, text):
        if text not in self.warnings:
            warn(text)
            self.warnings.add(text)

    def metadata(self, fd, entry, link=None):
        def apply(label, function, *args, **kwargs):
            try:
                function(*args, **kwargs)
                return True
            except OSError as exc:
                if not self.loss or exc.errno not in CAPABILITY:
                    raise
                self.notice(f"Could not restore {label}. Review filesystem capabilities and access.")
                return False

        if link is not None:
            apply("link ownership", os.chown, link, entry.uid, entry.gid, dir_fd=fd, follow_symlinks=False)
        else:
            owner = apply("ownership", os.fchown, fd, entry.uid, entry.gid)
            mode = apply("mode", os.fchmod, fd, entry.mode)
            apply("access ACL", acl, fd, entry, "access")
            if entry.isdir():
                apply("default ACL", acl, fd, entry, "default")
            info = os.fstat(fd)
            require((not owner or (info.st_uid, info.st_gid) == (entry.uid, entry.gid))
                    and (not mode or stat.S_IMODE(info.st_mode) == entry.mode),
                    "Filesystem altered ownership or mode.")
        for name, value in entry.pax_headers.items():
            if not name.startswith("SCHILY.xattr."):
                continue
            key = name.removeprefix("SCHILY.xattr.")
            if key in ("system.posix_acl_access", "system.posix_acl_default"):
                continue
            if not key.startswith("user.") or link is not None:
                self.notice("Skipped privileged or unsupported extended attributes. Review application requirements.")
                continue
            try:
                os.setxattr(fd, key, os.fsencode(value))
            except OSError as exc:
                if exc.errno not in CAPABILITY | {errno.E2BIG}:
                    raise
                self.notice("Some user attributes could not be restored.")
        self.timestamp(fd, entry, link)
        os.fsync(fd)

    def timestamp(self, fd, entry, link=None):
        try:
            times(entry, fd, link)
        except (OverflowError, InvalidOperation, ValueError):
            self.notice("Modification time outside supported range.")
        except OSError as exc:
            if exc.errno not in CAPABILITY | {errno.EINVAL, errno.EOVERFLOW}:
                raise
            self.notice("Some modification times could not be restored.")

    @contextmanager
    def reserve(self, files, manifest):
        with ExitStack() as pool:
            pending = {signal.SIGINT, signal.SIGTERM, signal.SIGHUP}
            mask = signal.pthread_sigmask(signal.SIG_BLOCK, pending)
            try:
                self.root.open(pool)
                self.started = True
                self.control = pool.enter_context(fs.descend(self.root.fd, [PRIVATE], create=True, secure=True))
                self.marker = dict(started=meta.utc(), manifest_sha256=manifest, deployment_files=sorted(map(str,files)))
                self.marker["images"] = sorted(self.data["images"])
                self.marker["changes"] = sorted(map(str,self.edits))
                fs.write(self.control, MARK.name, self.marker, guard=self.root.check)
            finally:
                signal.pthread_sigmask(signal.SIG_SETMASK, mask)
            for key, target in self.targets.items():
                if key.parts:
                    target.open(pool)
            yield

    @contextmanager
    def parent(self, path):
        target, relative = self.locate(path)
        require(relative.parts, "Hardlink or path cannot replace a mapped root.")
        with fs.descend(target.fd, relative.parts[:-1]) as fd:
            name = relative.name + (".incomplete" if path in self.held else "")
            yield fd, name

    @contextmanager
    def create(self, path, directory):
        if path in self.targets:
            yield self.targets[path].fd
        elif path == Path(PRIVATE):
            yield self.control
        else:
            with self.parent(path) as (fd, name):
                if directory:
                    os.mkdir(name, 0o700, dir_fd=fd)
                    with fs.descend(fd, [name], secure=True) as child:
                        yield child
                else:
                    child = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
                    try:
                        yield child
                    finally:
                        os.close(child)

    def write(self, archive, entry, path, kind):
        if kind == "directory":
            with self.create(path, True):
                self.directories[path] = entry
        elif path in self.edits:
            with archive.extractfile(entry) as src:
                require(entry.size == len(self.sources[path]) and src.read() == self.sources[path],
                        "Compose source changed since preflight.")
            original = path.with_name(path.name+".original")
            for name, body in ((original,self.sources[path]), (path,self.edits[path])):
                with self.create(name, False) as fd, os.fdopen(os.dup(fd),"wb") as out:
                    require(out.write(body) == len(body), "Short write restoring Compose input.")
                    out.flush()
                    self.metadata(fd,entry)
        elif kind == "file":
            with self.create(path, False) as fd, os.fdopen(os.dup(fd), "wb") as out:
                count = 0
                with archive.extractfile(entry) as src:
                    while chunk := src.read(fs.CHUNK):
                        count += out.write(chunk)
                require(count == entry.size, "Incomplete restored file.")
                out.flush()
                self.metadata(fd, entry)
        else:
            with self.parent(path) as (fd, name):
                if kind == "symlink":
                    os.symlink(entry.linkname, name, dir_fd=fd)
                    self.metadata(fd, entry, name)
                else:
                    earlier = components(entry.linkname, self.data["stack"])
                    with self.parent(earlier) as (source, first):
                        require(stat.S_ISREG(os.stat(first, dir_fd=source, follow_symlinks=False).st_mode),
                                "Hardlink target changed.")
                        os.link(first, name, src_dir_fd=source, dst_dir_fd=fd, follow_symlinks=False)

    def inspect(self, stream, write=False):
        """The preflight reader and extracting reader enforce the same closed member set."""
        reader = HashReader(stream)
        seen, sizes = {}, Counter()
        total = captured = 0
        self.directories = {}
        expected = self.data["archive"]
        with gzip.GzipFile(fileobj=reader, mode="rb") as plain:
            with tarfile.open(fileobj=plain, mode="r:", stream=True, tarinfo=Member) as archive:
                for entry in archive:
                    path, kind = self.validate(entry, seen)
                    if entry.size:
                        total += entry.size
                        require(total <= expected["uncompressed_size"], "Contents exceed advertised size.")
                        for key in (path, *path.parents):
                            if key in self.storage:
                                sizes[key] += entry.size
                                require(sizes[key] <= self.storage[key]["size"], "Storage size exceeded.")
                    if write:
                        self.write(archive, entry, path, kind)
                    elif kind == "hardlink":
                        self.uneditable.add(components(entry.linkname, self.data["stack"]))
                    elif path in self.files and entry.size <= fs.MAX_JSON and captured+entry.size <= 8<<20:
                        with archive.extractfile(entry) as src:
                            self.sources[path] = src.read()
                        captured += entry.size
            while block := plain.read(fs.CHUNK):
                require(not any(block), "Additional data beyond archive end.")
        check_digest(reader.result(), expected)
        require(total == expected["uncompressed_size"] and all(seen.get(p) in ("file", "hardlink") for p in self.files),
                "Missing deployment files or inconsistent uncompressed size.")
        for key, record in self.storage.items():
            require((key in seen or record.get("omitted")) and record["size"] == sizes[key],
                    "Missing or inconsistent storage contents.")
        for path in self.files:
            original = path.with_name(path.name+".original")
            if original in seen or original in self.storage or len(os.fsencode(original.name)) > 255:
                self.uneditable.add(path)
        return self.held.intersection(seen)

    def mapped_links(self):
        for key, target in self.targets.items():
            if not key.parts:
                continue
            target.check()
            with fs.descend(self.root.fd, key.parts[:-1]) as fd:
                if self.storage[key]["type"] == "symlink":
                    os.symlink(str(target.path), key.name, dir_fd=fd)
                else:
                    # The operator owns mount provisioning. No data or marker is fabricated.
                    if self.storage[key].get("canary") != ".":
                        if target.kind == "directory":
                            os.mkdir(key.name, 0o700, dir_fd=fd)
                        else:
                            self.notice(f"Provide the file mount at ./{key} manually. No placeholder created.")
                    self.notice(f"Arrange a direct mount of {target.path} at {self.root.path/key} before use.")
                os.fsync(fd)

    def check(self):
        """The marker and the recovered tree must still be visible at the approved names."""
        for target in self.targets.values():
            target.check()
        with fs.descend(self.root.fd, [PRIVATE]) as control:
            require(fs.identity(control) == fs.identity(self.control), "Restore control directory changed.")
        require(fs.metadata(self.control, MARK.name)["data"] == self.marker, "Restore marker changed.")

    def record_edits(self):
        if not self.edits:
            return
        if self.storage.get(Path(localfiles.STATE), {}).get("omitted"):
            self.notice("Stack state deliberately omitted. Record the Compose changes manually.")
            return
        name = Path(localfiles.STATE).name
        previous = None
        try:
            with fs.reading(self.control, name) as (src, _):
                fs.trusted(src.fileno(), final=True)
                require(not os.listxattr(src.fileno()), "Preserve extended state attributes.")
            record = fs.metadata(self.control, name)
            state, previous = record["data"], record["sha256"]
            require(isinstance(state,dict), "Invalid stack state.")
        except FileNotFoundError:
            state = {}
        except (OSError,TypeError,ValueError):
            self.notice("Could not update stack state safely. Record the Compose modifications manually.")
            return
        state["restore"] = dict(started=self.marker["started"],manifest_sha256=self.marker["manifest_sha256"],
                                originals=[f+".original" for f in self.marker["changes"]])
        fs.write(self.control, name, state, previous=previous, guard=self.check)

    def finish(self, held, *, publish=True):
        self.check()
        self.record_edits()
        self.mapped_links()
        self.check()
        for path, entry in reversed(self.directories.items()):
            target, relative = self.locate(path)
            with fs.descend(target.fd, relative.parts) as fd:
                self.metadata(fd, entry)
        self.check()
        if not publish:
            return
        # Make the primary file visible last. No overwrite even after the preflight.
        for path in [*sorted(held - {self.files[0]}), self.files[0]]:
            self.check()
            require(all(native.read_local(p,True) == raw for p,raw in self.reviewed.items()),
                    "Recovered Compose inputs changed before publication.")
            with self.parent(path) as (fd, name):
                fs.publish(fd, name, path.name)
                staged = self.root.path/path.parent/name
                if staged in self.reviewed:
                    self.reviewed[self.root.path/path] = self.reviewed.pop(staged)
                if path.parent in self.directories:
                    self.timestamp(fd, self.directories[path.parent])
                os.fsync(fd)
        with run.lifecycle():
            self.check()
            require(all(native.read_local(p,True) == raw for p,raw in self.reviewed.items()),
                    "Recovered Compose inputs changed during publication.")
            os.unlink(MARK.name, dir_fd=self.control)
            self.published = True
            if Path(PRIVATE) in self.directories:
                self.timestamp(self.control, self.directories[Path(PRIVATE)])
            os.fsync(self.control)
            os.fsync(self.root.fd)
