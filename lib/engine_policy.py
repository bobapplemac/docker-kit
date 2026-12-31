# File:        lib/engine_policy.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Commission, verify, service and retire Engine-associated networkless enforcement.
# SPDX-License-Identifier: 0BSD
"""Local host maintenance under the existing installer lock. No Engine ownership grant."""
import http.client
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import engine_safety as safety
import install
import native
import networkless as policy
from networkless import (NAME, PROGRAM, RECORD, SUMS, PENDING, STATE, SOCKET, HOOK, LISTENER, SERVICE,
                         INTEGRITY, VERIFY, CHECK, RELOAD, require)

UNITS = {
    LISTENER: f"""[Unit]
Description=Docker Kit networkless authorization socket

[Socket]
ListenStream={SOCKET}
SocketMode=0600
DirectoryMode=0755
RemoveOnStop=yes
""",
    SERVICE: f"""[Unit]
Description=Docker Kit networkless authorization
Requires={LISTENER.name}
After={LISTENER.name}
StartLimitIntervalSec=30
StartLimitBurst=6

[Service]
Type=exec
ExecStartPre=+{VERIFY}
ExecStart=/usr/bin/python3 -IB {PROGRAM}
Restart=on-failure
RestartSec=1
TimeoutStopSec=5
DynamicUser=yes
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
RestrictAddressFamilies=AF_UNIX
CapabilityBoundingSet=
LimitCORE=0
MemoryMax=192M
TasksMax=32
""",
    # If one drop-in disappears the other must still block launch and HUP.
    INTEGRITY: f"""[Service]
ExecStartPre={VERIFY}
ExecReload=
ExecReload={VERIFY}
""",
    # Never bind the lifetime of an active Engine to the authorization worker.
    HOOK: f"""[Unit]
Wants={LISTENER.name}
After={LISTENER.name}
RequiresMountsFor=/var/lib/docker /var/lib/containerd {STATE} {PROGRAM}

[Service]
ExecStartPre={CHECK}
ExecReload=
ExecReload={VERIFY}
ExecReload={CHECK}
ExecReload={RELOAD}
""",
}


def system(*args):
    subprocess.run(["/usr/bin/systemctl", *args], timeout=30, check=True, stdout=subprocess.DEVNULL)


def associated():
    return any(install.info(p) for p in (STATE, *policy.ASSETS))


def clean_mounts():
    # A configured but absent mount can make old state look like an empty host.
    for unit in ("var", "var-lib", "var-lib-docker", "var-lib-containerd", "etc", "etc-docker", "etc-containerd"):
        state = policy.systemd(unit+".mount", "LoadState", "ActiveState")
        require(state["LoadState"] == "not-found" or state["ActiveState"] == "active",
                f"Verify {unit}.mount before networkless provisioning.")
    try:
        listing = safety.command("findmnt", "--fstab", "--json", "--list", "--output", "TARGET,SOURCE")
    except subprocess.CalledProcessError as error:
        # An OS with no fstab entries (for example, ZFS root) yields no rows.
        if error.returncode == 1 and not any(line.split(b"#", 1)[0].strip()
                                             for line in safety.regular(Path("/etc/fstab")).splitlines()):
            return
        raise policy.Review("Cannot inspect configured mounts. Check /etc/fstab.") from None
    for entry in json.loads(listing)["filesystems"]:
        path = Path(entry["target"])
        if path in (Path("/var"), Path("/var/lib"), Path("/etc"), policy.DAEMON.parent, Path("/etc/containerd")):
            source = safety.command("findmnt", "--mountpoint", str(path), "-nro", "SOURCE")
            expected = entry["source"]
            if expected.startswith(("UUID=", "LABEL=", "PARTUUID=", "PARTLABEL=")):
                expected = safety.command("findfs", expected)
            require(expected and "[" not in source and os.path.samefile(source, expected),
                    f"Verify the configured filesystem at {path}.")
        require(not any(path.is_relative_to(root) for root in policy.ROOTS),
                f"Review historical storage mounts at {str(path)!a}.")


def check_launcher(path):
    # Review direct local launches, including linked units and quoted paths.
    # Do not evaluate scripts or interpret arbitrary command lines.
    target = path.resolve() if path.is_symlink() else path
    if target == Path("/dev/null"):
        return
    command = rb"""(?m)^\s*ExecStart(?:Pre|Post)?\s*=\s*[-+!:@]*["']?(?:\S*/)?(?:dockerd|containerd)["']?(?:\s|$)"""
    if re.search(command, safety.regular(target)):
        raise policy.Review(f"Review an alternate runtime service at {str(path)!a}.")


def clean():
    require(not associated(), "Existing networkless files. Review the installation or use --repair-networkless.")
    policy.reserved()
    for path in (*policy.ROOTS, policy.DAEMON, Path("/etc/containerd/config.toml"), Path("/run/docker.sock"),
                 Path("/run/docker"), Path("/run/containerd"), Path("/run/docker.pid"), Path("/sys/class/net/docker0")):
        install.directory(path.parent)
        require(not install.info(path), f"Review existing {path}. Networkless requires a clean Engine.")
    for folder in ("/usr/local/bin", "/usr/local/sbin", "/usr/bin", "/usr/sbin"):
        for name in ("dockerd", "containerd"):
            require(not install.info(Path(folder)/name), f"Review the existing {folder}/{name}.")
    for comm in Path("/proc").glob("[0-9]*/comm"):
        try:
            require(comm.read_bytes().strip() not in (b"dockerd", b"containerd"), "A container runtime is active.")
        except (ProcessLookupError, FileNotFoundError):
            continue
    clean_mounts()
    for path in policy.ASSETS:
        install.directory(path.parent)
    local = (policy.SYSTEM, Path("/run/systemd/system"), Path("/usr/local/lib/systemd/system"))
    # A local launcher may become usable only after apt supplies its binary.
    for base in local:
        for pattern in ("*.service", "*.service.d/*.conf"):
            for path in base.glob(pattern):
                check_launcher(path)
    for name in ("docker.service", "docker.socket", "containerd.service", SERVICE.name, LISTENER.name):
        require(policy.systemd(name, "LoadState")["LoadState"] == "not-found",
                f"Review existing {name} and service masks before networkless setup.")
        for base in (*local, Path("/usr/lib/systemd/system")):
            folder = base/(name+".d")
            if install.info(folder):
                install.directory(folder)
                require(not any(p.name != "50-docker-kit-first-start.conf" for p in folder.glob("*.conf")),
                        f"Review existing unit overrides at {folder}.")


def files():
    return {PROGRAM: Path(policy.__file__).read_bytes(), **{p: body.encode() for p, body in UNITS.items()}}


def matches():
    record = policy.installed()
    return record["files"] == {str(p):policy.checksum(v) for p,v in files().items()}


def encode(assets, revision):
    data = dict(revision=revision, roots=policy.roots(), files={str(p):policy.checksum(v) for p,v in assets.items()})
    return (json.dumps(data, indent=2, sort_keys=True)+"\n").encode()


def publish(revision, *, first=False, replace=False, preview=False):
    """Stage the recovery record first. A mixed file set cannot pass preflight."""
    if first:
        clean()
        STATE.mkdir(mode=0o700)
        for root in policy.ROOTS:
            root.mkdir(mode=0o700)
    install.directory(STATE)
    for path in policy.ASSETS:
        install.directory(path.parent)
    assets = files()
    raw = encode(assets, revision)
    sums = policy.sums(raw)
    old = install.read(RECORD)
    pending = install.read(PENDING)
    known = [r for r in (old, pending) if r is not None]
    require(first or known, "Missing clean installation record. Review networkless recovery manually.")
    expected = [policy.sums(r) for r in known]
    for record in known:
        require(int(json.loads(record)["revision"][1:]) <= int(revision[1:]),
                "A newer enforcement component is installed. Use the current bootstrap for maintenance.")
    changes = []
    for path, content in {**assets, SUMS:sums}.items():
        before = install.read(path)
        if before == content and stat.S_IMODE(path.stat().st_mode) == 0o644:
            continue
        accepted = expected if path == SUMS else [json.loads(r)["files"][str(path)] for r in known]
        if before is not None and before != content and (before if path == SUMS else policy.checksum(before)) not in accepted:
            print("  Local modification at", path, flush=True)
            require((replace or preview) and not first, "Review local changes before using --replace-modified.")
        changes.append((path, before, content))
    update_record = pending is not None or old != raw or stat.S_IMODE(RECORD.stat().st_mode) != 0o644
    if preview:
        print(f"Networkless authorization · {revision} file review")
        for path, _, _ in changes:
            print("  Restore", path)
        if update_record:
            print("  Refresh", RECORD)
        print("Apply to verify or restart the authorization units. Docker stays in its current state.")
        return
    if changes or update_record:
        install.atomic(PENDING, raw, 0o644)
        for path, before, content in changes:
            if not path.parent.exists():
                path.parent.mkdir(mode=0o755)
                path.parent.chmod(0o755)
            require(install.read(path) == before, f"Concurrent change at {path}. Retry.")
            install.atomic(path, content, 0o644)
        install.atomic(RECORD, raw, 0o644)
        require(all(install.read(p, 0o644) == b for p,b in assets.items())
                and install.read(SUMS, 0o644) == policy.sums(install.read(RECORD, 0o644)),
                "Networkless publication incomplete. Use --repair-networkless.")
        system("daemon-reload")
    policy.installed(publishing=True)
    if first:
        policy.supervision(first=True)
    else:
        policy.startup()
    # Refresh only these units. Never stop, restart or socket-activate Docker here.
    units = LISTENER.name, SERVICE.name
    refresh = bool(changes or pending)
    for unit in units:
        state = policy.systemd(unit, "ActiveState")["ActiveState"]
        if state == "failed" or (refresh and state == "active"):
            # Clear spent attempts on deliberate repair, never on automatic retry.
            system("reset-failed", unit)
    # One transaction. A separate socket restart can already restart its worker.
    system("restart" if refresh else "start", *units)
    try:
        policy.responsive()
    except policy.ERRORS:
        # A missing pathname can leave systemd holding an unreachable socket.
        if refresh:
            raise
        system("restart", *units)
        policy.responsive()
    PENDING.unlink(missing_ok=True)
    policy.installed()
    print("Networkless authorization component verified.")


def active():
    """Only GET against a verified live Engine. An ordinary /version must work first."""
    pid = None
    for headers, expected in (({}, 200), ({"X-Networkless-Probe":"1"}, 403)):
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(4)
            current = native.require_runtime()
            require(pid in (None, current), "Engine changed during authorization verification.")
            pid = current
            sock.connect("/run/docker.sock")
            conn = http.client.HTTPConnection("localhost", timeout=4)
            conn.sock = sock
            conn.request("GET", "/version", headers=headers)
            response = conn.getresponse()
            body = response.read(8192)
            require(response.status == expected and (expected == 200 or
                    (NAME.encode() in body and policy.PROBE.encode() in body)),
                    "Live authorization unconfirmed. Check the loaded networkless policy before using Docker.")


def verified():
    require(all(policy.systemd(name, "ActiveState")["ActiveState"] == "active"
                for name in (SERVICE.name, LISTENER.name)), "Check the networkless worker and socket.")
    policy.preflight()
    if native.listener():
        active()


def diagnosis(disk, details, issues):
    """Keep independent disk, supervision and live evidence even during an API outage."""
    def review(check, success, failure):
        try:
            check()
            details.append(success)
            return True
        except (*policy.ERRORS, native.Failure):
            issues.append(failure)
            return False

    if not associated():
        issues.append("Historical restrictive settings or missing enforcement. Review a clean transition "
                      "or recover the original installation. Do not add a plugin to daemon.json by hand.")
        return False
    review(lambda: policy.daemon_settings(disk), "Networkless defaults · configured",
           "Check daemon.json against the commissioned settings. Verify enforcement before activation.")
    if review(policy.installed, "Authorization files and storage identities · verified",
              "Review enforcement integrity and storage. Preview ./install.sh --repair-networkless --dry-run."):
        if not matches():
            issues.append("Installed enforcement differs from this toolkit. Review --repair-networkless with the current bootstrap.")
    review(policy.startup, "Startup and reload · guarded",
           "Review Docker and containerd settings, unit overrides, plugin registrations and docker0.")
    try:
        running = all(policy.systemd(unit, "ActiveState")["ActiveState"] == "active"
                      for unit in (LISTENER.name, SERVICE.name))
    except policy.ERRORS:
        running = False
    if not running:
        issues.append("Networkless authorization unavailable. Check docker-kit-networkless.socket and .service.")
        return False
    if not review(policy.responsive, "Authorization worker · responding",
                  "Cannot confirm the networkless worker. Check systemd and repair with --repair-networkless."):
        return False
    return review(active, "Engine authorization · denial verified",
                  "Cannot confirm authorization on a running Docker Engine. Verify mounts and service state.")


def removal():
    config = safety.disk()[1]
    if not associated() and NAME not in config.get("authorization-plugins", []):
        return False  # historical restrictive profile
    policy.installed()
    policy.daemon_settings(config)
    safety.editable(policy.DAEMON)
    require(set(STATE.iterdir()) == {RECORD, SUMS}, "Review unexpected networkless records before removal.")
    return True


def retire():
    """Only after a completed package removal. Keep unrelated daemon settings."""
    require(not native.listener() and not install.info(Path("/usr/bin/dockerd"))
            and safety.unit("docker", "ActiveState") == "inactive",
            "Cannot retire enforcement until Docker has been removed.")
    require(removal(), "Authorization ownership changed. Review native removal.")
    before = safety.regular(policy.DAEMON)
    config = policy.decode(before)
    policy.daemon_settings(config)
    del config["authorization-plugins"]
    system("stop", SERVICE.name, LISTENER.name)
    safety.replace(policy.DAEMON, before, (json.dumps(config, indent=2)+"\n").encode())
    for path in (*policy.ASSETS, SUMS, RECORD):
        path.unlink()
    STATE.rmdir()
    system("daemon-reload")
    print("Removed networkless authorization. Review storage and policy before any native reinstall.")


def main(op, *args):
    if op == "clean":
        clean()
    elif op == "prepare":
        publish(args[0], first=True)
    elif op == "repair":
        publish(args[0], replace="replace" in args, preview="preview" in args)
    elif op == "empty":
        policy.installed()
        require(not any(policy.ROOTS[0].iterdir()), "Unexpected Docker data before first start.")
    elif op == "regular":
        require(not associated() and NAME not in safety.disk()[1].get("authorization-plugins", []),
                "Networkless policy present. Review the existing Engine before enabling regular networking.")
    elif op == "matches":
        require(matches(), "Networkless component differs from the installed revision.")
    elif op == "removal":
        if removal():
            verified()
            print("retire")
    elif op == "guard":
        policy.preflight()
    elif op == "verify":
        verified()
    elif op == "active":
        active()
    elif op == "retire":
        retire()
    else:
        raise policy.Review("Unknown enforcement operation.")


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except (*policy.ERRORS, native.Failure, IndexError) as error:
        sys.exit("docker-kit: " + (str(error) if isinstance(error, (policy.Review, safety.Refusal)) else
                 "Cannot verify networkless enforcement. Review storage, daemon settings, units and the journal."))
