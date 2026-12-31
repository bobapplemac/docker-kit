# File:        lib/engine_safety.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Check the local Engine, live storage and pending activation before interruption.
# SPDX-License-Identifier: 0BSD
"""Direct host evidence only. No project discovery, application commands or policy overrides."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tomllib
from types import SimpleNamespace

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import native
import receiver as fs
from receiver import Refusal, require

DAEMON = Path("/etc/docker/daemon.json")
MAX_BYTES = 1 << 20
HOST = Path("/var/lib/docker-kit/host")
CE = ("docker-ce", "docker-ce-cli", "containerd.io", "docker-compose-plugin", "docker-buildx-plugin")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def regular(path, *, optional=False, private=False):
    try:
        info = path.lstat()
    except FileNotFoundError:
        if optional:
            return None
        raise Refusal(f"Missing {path}. Review installation and recovery state.") from None
    require(stat.S_ISREG(info.st_mode) and not info.st_uid and info.st_nlink == 1
            and not info.st_mode & 0o022 and (not private or stat.S_IMODE(info.st_mode) == 0o600)
            and info.st_size <= MAX_BYTES, f"Review ownership, mode, links and size of {path}.")
    return path.read_bytes()


def disk():
    parent = DAEMON.parent
    if os.path.lexists(parent):
        info = parent.lstat()
        require(stat.S_ISDIR(info.st_mode) and not info.st_uid and not info.st_mode & 0o022,
                f"Review the configuration directory {parent}.")
    raw = regular(DAEMON, optional=True)
    if raw is None:
        return "absent", {}
    obj = fs.decode(raw)
    require(isinstance(obj, dict), f"Expected one JSON object in {DAEMON}.")
    return digest(raw), obj


def editable(path):
    """An atomic replacement must retain the existing group and ordinary mode."""
    if os.path.lexists(path):
        regular(path)
        require(not os.listxattr(path) and not path.stat().st_mode & 0o7000,
                f"Special metadata on {path}. Preserve it by editing this file manually.")
    if path.parent.exists():
        require("system.posix_acl_default" not in os.listxattr(path.parent),
                f"Review the default ACL on {path.parent} before automatic publication.")


def replace(path, before, content):
    import install
    install.directory(path.parent)
    path.parent.mkdir(mode=0o755, exist_ok=True)
    editable(path)
    require(regular(path, optional=True) == before, f"{path} changed during review. Retry.")
    info = path.stat() if before is not None else None
    install.atomic(path, content, stat.S_IMODE(info.st_mode) if info else 0o600,
                   group=info.st_gid if info else 0)
    require(regular(path) == content, f"Verify publication at {path} before continuing.")


def records(state):
    """Check the related records together. Never adopt leftover authority by accident."""
    keys = ("identity", "complete", "daemon-was-absent", "daemon.json.original", "daemon-keys.json",
            "daemon-target", "restart-from", "replacement.json", "packages.json", "entry.sha256",
            "block-start", "settings", "docker.list.original", "daemon.json.previous")
    present = {key for key in keys if os.path.lexists(state/key)}
    require(not present or "identity" in present, "Orphaned Engine records. Verify ownership and recover them first.")
    if not present:
        return
    data = {key: regular(state/key, private=True) for key in present}
    require(state != HOST or "settings" not in data, "Unexpected standalone settings in managed Engine records.")
    require(("daemon-target" in data) == ("restart-from" in data) and
            ("restart-from" not in data or (re.fullmatch(rb"[0-9a-f]{32}\n", data["restart-from"])
                                            and re.fullmatch(rb"[0-9a-f]{64}\n", data["daemon-target"]))),
            "Incomplete activation record. Check daemon configuration and recovery files.")
    if "daemon-keys.json" in data:
        owned = fs.decode(data["daemon-keys.json"])
        require(isinstance(owned, dict) and owned.keys() <= {
            "bridge", "ip-forward", "iptables", "ip6tables", "ip-masq", "userland-proxy",
            "log-driver", "log-opts", "features"}, "Review the recorded daemon settings.")
    if "complete" in data:
        require(data["complete"] == b"" and "block-start" not in data and
                "entry.sha256" in present and ("packages.json" in present or "daemon-keys.json" in present) and
                ("replacement.json" in data) == data["identity"].startswith(b"replaced\n"),
                "Contradictory Engine records. Recover the original installation evidence.")
    if "packages.json" in data:
        import engine_apt
        require("complete" in data and fs.decode(data["packages.json"]) == engine_apt.receipt(),
                "Package grant and Engine identity disagree. Reconcile host ownership manually.")


def check_disk(expected):
    actual, config = disk()
    require(actual == expected, "Daemon configuration changed during review. Inspect it and retry.")
    return config


def place_guard(state):
    """Keep package scripts from starting either unit until configuration is verified."""
    import install
    require(state in (HOST, Path("/var/lib/docker-kit-engine-setup")), "Unexpected guard location.")
    block = state/"block-start"
    body = f"[Unit]\nConditionPathExists=!{block}\n".encode()
    for unit_name in ("docker.service", "docker.socket"):
        directory = Path("/etc/systemd/system")/(unit_name+".d")
        install.directory(directory)
        directory.mkdir(mode=0o755, exist_ok=True)
        path = directory/"50-docker-kit-first-start.conf"
        require(regular(path, optional=True) in (None, body), f"Unexpected startup guard {path}.")
        install.atomic(path, body, 0o644)
    install.atomic(block, b"", 0o600)
    command("systemctl", "daemon-reload")
    check_guard(state, installing=True)


def check_guard(state, installing=False):
    """Missing vendor units do not load drop-ins. Recheck both after package installation."""
    block = state/"block-start"
    require(regular(block, private=True) == b"", "Review the Engine first-start marker.")
    for unit_name in ("docker.service", "docker.socket"):
        path = Path("/etc/systemd/system")/(unit_name+".d")/"50-docker-kit-first-start.conf"
        require(regular(path) == f"[Unit]\nConditionPathExists=!{block}\n".encode(),
                f"Review first-start protection in {path}.")
        if installing and command("systemctl", "show", unit_name, "-p", "LoadState", "--value") == "not-found":
            continue
        bus = "/org/freedesktop/systemd1/unit/" + unit_name.replace(".", "_2e")
        conditions = json.loads(command("busctl", "--json=short", "get-property", "org.freedesktop.systemd1",
                                        bus, "org.freedesktop.systemd1.Unit", "Conditions"))["data"]
        require(any(c[:4] == ["ConditionPathExists", False, True, str(block)] for c in conditions),
                f"First-start protection missing on {unit_name}. Inspect the loaded unit.")


def command(*args):
    return subprocess.check_output(args, timeout=12, stderr=subprocess.DEVNULL).decode().strip()


def unit(name, key):
    return command("systemctl", "show", name + ".service", "-p", key, "--value")


STORAGE_ENV = ("DOCKER_DRIVER", "TEST_INTEGRATION_USE_GRAPHDRIVER", "DOCKER_MIGRATE_SNAPSHOTTER_THRESHOLD")


def startup(name):
    keys = ("Environment", "EnvironmentFiles", "PassEnvironment", "BindPaths", "BindReadOnlyPaths",
            "TemporaryFileSystem", "RootDirectory", "RootImage", "NeedDaemonReload", "ExecStart")
    # Do not log arbitrary systemd environment or command lines.
    output = command("systemctl", "show", name+".service", "-p", ",".join(keys))
    values = dict(row.split("=", 1) for row in output.splitlines())
    require(values.get("NeedDaemonReload") == "no" and
            not any(values.get(k) for k in keys[3:-2]) and
            not any(key in values.get(k, "") for k in ("Environment", "PassEnvironment") for key in STORAGE_ENV),
            f"Review pending service changes, mount and storage overrides for {name}.service.")
    files = values.get("EnvironmentFiles")
    if files:
        require(name == "docker" and files == "/etc/default/docker (ignore_errors=yes)"
                and "/usr/sbin/dockerd " in values["ExecStart"] and
                not any(line.strip() and not line.lstrip().startswith(b"#") for line in
                        (regular(Path("/etc/default/docker"), optional=True) or b"").splitlines()),
                f"Review custom {name} service environment files before maintenance.")
    return values["ExecStart"]


def active_file(pid, path):
    """An open metadata file ties each daemon to its visible host store, even across an overmount."""
    for handle in (Path("/proc")/str(pid)/"fd").iterdir():
        try:
            if os.readlink(handle) == str(path) and handle.samefile(path):
                return
        except FileNotFoundError:
            continue  # unrelated short-lived descriptor
    raise Refusal(f"Cannot match live metadata at {str(path)!a}. Check for replaced or hidden storage.")


def daemon_process():
    pid = native.require_runtime()
    proc = Path("/proc") / str(pid)
    argv = (proc / "cmdline").read_bytes().rstrip(b"\0").split(b"\0")
    expected = b" ".join(argv).decode()
    if argv[0] == b"/usr/sbin/dockerd":
        expected += " $DOCKER_OPTS"
    require(unit("docker", "ActiveState") == "active" and unit("docker", "MainPID") == str(pid)
            and f"argv[]={expected} ;" in startup("docker") and len(argv) == 4
            and argv[0] in (b"/usr/bin/dockerd", b"/usr/sbin/dockerd")
            and argv[1:3] == [b"-H", b"fd://"]
            and argv[3] in (b"--containerd=/run/containerd/containerd.sock",
                            b"--containerd=/var/run/containerd/containerd.sock"),
            "Review docker.service, its running arguments and pending unit changes.")
    variables = (proc / "environ").read_bytes().split(b"\0")
    require(not any(v.startswith((k+"=").encode()) for v in variables for k in STORAGE_ENV),
            "Review storage overrides in docker.service.")
    return pid


def check_store(info, candidate):
    root, driver = info["DockerRootDir"], info["Driver"]
    features = candidate.get("features", {})
    require(isinstance(features, dict) and not features.get("containerd-migration")
            and not features.get("embedded-containerd") and
            not {"userns-remap", "containerd-namespace", "containerd-plugins-namespace",
                 "storage-opts", "exec-root"}.intersection(candidate),
            "Custom Engine storage or migration options require native maintenance.")
    requested = candidate.get("data-root", "/var/lib/docker")
    require(isinstance(requested, str) and requested == root and Path(root).anchor == "/",
            f"Docker data root differs. Running {root!a}, configured {requested!a}. "
            "Reconcile the original storage before restarting Docker.")
    snap = any(r[1] == "io.containerd.snapshotter.v1" for r in info["DriverStatus"])
    require((driver, snap) in (("overlayfs", True), ("overlay2", False))
            and features.get("containerd-snapshotter", snap) is snap
            and candidate.get("storage-driver", driver) == driver,
            f"Cannot preserve the active {driver!a} image store. Review storage-driver and containerd-snapshotter.")
    # An old graph store can win at startup even when the active snapshotter
    # was explicitly enabled. Removing that switch needs a deliberate review.
    if "containerd-snapshotter" not in features:
        prior = {d for d in ("overlay2", "btrfs", "zfs", "fuse-overlayfs", "aufs", "devicemapper")
                 if os.path.lexists(Path(root)/d) and any((Path(root)/d).iterdir())}
        require(prior == (set() if snap else {"overlay2"}) and
                not (snap and int(info["ServerVersion"].split(".")[0]) < 29),
                "Ambiguous default image store. Reconcile prior storage and the active snapshotter.")
    return dict(root=root, driver=driver, snapshotter=snap)


def containerd():
    raw = regular(Path("/etc/containerd/config.toml"), optional=True) or b""
    try:
        config = tomllib.loads(raw.decode())
    except ValueError:
        raise Refusal("Review /etc/containerd/config.toml before Engine maintenance.") from None
    require(config.get("root", "/var/lib/containerd") == "/var/lib/containerd"
            and not config.get("imports") and config.get("state", "/run/containerd") == "/run/containerd"
            and not config.get("proxy_plugins")
            and not any(p.get("root_path") for p in config.get("plugins", {}).values())
            and "argv[]=/usr/bin/containerd ;" in startup("containerd"),
            "Custom or pending containerd storage or unit changes require administrator review.")
    pid = int(unit("containerd", "MainPID"))
    require(pid > 1 and Path(f"/proc/{pid}/cmdline").read_bytes().rstrip(b"\0") == b"/usr/bin/containerd",
            "Cannot verify the active containerd service and arguments.")
    active_file(pid, Path("/var/lib/containerd/io.containerd.metadata.v1.bolt/meta.db"))
    return digest(raw), pid


def workloads(rows, root, changing=False):
    """Check live mounts for the whole daemon, independent of stack locations and archive eligibility."""
    import live_storage
    import storage
    table = fs.mounts()
    facts = []
    volumes = set()
    for row in sorted(rows, key=lambda r: r["Id"]):
        ident, state = row["Id"], row["State"]
        name = f"{row['Name'].lstrip('/')!a} ({ident[:12]})"
        running = state["Status"] == "running"
        require(state["Status"] in ("running", "created", "exited") and state["Running"] is running
                and isinstance(row["Mounts"], list) and (root/"containers"/ident/"config.v2.json").is_file(),
                f"{name} · Cannot establish stable workload and storage evidence.")
        mounts, sources = [], {}
        for mount in sorted(row["Mounts"], key=lambda m: m["Destination"]):
            if mount["Type"] == "tmpfs":
                mounts.append(mount)
                continue
            source, target = Path(mount["Source"]), Path(mount["Destination"])
            ref = f"{name} · {str(source)!a} → {str(target)!a}"
            require(mount["Type"] in ("bind", "volume") and source.anchor == "/" and ".." not in source.parts,
                    f"{ref} · Unsupported or ambiguous storage. Review it manually.")
            if mount["Type"] == "volume":
                require(mount.get("Driver") == "local", f"{ref} · Review the external volume driver.")
                volumes.add(mount["Name"])
            try:
                sources[source] = storage.snapshot(source, table)
            except (OSError, ValueError, KeyError):
                raise Refusal(f"{ref} · Required host object missing or unverified. Check mounts and links.") from None
            if running and changing and DAEMON.exists():
                require(not source.samefile(DAEMON),
                        f"{ref} · Live bind of daemon settings. Stop this consumer before replacing the file.")
            mounts.append(dict(mount, Type="bind"))
        if running and sources:
            try:
                nested = storage.boundaries(table, {r[0] for r in sources.values()})
                layout = SimpleNamespace(table=table, proof=(sources, nested), live={}, canaries=set())
                live_storage.verify(dict(row, Mounts=mounts), layout)
            except live_storage.Mismatch as exc:
                raise Refusal(f"{row['Name'].lstrip('/')!a} · {exc.bind['host']} → {exc.bind['target']} · {exc}") from None
            except (KeyError, IndexError, OSError, ValueError) as exc:
                why = str(exc) if isinstance(exc, Refusal) else "Unavailable live namespace or mount evidence."
                paths = ", ".join(f"{m['Source']!a} → {m['Destination']!a}" for m in mounts if m["Type"] == "bind")
                raise Refusal(f"{name} · {paths} · {why}") from None
        facts.append((ident, member(row), sources))
    if volumes:
        details = fs.decode(native.run(["volume", "inspect", "--", *sorted(volumes)], network=True)[0])
        require({v["Name"] for v in details} == volumes and
                all(v["Driver"] == "local" and not v.get("Options") for v in details),
                "Custom volume mounts may rebind on restart. Review the backing storage manually.")
    require(table == fs.mounts(), "Host mounts changed during inspection. Retry during a quiet window.")
    return facts


def member(row):
    state = row["State"]
    mounts = sorted((m["Destination"], m["Type"], m.get("Source"), m.get("RW")) for m in row["Mounts"])
    return state["Status"], state["StartedAt"], state["Pid"], mounts


def retained(roots, sources):
    """Host evidence that can still be compared after the old Engine exits."""
    import storage
    table = fs.mounts()
    proof = [storage.snapshot(Path(p), table) for p in (*roots, *sources)]
    nested = storage.boundaries(table, {p[0] for p in proof[len(roots):]})
    return digest(repr((proof, sorted(nested.items()))).encode())


def inspect(expected, candidate=None, *, freeze=False):
    import storage
    config = check_disk(expected)
    pid = daemon_process()
    runtime = containerd()
    info = fs.decode(native.run(["info", "--format", "{{json .}}"], network=True)[0])
    if candidate is not None:
        require(info.get("LoggingDriver") == candidate.get("log-driver", "json-file"),
                "Active logging driver differs from the reviewed settings. Reconcile the driver manually "
                "after checking storage and service configuration.")
    store = check_store(info, config if candidate is None else candidate)
    root = Path(store["root"])
    with storage.deadline(60):
        ctr = Path("/var/lib/containerd")
        roots = [root, ctr, root/"volumes", root/"containers", root/"image"]
        if store["snapshotter"]:
            roots.extend((ctr/"io.containerd.snapshotter.v1.overlayfs", ctr/"io.containerd.content.v1.content"))
        else:
            roots.append(root/"overlay2")
        require(all(p.resolve(strict=True) == p and p.is_dir() for p in roots),
                "Check the active Docker and containerd data directories.")
        active_file(pid, root/"volumes/metadata.db")
        roots.extend((root/"volumes/metadata.db", ctr/"io.containerd.metadata.v1.bolt/meta.db"))
        rows = native.inventory(defaults=False)
        facts = workloads(rows, root, candidate is not None and candidate != config)
        current = native.inventory(defaults=False)
        members = {r["Id"]:member(r) for r in current}
        require(len(rows) == len(members) and all(members.get(r["Id"]) == member(r) for r in rows)
                and pid == native.require_runtime(),
            "The Docker inventory changed during inspection. Review the host and retry.")
        sources = sorted({str(p) for row in facts for p in row[-1]})
        proof = retained(roots, sources)
    check_disk(expected)
    stamp = digest(repr((pid, runtime, store, facts, proof)).encode())
    if freeze:
        return dict(roots=list(map(str, roots)), sources=sources, proof=proof, stamp=stamp)
    return stamp


def runtime_users():
    spaces = command("ctr", "--address", "/run/containerd/containerd.sock", "namespaces", "list", "-q")
    require(set(spaces.splitlines()) <= {"moby", "plugins.moby"},
            "Containerd has namespaces outside Docker. Review shared runtime users manually.")
    # A namespace check alone does not establish exclusive use.
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            name = (proc/"comm").read_bytes().strip()
        except (FileNotFoundError, ProcessLookupError):
            continue
        if name in (b"dockerd", b"containerd"):
            unit_name = "docker" if name == b"dockerd" else "containerd"
            require(proc.name == unit(unit_name, "MainPID"), "Additional Docker or containerd processes need review.")
        require(name not in (b"kubelet", b"k3s", b"buildkitd", b"nerdctl"),
                "A possible shared runtime consumer is active. Review native package removal manually.")


def main(command, *args):
    if command == "disk":
        print(disk()[0])
    elif command == "records":
        records(Path(args[0]))
    elif command == "guard":
        place_guard(Path(args[0]))
    elif command == "guarded":
        check_guard(Path(args[0]))
    elif command == "live":
        raw = sys.stdin.buffer.read()
        print(inspect(args[0], fs.decode(raw) if raw else None))
    elif command == "freeze":
        evidence = inspect(args[0], freeze=True)
        require(evidence["stamp"] == args[1], "Docker or storage changed after review.")
        print(json.dumps(evidence))
    elif command == "recheck":
        data = fs.decode(regular(Path(args[0]), private=True))
        require(retained(data["roots"], data["sources"]) == data["proof"],
                "Storage changed during package replacement. Reconcile it before starting Docker.")
    elif command == "users":
        runtime_users()
    else:
        raise Refusal("Unknown host safety operation.")


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except (Refusal, native.Failure) as exc:
        sys.exit(f"docker-kit: {exc}\nPreserve live data. Reconcile storage and service state before interruption.")
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, ImportError, subprocess.SubprocessError):
        sys.exit("docker-kit: Incomplete Engine evidence. Review local units, prerequisites and storage before interruption.")
