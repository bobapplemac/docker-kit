# File:        lib/repository.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Destination ownership, safe transfers, local status files and host locks.
# SPDX-License-Identifier: 0BSD
"""Share the exact same receiver on a local filesystem and over native SSH."""
from contextlib import contextmanager, ExitStack
import errno
import hashlib
import json
import os
import re
from pathlib import Path
import shlex
import socket
import subprocess
import sys
import uuid

import backup_policy as policy
import receiver as fs
from receiver import Refusal, require

STATE = Path("/var/lib/docker-kit/backup")
OWNERS = Path("/var/lib/docker-kit/backup-owners")
SYSTEM = socket.gethostname()


class Busy(RuntimeError):
    pass


@contextmanager
def lock(operation):
    """Linux abstract socket names disappear even after SIGKILL. No lock file writes."""
    keys = ("backup", "verify") if operation not in ("backup", "verify") else (operation,)
    with ExitStack() as locks:
        for key in keys:
            sock = locks.enter_context(socket.socket(socket.AF_UNIX))
            try:
                sock.bind("\0docker-kit." + key)
            except OSError as error:
                raise Busy(f"Docker Kit {key} lock unavailable. Check active operations.") from error
        yield


@contextmanager
def publishing(destination, name, *, observe=False):
    """Distinguish an active archive/manifest publication window from an abandoned half pair."""
    with socket.socket(socket.AF_UNIX) as sock:
        try:
            sock.bind("\0docker-kit.pair." + key(destination.key, name))
        except OSError as error:
            if not observe or error.errno != errno.EADDRINUSE:
                raise
            yield True
        else:
            yield False


def key(*items):
    return hashlib.sha256(fs.encode(items)).hexdigest()


def local(path):
    try:
        with fs.folder(path.parent, secure=True) as (fd, _):
            return fs.metadata(fd, path.name)["data"]
    except FileNotFoundError:
        return None


def save(path, data):
    with fs.folder(path.parent, secure=True, create=True) as (fd, _):
        try:
            previous = fs.metadata(fd, path.name)["sha256"]
        except FileNotFoundError:
            previous = None
        fs.write(fd, path.name, data, previous=previous, guard=lambda: fs.trusted(fd, final=True))


def command(host):
    require(policy.SSH.fullmatch(host), "Use a native SSH host alias.")
    # Only the fixed receiver code travels in the remote command. Inputs use stdin.
    script = Path(fs.__file__).read_text()
    return ["/usr/bin/ssh", "-T", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
            "-oUpdateHostKeys=no", "-oClearAllForwardings=yes", "-oForwardAgent=no",
            "-oPermitLocalCommand=no", "-oControlPath=none", "-oConnectTimeout=10",
            "-oServerAliveInterval=15", "-oServerAliveCountMax=3", "--", host,
            "exec " + shlex.join(["/usr/bin/python3", "-I", "-B", "-c", script])]


def request_bytes(args):
    line = json.dumps(args, allow_nan=False).encode()+b"\n"
    require(len(line) < 4 << 20, "Repository request is too large.")
    return line


@contextmanager
def channel(host, request, timeout):
    # Large transfers need a wall-clock limit independent of stalled pipes.
    with subprocess.Popen(["/usr/bin/timeout", "-k", "10", str(timeout), *command(host)],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
        try:
            process.stdin.write(request_bytes(request))
            yield process
            require(not process.wait(), "SSH receiver failed. Check storage, credentials and host verification.")
        except BaseException:
            process.kill()
            process.wait()
            raise


def call(host, request, src=None):
    if not host:
        return fs.execute(request, src)
    try:
        with channel(host, request, 86400 if src or request["op"] == "verify" else 120) as proc:
            if src:
                fs.digest(src, proc.stdin, request["transfer"]["size"])
            proc.stdin.close()
            raw = proc.stdout.read((128 << 20)+1)
            require(len(raw) <= 128 << 20, "SSH receiver output exceeds inspection limit.")
    except BrokenPipeError:
        raise Refusal("SSH stream interrupted. Check remote storage and connectivity.") from None
    return fs.decode(raw)


def manifest_address(address):
    """Parse an explicit local or SSH manifest location without following path components."""
    alias, separator, path = address.partition(":")
    if separator and "/" not in alias:
        require(policy.SSH.fullmatch(alias) and policy.literal(path), "Use SSH-ALIAS:/absolute/path.json.")
        host, name = alias, Path(path)
    else:
        host, name = "", Path(address).absolute()
    require(address.isprintable() and 0 < len(address) <= 8192 and name.suffix == ".json"
            and ".." not in name.parts, "Select a portable JSON manifest. Legacy tarballs require manual review.")
    return host, name


def location(spec):
    return (spec.get("ssh", ""), spec["path"])


def label(spec):
    return (spec["ssh"]+":" if spec.get("ssh") else "") + spec["path"]


def overlap(first, second):
    """Compare physical paths too, including same-device bind mounts."""
    if first["identity"][1] != second["identity"][1]:
        return False
    a, b = Path(first["backing"]), Path(second["backing"])
    return a.is_relative_to(b) or b.is_relative_to(a)


def projected(path, facts):
    return dict(facts, backing=str(Path(facts["backing"])/Path(path).relative_to(facts["directory"])))


def space(info, needed, reserve):
    return info["available"] >= needed + policy.reserve(reserve, info["total"])


class Repository:
    def __init__(self, spec):
        self.host, self.path = location(spec)
        if not policy.literal(self.path) or self.host and not policy.SSH.fullmatch(self.host):
            raise Refusal("Unsupported destination address.")
        self.spec = spec
        self.label = label(spec)
        self.key = key(self.host, self.path)
        self.ledger = OWNERS / (self.key + ".json")
        self.identity = None
        self.owner = None
        self.info = None

    def request(self, op, src=None, **details):
        if op in ("remove","edit","checked","publish"):
            require(self.owner and self.owner == local(self.ledger), "Destination ownership changed. Review again.")
        options = dict(path=self.path, require_mount=self.spec.get("require_mount"),
                       identity=self.identity, owner=self.owner, op=op, **details)
        return call(self.host, options, src)

    def describe(self):
        data = self.request("describe")
        self.info = projected(self.path, data)
        if data["exists"]:
            require(not self.identity or self.identity == data["identity"],
                    "Destination identity changed. Check the filesystem.")
            self.identity = data["identity"]
        return data

    def owned(self, data):
        record = local(self.ledger)
        require(record and record == data["marker"] and record.get("hostname") == SYSTEM,
                "Missing or foreign ownership. Check the filesystem and review docker-backup setup.")
        self.owner = record

    def initialize(self, before, *, adopt=False):
        """Called only after operator review in setup."""
        if before["marker"]:
            self.owned(before)
        else:
            require(adopt or before["contents"] in ("empty", "missing"),
                    "Review nonempty storage and explicitly authorize adoption.")
            self.identity = before["identity"]
            self.owner = dict(schema=fs.FORMAT, hostname=SYSTEM, uuid=str(uuid.uuid4()))
            info = self.request("initialize", contents=before["contents"])
            self.identity = info["identity"]
            save(self.ledger, self.owner)
        self.preflight(True)

    def preflight(self, probe=False):
        data = self.describe()
        require(data["exists"], "Missing destination. Check mounts or run setup.")
        self.owned(data)
        self.info = self.request("preflight", probe=probe)
        return self.info

    def inventory(self):
        return self.request("inventory")

    def publish(self, name, path, archive):
        with path.open("rb") as src:
            return self.request("publish", src=src, name=name,
                         transfer={k: archive[k] for k in ("size", "sha256")})

    def edit(self, name, data, previous=None, *, proofs=None, stamp=None):
        self.request("edit", name=name, data=data, previous=previous, proofs=proofs or {},
                     **({"publication":stamp} if stamp is not None else {}))

    def commit_pair(self, name, data, stamp, proofs=None):
        require(stamp and stamp[-1] == data["archive"]["size"], "Receiver did not confirm archive publication.")
        self.request("edit", name=name+".json", data=data, previous=None, publication=stamp, proofs=proofs or {})

    def checked(self, pair, verification):
        return self.request("checked", name=pair.name+".json", previous=pair.previous,
                     before=pair.data, stamp=pair.stamp, verification=verification)

    def verify(self, name, stamp):
        return self.request("verify", name=name, stamp=stamp)

    def remove(self, name, previous, stamp, **guards):
        self.request("remove", name=name, previous=previous, stamp=stamp, **guards)


@contextmanager
def stream(host, path, stamp):
    if not host:
        with fs.folder(path.parent) as (fd, _), fs.reading(fd, path.name, stamp) as (src, _):
            yield src
    else:
        with channel(host, dict(op="stream", path=str(path), stamp=stamp), 86400) as proc:
            proc.stdin.close()
            yield proc.stdout
            require(not proc.stdout.read(1), "Unexpected data in SSH stream.")


class Stage:
    """One private invocation directory. No recursive deletion or wildcard cleanup."""
    FILES = {"image.tar.gz", "stack.tar.gz", "members"}

    def __init__(self, spec):
        self.spec = spec
        self.root = Path(spec["path"])
        self.required = spec.get("require_mount")
        self.shared = None
        require(len(self.root.parts) >= 3 and self.root.parts[1] not in
                ("root", "etc", "sys", "dev", "run", "proc", "usr", "bin", "sbin", "boot", "lib", "lib64")
                and not self.root.is_relative_to("/var/lib/docker-kit")
                and not self.root.is_relative_to("/var/lib/docker"), "Choose dedicated local staging storage.")
        self.record = STATE/"staging"/(key(str(self.root))+".json")
        self.before = self.inspect()
        self.fd = None

    def inspect(self):
        with fs.folder(self.root, nearest=True, secure=True) as (fd, current):
            data = fs.facts(fd, current, str(self.root) if self.required is True else self.required)
            require(data["writable"], "Staging is not writable. Check access and storage.")
            return projected(self.root, data)

    def cleanup(self, root, receipt):
        if not receipt:
            return
        name = receipt["name"]
        require(fs.TEMP.fullmatch(name), "Review staging ownership.")
        require(name in os.listdir(root), "Recorded staging directory missing. Review its location and receipt.")
        with fs.descend(root, [name], secure=True) as fd:
            require(fs.identity(fd) == receipt["identity"], "Staging replaced. Review prior work manually.")
            names = set(os.listdir(fd))
            require(all(n in self.FILES or re.fullmatch(r"empty-[0-9]+", n) for n in names), "Unrecognized staging data. Review manually.")
            for item in names:
                with fs.reading(fd, item):
                    pass
                os.unlink(item, dir_fd=fd)
        os.rmdir(name, dir_fd=root)

    @contextmanager
    def use(self):
        if self.shared:
            self.shared.request("preflight", probe=False)
        with fs.provision(self.root, self.before) as root:
            actual = fs.facts(root, self.root, self.required)
            self.before = actual
            self.cleanup(root, local(self.record))
            name = ".docker-kit-" + uuid.uuid4().hex
            os.mkdir(name, 0o700, dir_fd=root)
            with fs.descend(root, [name], secure=True) as fd:
                receipt = dict(name=name, identity=fs.identity(fd))
                self.fd = fd
                self.receipt = receipt
                self.path = Path(f"/proc/self/fd/{fd}")
                self.base = actual["identity"]
                try:
                    save(self.record, receipt)
                    yield self
                finally:
                    prior = sys.exception()
                    try:
                        self.check()
                        self.cleanup(root, receipt)
                        self.record.unlink(missing_ok=True)
                    except (OSError, ValueError):
                        if not prior:
                            raise
                        print("WARN  Staging cleanup incomplete. Inspect storage before retrying.", file=sys.stderr)
                    finally:
                        self.fd = None

    def check(self):
        if self.shared:
            self.shared.request("preflight", probe=False)
        facts = self.inspect()
        require(facts["identity"] == self.base and fs.mount_id(self.fd) == self.base[0]
                and os.readlink(self.path) == str(self.root/self.receipt["name"])
                and fs.identity(self.fd) == self.receipt["identity"],
                "Staging changed. Inspect storage before retrying.")
        return facts
