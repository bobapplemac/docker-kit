# File:        lib/receiver.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Filesystem operations for local repositories and one-shot OpenSSH streams.
# SPDX-License-Identifier: 0BSD
"""Self-contained Linux receiver. No Docker, installed agent or third-party modules."""
from contextlib import contextmanager
import ctypes
import errno
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import stat
import struct
import sys

MARKER = ".docker-kit.json"
FORMAT = "docker-kit.destination/1"
MAX_JSON = 2 << 20
CHUNK = 1 << 20


class Refusal(ValueError):
    """A path, provenance or safety check could not be established."""


def require(ok, reason):
    if not ok:
        raise Refusal(reason)


def unique(items):
    obj = dict(items)
    require(len(items) == len(obj), "Duplicate JSON field.")
    return obj


def invalid(_):
    raise Refusal("Unsupported JSON number.")


def decode(raw):
    try:
        return json.loads(raw, object_pairs_hook=unique, parse_constant=invalid)
    except (ValueError, UnicodeError, RecursionError):
        raise Refusal("Invalid or ambiguous JSON.") from None


def encode(obj):
    return (json.dumps(obj, indent=2, sort_keys=True, allow_nan=False, ensure_ascii=False)+"\n").encode()


def mount_id(fd):
    with open(f"/proc/self/fdinfo/{fd}") as info:
        for line in info:
            if line.startswith("mnt_id:"):
                return int(line.split()[1])
    raise Refusal("Cannot verify mount ID.")


def mounts(pathname="/proc/self/mountinfo"):
    """Read a complete, bounded mount table. Mount IDs belong to this view only."""
    table = {}
    with open(pathname, "rb") as info:
        raw = info.read((4 << 20) + 1)
    require(len(raw) <= 4 << 20 and raw.endswith(b"\n") and raw.count(b"\n") <= 16384,
            "Missing or oversized mount table.")
    def path(text):
        return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), text)
    for line in raw.splitlines(keepends=True):
        fields = os.fsdecode(line).split(" ")
        i = fields.index("-", 6)
        mid = int(fields[0])
        require(mid not in table and len(fields) >= i + 4, "Invalid mount record.")
        # Cover source, mount root, propagation and flags without disclosing mount options.
        table[mid] = dict(root=path(fields[3]), point=path(fields[4]),
                          fs=fields[i+1], signature=hashlib.sha256(line).hexdigest())
    return table


def generation(fd):
    # Linux UAPI <linux/stat.h>, struct statx. Unlike the fdinfo ID, the
    # extended mount ID (Linux 6.8+) cannot be reused before reboot.
    record = ctypes.create_string_buffer(256)
    unique, btime, empty_path = 0x4000, 0x800, 0x1000
    if ctypes.CDLL(None, use_errno=True).statx(fd, b"", empty_path, unique | btime, record):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))
    mask, = struct.unpack_from("=I", record)
    identifier = struct.unpack_from("=Q", record, 0x90)[0] if mask & unique else None
    born = list(struct.unpack_from("=qI", record, 0x50)) if mask & btime else None
    return [identifier, born]


def identity(fd, table=None):
    info = os.fstat(fd)
    mid = mount_id(fd)
    mount = (mounts() if table is None else table).get(mid)
    require(mount, "Cannot establish mounted storage identity.")
    return [mid, info.st_dev, info.st_ino, [mount["signature"], *generation(fd)]]


def trusted(fd, *, final=False):
    info = os.fstat(fd)
    require(info.st_uid in (0, os.geteuid()) and (not info.st_mode & 0o022
            or not final and info.st_mode & stat.S_ISVTX), "Check directory ownership and write permissions.")


@contextmanager
def folder(path, *, create=False, nearest=False, secure=False):
    """Open real directory components only. Never continue a write via a path lookup from /."""
    require(path.anchor == "/" and ".." not in path.parts, "Expected absolute path without traversal.")
    fd = os.open("/", os.O_DIRECTORY)
    try:
        current = Path("/")
        for part in path.parts[1:]:
            if secure:
                trusted(fd)
            try:
                child = os.open(part, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            except FileNotFoundError:
                if create:
                    os.mkdir(part, 0o700, dir_fd=fd)
                    os.fsync(fd)
                    child = os.open(part, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                elif nearest:
                    break
                else:
                    raise
            os.close(fd)
            fd = child
            current /= part
        if secure:
            trusted(fd, final=current == path)
        require(os.readlink(f"/proc/self/fd/{fd}") == str(current), "Directory moved during inspection.")
        yield fd, current
    finally:
        os.close(fd)


def facts(fd, path, required=None):
    table = mounts()
    key = identity(fd, table)
    mount = table[key[0]]
    if required:
        require(mount["point"] == str(path if required is True else required),
                "Required filesystem is missing or a different mount intervenes.")
    info = os.fstatvfs(fd)
    return dict(identity=key, directory=str(path), mount=mount["point"], fs=mount["fs"],
                backing=str(Path(mount["root"])/path.relative_to(mount["point"])),
                available=info.f_bavail * info.f_frsize, total=info.f_blocks * info.f_frsize,
                writable=os.access(".", os.W_OK | os.X_OK, dir_fd=fd) and not info.f_flag & os.ST_RDONLY)


def token(info):
    return [info.st_dev, info.st_ino, info.st_ctime_ns, info.st_size]


@contextmanager
def regular(fd, name, expected=None):
    """Pin identity with O_PATH. Inventory never opens payloads for data access."""
    path = os.open(name, os.O_PATH | os.O_NOFOLLOW, dir_fd=fd)
    try:
        info = os.fstat(path)
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and mount_id(path) == mount_id(fd),
                "Expected a regular, non-mounted, single-link file.")
        require(expected is None or expected == token(info), "File changed since inspection.")
        yield path, token(info)
        require(token(info) == token(os.stat(name, dir_fd=fd, follow_symlinks=False)),
                "File changed during inspection.")
    finally:
        os.close(path)


@contextmanager
def reading(fd, name, expected=None):
    with regular(fd, name, expected) as (path, stamp):
        with open(f"/proc/self/fd/{path}", "rb") as src:
            yield src, stamp


def metadata(fd, name):
    with reading(fd, name) as (src, stamp):
        require(stamp[-1] <= MAX_JSON, "Metadata exceeds 2 MiB.")
        raw = src.read(MAX_JSON+1)
        require(len(raw) == stamp[-1], "Metadata changed during read.")
        return dict(data=decode(raw), stamp=stamp, sha256=hashlib.sha256(raw).hexdigest())


def marker(fd):
    try:
        record = metadata(fd, MARKER)["data"]
    except FileNotFoundError:
        return None
    require(isinstance(record, dict) and record.get("schema") == FORMAT
            and isinstance(record.get("hostname"), str)
            and re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", str(record.get("uuid"))),
            "Malformed or unsupported destination marker.")
    return record


def preview(path, required=None, secure=True):
    with folder(path, nearest=True, secure=secure) as (fd, found):
        data = facts(fd, found, required if required is not True else str(path))
        exists = path == found
        entries = set(os.listdir(fd)) if exists else set()
        data.update(exists=exists, marker=marker(fd) if exists else None,
                    contents="missing" if not exists else "empty" if not entries else
                    "repository" if entries & {"images", "stacks"} else "other")
        return data


def digest(src, dest=None, limit=None):
    checksum = hashlib.sha256()
    size = 0
    while chunk := src.read(CHUNK):
        size += len(chunk)
        require(limit is None or size <= limit, "Stream exceeds the expected length.")
        if dest:
            require(dest.write(chunk) == len(chunk), "Short write.")
        checksum.update(chunk)
    return dict(size=size, sha256=checksum.hexdigest())


def publish(fd, tmp, name):
    # Linux RENAME_NOREPLACE. Never fall back to a clobbering rename.
    rename = ctypes.CDLL(None, use_errno=True).renameat2
    if rename(fd, os.fsencode(tmp), fd, os.fsencode(name), 1):
        code = ctypes.get_errno()
        if code in (errno.EINVAL, errno.ENOSYS, errno.EOPNOTSUPP):
            os.link(tmp, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
            os.unlink(tmp, dir_fd=fd)
        else:
            raise OSError(code, os.strerror(code))


def write(fd, name, content, *, guard, transfer=None, previous=None, probe=False):
    """Verify bytes after close. Only a compare-before-replace edit may replace metadata."""
    tmp = ".docker-kit-" + secrets.token_hex(16)
    if transfer is None:
        raw = encode(content)
        require(len(raw) <= MAX_JSON, "Metadata exceeds 2 MiB.")
        content = io.BytesIO(raw)
        transfer = dict(size=len(raw), sha256=hashlib.sha256(raw).hexdigest())
    guard()
    out = os.open(tmp, os.O_WRONLY | os.O_EXCL | os.O_CREAT, 0o600, dir_fd=fd)
    try:
        with os.fdopen(out, "wb") as dest:
            require(digest(content, dest, transfer["size"]) == transfer, "Transfer integrity failure.")
            dest.flush()
            os.fsync(dest.fileno())
        with reading(fd, tmp) as (src, _):
            require(digest(src) == transfer, "Receiver checksum mismatch.")
        guard()
        if probe:
            return
        if previous:
            require(metadata(fd, name)["sha256"] == previous, "Concurrent metadata edit. Inspect again.")
            os.replace(tmp, name, src_dir_fd=fd, dst_dir_fd=fd)
        else:
            publish(fd, tmp, name)
        tmp = None
        os.fsync(fd)
    finally:
        if tmp:
            guard()
            os.unlink(tmp, dir_fd=fd)


def subdir(fd, part, create=False):
    try:
        child = os.open(part, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
    except FileNotFoundError:
        if not create:
            raise
        os.mkdir(part, 0o700, dir_fd=fd)
        os.fsync(fd)
        child = os.open(part, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
    try:
        require(mount_id(fd) == mount_id(child), "Unexpected nested repository mount.")
        return child
    except BaseException:
        os.close(child)
        raise


def check_base(root, path, request, *, initializing=False):
    with folder(path, secure=True) as (now, _):
        actual = facts(now, path, request.get("require_mount"))
        require(actual["identity"] == request["identity"] == identity(root),
                "Repository storage changed. Review the destination.")
        found = marker(root)
        require((not initializing and found and found == request.get("owner")) or
                (initializing and found is None), "Destination ownership missing or changed. Use setup.")
        return actual


@contextmanager
def provision(path, before):
    """Create only below the reviewed and still pinned parent, on its filesystem."""
    with folder(path, nearest=True, secure=True) as (parent, found):
        require(str(found) == before["directory"] and identity(parent) == before["identity"], "Storage changed before directory creation.")
        fd = os.dup(parent)
        try:
            for part in path.relative_to(found).parts:
                os.mkdir(part, 0o700, dir_fd=fd)
                os.fsync(fd)
                child = subdir(fd, part)
                os.close(fd)
                fd = child
                trusted(fd, final=True)
            with folder(path, secure=True) as (current, _):
                require(identity(current) == identity(fd), "Directory moved during creation.")
            yield fd
        finally:
            os.close(fd)


def initialize(request, path):
    before = preview(path, request.get("require_mount"))
    require(not before["marker"] and before["identity"] == request["identity"]
            and before["contents"] == request["contents"], "Destination changed during review.")
    with provision(path, before) as fd:
        now = facts(fd, path, request.get("require_mount"))
        require(now["identity"][0] == before["identity"][0] and
                (not before["exists"] or now["identity"] == before["identity"]),
                "Destination changed during creation.")
        request["identity"] = now["identity"]
        guard = lambda: check_base(fd, path, request, initializing=True)
        if before["contents"] in ("empty", "missing"):
            require(not os.listdir(fd), "Destination is no longer empty.")
        write(fd, "unused", {}, guard=guard, probe=True)
        for part in ("images", "stacks"):
            guard()
            child = subdir(fd, part, create=True)
            try:
                trusted(child, final=True)
            finally:
                os.close(child)
        write(fd, MARKER, request["owner"], guard=guard)
        return now


STACK = re.compile(r"[a-z0-9][a-z0-9_-]{0,127}")
TEMP = re.compile(r"\.docker-kit-[a-f0-9]{32}")


def location(parts):
    if len(parts) == 2 and parts[0] == "images":
        return bool(re.fullmatch(r"[0-9a-f]{64}\.(?:json|tar\.gz)", parts[1]))
    if len(parts) == 3 and parts[0] == "stacks" and STACK.fullmatch(parts[1]):
        return bool(re.fullmatch(parts[1] + r"-[0-9]{8}-[0-9]{6}Z\.(?:json|tar\.gz)", parts[2]))
    return False


@contextmanager
def descend(root, parts, create=False, secure=False):
    fd = os.dup(root)
    try:
        for part in parts:
            child = subdir(fd, part, create=create)
            os.close(fd)
            fd = child
            if secure:
                trusted(fd, final=True)
        yield fd
    finally:
        os.close(fd)


def inventory(root, *, stacks_only=False, stamps_only=False):
    """One bounded response. Read manifests and file identities only, never follow trust failures."""
    result = {}
    budget = 64 << 20

    def visit(fd, prefix):
        nonlocal budget
        for name in sorted(os.listdir(fd)):
            if not prefix and stacks_only and name != "stacks":
                continue
            if TEMP.fullmatch(name) or not prefix and name == MARKER:
                continue
            parts = [*prefix, name]
            key = "/".join(parts)
            budget -= len(key) + 256
            require(budget > 0, "Inventory exceeds metadata inspection limit.")
            if not prefix and name in ("stacks", "images") or prefix == ["stacks"] and STACK.fullmatch(name):
                try:
                    with descend(fd, [name], secure=True) as child:
                        visit(child, parts)
                except (Refusal, OSError):
                    result[key] = {"error": "Unreadable or unsafe repository directory."}
                continue
            if not location(parts):
                result[key] = {"error": "Unrecognized entry. Left untouched."}
                continue
            try:
                with regular(fd, name) as (path, stamp):
                    trusted(path, final=True)
                    require(os.access(f"/proc/self/fd/{path}", os.R_OK), "Entry not readable.")
                    if name.endswith(".json") and not (stacks_only or stamps_only):
                        result[key] = metadata(fd, name)
                        require(result[key]["stamp"] == stamp, "Metadata changed during inspection.")
                        budget -= stamp[-1]
                    else:
                        result[key] = dict(stamp=stamp)
            except (Refusal, OSError):
                result[key] = {"error": "Missing, unreadable or malformed entry."}

    names = os.listdir(root)
    for part in ("images", "stacks"):
        if part not in names:
            result[part] = {"error":"Missing repository directory."}
    visit(root, [])
    require(budget >= 0, "Inventory exceeds metadata inspection limit.")
    return result


def inventory_version(rows):
    """Bind a manual deletion warning to every surviving artifact, including images."""
    require(all(row.get("stamp") for row in rows.values()), "Unsafe inventory. Repeat inspection.")
    return hashlib.sha256(encode({name:row["stamp"] for name,row in rows.items()})).hexdigest()


def stack_version(rows):
    """Cheap reachability guard. Recheck stack directory entries without reading file contents."""
    stamps = {name: row.get("stamp") for name, row in rows.items() if name.split("/")[0] == "stacks"}
    require(all(stamps.values()), "Untrusted stack inventory. Reinspect before image cleanup.")
    return hashlib.sha256(encode(stamps)).hexdigest()


def fingerprint(data):
    stable = {k:v for k,v in data.items() if k != "verification"}
    if "image_id" in data:
        # Permit a newer successful verification but detect interrupted proofs.
        stable["verification"] = (data.get("verification") or {}).get("result")
    return hashlib.sha256(encode(stable)).hexdigest()


def pairs(root, proofs):
    """Bounded set of recovery points or image prerequisites, without full archive reads."""
    for name, (stamp, record) in proofs.items():
        parts = (name+".json").split("/")
        require(location(parts), "Unexpected pair name.")
        with descend(root, parts[:-1], secure=True) as directory:
            with reading(directory, parts[-1]) as (src, _):
                trusted(src.fileno(), final=True)
                data = metadata(directory, parts[-1])["data"]
                check = data.get("verification") or {}
                require(fingerprint(data) == record and check.get("result") != "failed" and not check.get("reason"),
                        "Required recovery point or image changed or failed verification.")
            with reading(directory, parts[-1][:-5]+".tar.gz", stamp) as (src, _):
                trusted(src.fileno(), final=True)


def checked_update(fd, name, request, guard):
    """Keep simultaneous human notes and protection changes. Never certify a replacement."""
    current = metadata(fd, name)
    before = request["before"]
    data = current["data"]
    if current["sha256"] != request["previous"]:
        def fixed(record):
            return {k:v for k,v in record.items() if k not in ("note", "protected")}
        require(encode(fixed(data)) == encode(fixed(before)) and type(data.get("protected")) is bool
                and isinstance(data.get("note", ""), str) and len(data.get("note", "")) <= 4096
                and data.get("note", "").isprintable(), "Manifest changed during verification.")
    result = request["verification"]
    archive = name[:-5]+".tar.gz"

    def stamp():
        try:
            with reading(fd, archive) as (_, value):
                return value
        except FileNotFoundError:
            return None

    observed = stamp()
    changed = observed != request["stamp"]
    if changed:
        result = dict(before.get("verification") or {}, last_attempt=result["last_attempt"],
                      result="failed", reason="Archive changed during verification.")

    def recheck():
        guard()
        require(stamp() == observed, "Archive changed during verification update.")

    write(fd, name, dict(data, verification=result), guard=recheck, previous=current["sha256"])
    return dict(changed=changed)


def execute(request, src=None, dest=None):
    op = request["op"]
    path = Path(request["path"])
    require(path.anchor == "/" and ".." not in path.parts and str(path) == request["path"],
            "Use an absolute, unambiguous path.")
    if op == "describe":
        return preview(path, request.get("require_mount"))
    if op == "initialize":
        return initialize(request, path)
    if op in ("read", "stream", "stat"):
        with folder(path.parent) as (fd, _):
            if op == "read":
                return metadata(fd, path.name)
            with reading(fd, path.name, request.get("stamp")) as (source, stamp):
                if op == "stat":
                    return dict(stamp=stamp)
                digest(source, dest)
                return
    readonly = op in ("inventory", "verify")
    with folder(path, secure=not readonly) as (root, _):
        info = facts(root, path, request.get("require_mount"))
        if request.get("identity"):
            require(info["identity"] == request["identity"], "Destination storage replaced.")
        if op == "inventory":
            return inventory(root)
        if not readonly:
            check_base(root, path, request)
        if op == "preflight":
            if stack := request.get("stack"):
                require(STACK.fullmatch(stack), "Invalid stack name.")
                try:
                    with descend(root, ["stacks",stack], secure=True) as child:
                        require(os.access(".", os.W_OK | os.X_OK, dir_fd=child), "Check stack archive access.")
                        if request["probe"]:
                            write(child, "unused", {}, guard=lambda: check_base(root, path, request), probe=True)
                except FileNotFoundError:
                    with descend(root, ["stacks"], secure=True) as parent:
                        require(stack not in os.listdir(parent), "Cannot inspect stack archive directory.")
            pairs(root, request.get("proofs", {}))
            for part in ("images", "stacks"):
                with descend(root, [part], secure=True) as fd:
                    # Setup still verifies both. A stack backup can reuse
                    # read-only images or report a supplementary write failure.
                    if part == "stacks" or request["probe"] and not request.get("stack"):
                        require(os.access(".", os.W_OK | os.X_OK, dir_fd=fd), "Check destination write access.")
            require(info["writable"], "Read-only destination.")
            if request["probe"]:
                write(root, "unused", {}, guard=lambda: check_base(root, path, request), probe=True)
            return info
        parts = request["name"].split("/")
        require(location(parts), "Unexpected repository filename.")
        with descend(root, parts[:-1], create=op == "publish", secure=not readonly) as fd:
            def guard():
                check_base(root, path, request)
                with descend(root, parts[:-1], secure=True) as current:
                    require(os.path.samestat(os.fstat(current), os.fstat(fd)), "Repository directory changed.")
                pairs(root, request.get("proofs", {}))
                if "publication" in request:
                    with reading(fd, name[:-5]+".tar.gz", request["publication"]):
                        pass
            name = parts[-1]
            if op == "verify":
                with reading(fd, name, request["stamp"]) as (source, _):
                    return digest(source)
            if op == "publish":
                require(name.endswith(".tar.gz"), "Expected an archive.")
                write(fd, name, src, transfer=request["transfer"], guard=guard)
                with reading(fd, name) as (_, stamp):
                    return stamp
            elif op == "checked":
                require(name.endswith(".json"), "Expected metadata.")
                return checked_update(fd, name, request, guard)
            elif op == "edit":
                require(name.endswith(".json"), "Expected metadata.")
                write(fd, name, request["data"], guard=guard, previous=request.get("previous"))
            elif op == "remove":
                require(name.endswith(".json"), "Expected a recognized pair.")
                archive = name[:-5]+".tar.gz"
                if request.get("reviewed"):
                    require(inventory_version(inventory(root, stamps_only=True)) == request["reviewed"],
                            "Recovery inventory changed. Review deletion again.")
                if request.get("version"):
                    require(stack_version(inventory(root, stacks_only=True)) == request["version"],
                            "Stack inventory changed. Repeat inspection before GC.")
                # Recheck the selected pair after the potentially long inventory scan.
                guard()
                require(metadata(fd, name)["sha256"] == request["previous"],
                        "Manifest changed during maintenance.")
                with reading(fd, archive, request["stamp"]):
                    pass
                os.unlink(archive, dir_fd=fd)
                os.fsync(fd)
                guard()
                require(metadata(fd, name)["sha256"] == request["previous"],
                        "Manifest changed. Keep remaining evidence.")
                os.unlink(name, dir_fd=fd)
                os.fsync(fd)
            else:
                raise Refusal("Unsupported repository operation.")
    return {}


if __name__ == "__main__":
    try:
        os.umask(0o077)
        args = decode(sys.stdin.buffer.readline(4 << 20))
        answer = execute(args, sys.stdin.buffer, sys.stdout.buffer)
        if answer is not None:
            sys.stdout.buffer.write(encode(answer))
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        # Never echo untrusted paths, mount options or manifest content over stderr.
        sys.exit(5)
