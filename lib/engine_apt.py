# File:        lib/engine_apt.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Authorize the exact package actions in a single destructive Engine transaction.
# SPDX-License-Identifier: 0BSD
"""Debian APT v3 hook. Never print or store the protocol's configuration section."""
from collections import Counter
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import engine_safety as safety
from engine_safety import CE, HOST, Refusal, command, fs, regular, require

DEBIAN = ("docker.io", "docker-cli", "docker-compose", "docker-doc", "docker-buildx", "containerd", "runc")
INSTALL = Path("/usr/local/lib/docker-kit")
OPTIONS = ["-o", "DPkg::Lock::Timeout=30", "-o", "APT::Get::AutomaticRemove=false",
           "-o", "Acquire::http::Timeout=20", "-o", "Acquire::https::Timeout=20",
           "-o", "APT::Get::Purge=false", "-o", "DPkg::Options::=--force-confold",
           "--no-install-recommends"]
HANDOFF = "Review installed versions with dpkg-query and use native APT for unsupported changes."


def receipt():
    return dict(identity=safety.digest(regular(HOST/"identity", private=True)),
                packages=list(CE), architecture=command("dpkg", "--print-architecture"))


def authority():
    safety.records(HOST)
    entry = regular(Path("/usr/local/bin/docker-kit"))
    require(regular(HOST/"entry.sha256", private=True) == (safety.digest(entry) + "\n").encode(),
            "Engine entry checksum differs. Check toolkit integrity and ownership.")
    grant = fs.decode(regular(HOST/"packages.json", private=True))
    require(grant == receipt(), "Package authority differs from the managed Engine. Inspect the host records.")
    require(regular(HOST/"complete", private=True) == b"" and not os.path.lexists(HOST/"block-start"),
            "Incomplete installation. Resolve recovery before package removal.")
    return grant


def packages(names):
    fmt = r"${Package} ${Version} ${Architecture} ${db:Status-Status}\n"
    records = command("dpkg-query", "-W", "-f=" + fmt, "--", *names).splitlines()
    found = {}
    for line in records:
        name, version, arch, state = line.split()
        require(name in names and name not in found and state == "installed",
                "Package ownership or configuration is incomplete.")
        found[name] = [version, arch]
    require(found.keys() == set(names) and not command("dpkg", "--audit"),
            "Resolve incomplete package transactions before Engine maintenance.")
    return found


def absent(name):
    result = subprocess.run(["dpkg-query", "-W", r"-f=${db:Status-Status}", name],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10)
    return ((result.returncode == 1 and not result.stdout) or
            (not result.returncode and result.stdout in (b"config-files", b"not-installed")))


def review(mode, names):
    if mode == "remove":
        require(len(names) == len(CE) and set(names) == set(CE),
                "Only the complete managed Engine package set can be removed.")
        owner = authority()
    else:
        require(mode == "replace" and {"docker.io", "docker-cli"} <= set(names) <= set(DEBIAN),
                "Unsupported Debian package replacement.")
        owner = None
    require(absent("docker-ce-rootless-extras"), "Docker rootless extras are outside the reviewed package set.")
    safety.runtime_users()
    targets = packages(names)
    if owner:
        require(all(pair[1] == owner["architecture"] for pair in targets.values()),
                "Package architecture differs from the managed Engine.")
    return dict(mode=mode, owner=owner, remove=targets)


def validate(raw, remove, install):
    require(len(raw) <= 4 << 20 and raw.endswith(b"\n"), "Truncated or excessive APT evidence.")
    preamble, sep, body = raw.partition(b"\n\n")
    require(sep and preamble.startswith(b"VERSION 3\n"), "Unsupported APT action protocol.")
    wanted = Counter(("remove", key, *value) for key, value in remove.items())
    for name, value in install.items():
        wanted.update([("unpack", name, *value), ("configure", name, *value)])
    actual = Counter()
    for line in body.decode("ascii").splitlines():
        name, old, before, multi, op, new, after, other, action = line.split()
        require(multi == other == "none", "Unexpected multi-architecture package action.")
        if action == "**REMOVE**":
            require((new, after, op) == ("-", "-", ">"), "Ambiguous package removal.")
            actual["remove", name, old, before] += 1
        else:
            require((old, before, op) == ("-", "-", "<"), "Unexpected replacement of an installed version.")
            require(action == "**CONFIGURE**" or (action.startswith("/") and action.endswith(".deb")),
                    "Unexpected APT action.")
            kind = "configure" if action == "**CONFIGURE**" else "unpack"
            actual[kind, name, new, after] += 1
    require(actual == wanted, "APT actions differ from the authorization. No dpkg actions approved.")


def verify(plan):
    current = review(plan["mode"], list(plan["remove"]))
    require(all(plan[k] == v for k, v in current.items()), "Package state changed after review.")
    require(safety.inspect(plan["disk"]) == plan["live"], "Running deployment changed after review.")


def hook(folder):
    plan = fs.decode(regular(folder/"plan", private=True))
    validate(sys.stdin.buffer.read((4 << 20) + 1), plan["remove"], plan["install"])
    verify(plan)
    if plan["mode"] == "replace":
        safety.place_guard(HOST)
    (folder/"checked").touch(exist_ok=False)
    print("Verified exact Engine package transaction before dpkg.", flush=True)


def apply(plan, disk, live, requests):
    require(Path(__file__).resolve().parent == INSTALL and os.geteuid() == 0,
            "Package removal requires the installed toolkit.")
    arch = command("dpkg", "--print-architecture")
    install = {}
    for request in requests:
        name, version = request.split("=")
        require(name in CE and name not in install and re.fullmatch(r"[0-9A-Za-z.+:~-]+", version),
                "Unexpected package request.")
        install[name] = [version, arch]
    plan.update(disk=disk, live=live, install=install)
    if plan["mode"] == "remove":
        require(not requests, "Unexpected install during removal.")
        args = ["remove", *plan["remove"]]
    else:
        require(install.keys() == set(CE), "Review mixed or partial Docker installations manually.")
        args = ["install", *requests, *(n+"-" for n in plan["remove"])]
    verify(plan)
    with tempfile.TemporaryDirectory(prefix=".transaction-", dir=HOST) as work:
        folder = Path(work)
        path = folder/"check"
        # Preserve the operator's package order through the hook's second review.
        (folder/"plan").write_text(json.dumps(plan))
        (folder/"plan").chmod(0o600)
        path.write_text(f"#!/bin/sh\nexec /usr/bin/python3 -IB {INSTALL}/engine_apt.py hook {folder}\n")
        path.chmod(0o700)
        print("Authorized removal:", *plan["remove"], flush=True)
        if requests:
            print("Authorized installation:", *requests, flush=True)
        result = subprocess.run(["apt-get", *OPTIONS, "-y", "-o", f"DPkg::Pre-Install-Pkgs::={path}",
                                 "-o", f"DPkg::Tools::Options::{path}::Version=3", *args],
                                env=dict(os.environ, DEBIAN_FRONTEND="noninteractive", NEEDRESTART_SUSPEND="1"),
                                stdin=subprocess.DEVNULL)
        require(result.returncode == 0 and (folder/"checked").is_file(),
                "APT did not complete the approved transaction. Check dpkg --audit and service status.")
        require(all(absent(name) for name in plan["remove"]), "Engine package removal was incomplete.")
        if install:
            require(packages(list(install)) == install, "Replacement packages differ from the approved selection.")


if __name__ == "__main__":
    try:
        op, *args = sys.argv[1:]
        if op == "receipt":
            packages(CE)
            print(json.dumps(receipt()))
        elif op == "review":
            print(json.dumps(review(args[0], args[1:])))
        elif op == "apply":
            apply(fs.decode(args[0]), args[1], args[2], args[3:])
        elif op == "hook":
            hook(Path(args[0]))
        else:
            raise Refusal("Unknown Engine package operation.")
    except (Refusal, safety.native.Failure) as error:
        sys.exit(f"docker-kit: {error} {HANDOFF}")
    except Exception:
        sys.exit(f"docker-kit: Cannot confirm the exact Engine transaction. {HANDOFF}")
