# File:        lib/accounts.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Inspect and add fixed, non-login application identities.
# SPDX-License-Identifier: 0BSD
import grp
import os
from pathlib import Path
import pwd
import subprocess

import settings


def lookup(function, key):
    try:
        return function(key)
    except KeyError:
        return None


def status(name, spec):
    """Validate both directions of each identity mapping, including existing groups."""
    uid, gid = spec["uid"], spec.get("gid", spec["uid"])
    if (not settings.ACCOUNT.fullmatch(name) or min(uid, gid) < 100 or 65534 in (uid, gid)
            or name in ("root", "nobody", "sudo", "docker", "disk", "shadow", "adm", "systemd-journal")):
        raise ValueError("Choose dedicated, nonprivileged application identities.")
    user = lookup(pwd.getpwnam, name)
    group = lookup(grp.getgrnam, name)
    if group != lookup(grp.getgrgid, gid) or user != lookup(pwd.getpwuid, uid):
        raise ValueError("Account or group collision. Choose unused IDs or correct the declaration.")
    if ((group and (group.gr_gid != gid or set(group.gr_mem) - {name}))
            or any(p.pw_gid == gid and p.pw_name != name for p in pwd.getpwall())
            or set(os.getgrouplist(name, gid)) != {gid}):
        raise ValueError("The group has an unexpected identity or members. Review it manually.")
    if not user:
        return "user" if group else "group and user"
    if (not group or (user.pw_uid, user.pw_gid) != (uid, gid)
            or user.pw_shell not in ("/bin/false", "/usr/sbin/nologin", "/sbin/nologin", "/usr/bin/false")
            or user.pw_dir not in ("/nonexistent", "/var/empty")):
        raise ValueError("Existing identity differs. Review login, home and groups manually.")
    if not os.geteuid():
        with Path("/etc/shadow").open() as entries:
            if not any(line.startswith((name+":!", name+":*")) for line in entries):
                raise ValueError("Cannot confirm a locked local password. Review the account.")
    else:
        raise PermissionError("Check the password lock as root.")
    return None


def create(name, spec):
    """Reinspect before each addition. Never change a pre-existing account."""
    def run(*command):
        subprocess.run(command, env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"},
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       check=True, timeout=30)

    uid, gid = str(spec["uid"]), str(spec.get("gid", spec["uid"]))
    if status(name, spec) == "group and user":
        run("/usr/sbin/groupadd", "--system", "--gid", gid, "--", name)
    if status(name, spec) == "user":
        run("/usr/sbin/useradd", "--system", "--uid", uid, "--gid", gid, "--no-create-home",
            "--no-user-group", "--home-dir", "/nonexistent", "--shell", "/usr/sbin/nologin",
            "--no-log-init", "--", name)
    if status(name, spec):
        raise ValueError("Could not verify the new account.")


def ownership(text, declarations):
    if not text:
        return None, None
    if not settings.owner_syntax(text):
        raise ValueError("Check the resolved owner and group.")
    user, _, group = text.partition(":")
    if ":" not in text:
        group = user

    def resolve(key, group):
        if not key:
            return None
        if key.isdecimal():
            return int(key)
        if key in declarations:
            entry = declarations[key]
            return entry.get("gid", entry["uid"]) if group else entry["uid"]
        try:
            return grp.getgrnam(key).gr_gid if group else pwd.getpwnam(key).pw_uid
        except KeyError:
            raise ValueError("Unknown host identity. Supply a numeric ID or prepare the named account.") from None

    return resolve(user, False), resolve(group, True)
