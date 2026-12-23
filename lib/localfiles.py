# File:        lib/localfiles.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Private, atomic deployment-local writes.
# SPDX-License-Identifier: 0BSD
import fcntl
import os
from pathlib import Path
import secrets
import stat

import lint
import native

LOCAL = ".docker-kit/config.yaml"
STATE = ".docker-kit/state.json"


def private_directory(base, create=False):
    folder = base/".docker-kit"
    if create and not os.path.lexists(folder):
        folder.mkdir(mode=0o700)
    if os.path.lexists(folder) and not native.trusted(folder, directory=True):
        raise ValueError("Review ownership and permissions of .docker-kit. Use a real, private directory.")
    return folder


def read(path):
    """Absent is distinct from unsafe, empty or inaccessible."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if info.st_nlink != 1 or not native.trusted(path):
        raise ValueError("Use a regular, single-link file owned by the administrator without shared writes.")
    return lint.read_source(path)


def write(path, raw, before, *, inputs=None, identity=None):
    """Lock the directory, reject concurrent changes and publish a private file."""
    base = path.parent if path.name == ".env" else path.parent.parent
    if (path not in (base/".env", base/LOCAL, base/STATE) or base.resolve() != base
            or not native.trusted(base, directory=True) or len(raw) > lint.MAX_BYTES):
        raise ValueError("Unsafe deployment-local destination or size.")
    if path.parent != base:
        private_directory(base, create=True)
    _publish(path, raw, before, inputs, identity, 0o600)


def system(path, raw, before, identity):
    """The backup wizard has exactly two system files it can change."""
    if (os.geteuid() or path not in (Path("/etc/docker-kit.yaml"), Path("/etc/cron.d/docker-kit-backup"))
            or path.parent.resolve() != path.parent or len(raw) > 262144):
        raise ValueError("Unsafe system destination or size.")
    mode = stat.S_IMODE(identity.st_mode) if identity else 0o644
    if mode not in (0o644, 0o600, 0o400):
        raise ValueError("Check system file permissions.")
    _publish(path, raw, before, None, identity, mode)


def _publish(path, raw, before, inputs, identity, mode):
    folder = os.open(path.parent, os.O_DIRECTORY | os.O_NOFOLLOW)
    tmp = ".kit-" + secrets.token_hex(12)
    try:
        fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if not native.trusted(path.parent, directory=True):
            raise ValueError("Unsafe settings directory.")
        fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=folder)
        try:
            with os.fdopen(fd, "wb") as dest:
                if before is not None:
                    info = path.lstat()
                    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                            or os.listxattr(path, follow_symlinks=False)
                            or identity and not same(info, identity)):
                        raise ValueError("File identity or extra attributes require manual review.")
                    os.fchown(dest.fileno(), -1, info.st_gid)
                os.fchmod(dest.fileno(), mode)
                dest.write(raw)
                dest.flush()
                os.fsync(dest.fileno())
            for source, expected in (inputs or {}).items():
                if source != path and ((expected is None and os.path.lexists(source))
                                       or (expected is not None and lint.read_source(source) != expected)):
                    raise ValueError("Deployment inputs changed. Inspect again.")
            if (not os.path.samestat(os.fstat(folder), path.parent.lstat())
                    or read(path) != before or before is not None and not same(info, path.lstat())):
                raise ValueError("Local file changed. Inspect again.")
            if before is None:
                os.link(tmp, path.name, src_dir_fd=folder, dst_dir_fd=folder)
            else:
                os.replace(tmp, path.name, src_dir_fd=folder, dst_dir_fd=folder)
                tmp = None
        finally:
            if tmp:
                os.unlink(tmp, dir_fd=folder)
        os.fsync(folder)
    finally:
        os.close(folder)


def same(a, b):
    return os.path.samestat(a, b) and a.st_ctime_ns == b.st_ctime_ns
