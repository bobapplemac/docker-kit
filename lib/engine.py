# File:        lib/engine.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Inspect host policy, review daemon configuration and retire explicit management grants.
# SPDX-License-Identifier: 0BSD
"""Called under the dispatcher's local maintenance lock. Keep daemon JSON off argv and reports."""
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

import engine_network as bridge
import engine_policy as enforcement
import engine_safety as safety
import install
import native
import networkless
from engine_safety import HOST, DAEMON, command, digest, regular
from receiver import Refusal, require


def desired(standalone=False):
    profile = {}
    if not standalone:
        import config
        profile = config.host_data()[0].get("engine", {})
    require(isinstance(profile, dict) and profile.keys() <= {"logging"},
            "Expected engine.logging in /etc/docker-kit.yaml.")
    opts = profile.get("logging", {})
    require(isinstance(opts, dict) and opts.keys() <= {"max_size", "max_file"},
            "Only engine.logging.max_size and max_file are supported.")
    size, files = opts.get("max_size", "20m"), opts.get("max_file", 5)
    require(isinstance(size, str) and re.fullmatch(r"[1-9][0-9]{0,8}[kmg]", size) and
            type(files) is int and 1 <= files <= 999999,
            "Use a positive size such as 20m and a positive integer file count in engine.logging.")
    return {"max-size":size, "max-file":str(files)}


def logging_text(driver, opts):
    """Describe only the whitelist. Never report arbitrary driver options or URLs."""
    if not isinstance(driver, str) or not re.fullmatch("[a-zA-Z0-9_.-]{1,48}", driver):
        return "unknown logging driver"
    if driver != "json-file":
        return f"{driver} · review the driver's retention policy"
    if not isinstance(opts, dict):
        return "unverified json-file options"
    size, files = opts.get("max-size"), opts.get("max-file", "1")
    if not (isinstance(files, str) and re.fullmatch("[1-9][0-9]{0,17}", files)):
        return "invalid json-file rotation count"
    if "max-size" not in opts:
        return "json-file · no size limit"
    if not (isinstance(size, str) and re.fullmatch("[1-9][0-9]{0,17}([kKmMgG][bB]?)?", size)):
        return "invalid or unsupported json-file size"
    return f"json-file {size} × {files}"


def check_logger(opts):
    # dockerd --validate doesn't construct a logger. Even a successful daemon
    # restart can leave every NEW container unable to start.
    require(opts.keys() <= {"max-size", "max-file", "compress", "labels", "env", "mode", "max-buffer-size"},
            "Review additional json-file options manually before adoption or repair.")
    require(opts.get("compress", "false") in ("true", "false") and
            (opts.get("compress") != "true" or int(opts["max-file"]) >= 2),
            "Use string true or false for compress. Compression requires at least two log files.")
    mode = opts.get("mode", "blocking")
    require(mode in ("blocking", "non-blocking") and ("max-buffer-size" not in opts or
            (mode == "non-blocking" and re.fullmatch("[1-9][0-9]{0,8}[kmg]", opts["max-buffer-size"]))),
            "Review the logging mode and buffer size manually.")


def propose(current, profile, recommended, snapshotter, standalone):
    # Only supported keys can change. Old daemon-keys.json files are historical
    # installation evidence and cannot override the administrator's current policy.
    candidate = current.copy()
    if profile == "regular":
        require(current.get("bridge") != "none" and current.get("iptables") is not False and
                current.get("ip6tables") is not False,
                "Regular management conflicts with the restricted daemon. Review host networking manually.")
    else:
        require(current.get("firewall-backend", "iptables") == "iptables",
                "Networkless requires the default Docker firewall backend.")
        candidate.update(networkless.POLICY)
    if snapshotter:
        features = current.get("features", {})
        require(isinstance(features, dict) and snapshotter in ("true", "false") and
                features.get("containerd-snapshotter", snapshotter == "true") is (snapshotter == "true"),
                "Review the original Docker image store before changing this setting.")
        candidate["features"] = dict(features, **{"containerd-snapshotter":snapshotter == "true"})
    if recommended:
        require(current.get("log-driver", "json-file") == "json-file",
                "Another logging driver is configured. Reconcile its driver and options manually or use tools only.")
        opts = current.get("log-opts", {})
        require(isinstance(opts, dict) and all(isinstance(v, str) for v in opts.values()),
                "Review log-opts. Docker expects a mapping of string values.")
        effective = dict(opts, **desired(standalone))
        check_logger(effective)
        if opts != effective:
            candidate["log-driver"] = "json-file"
            candidate["log-opts"] = effective
    return candidate


def plan(mark, profile, settings, snapshotter, state):
    current = safety.check_disk(mark)
    require(mark != "absent" or not (state/"complete").exists() or (state/"daemon-was-absent").exists(),
            "Restore the original daemon file before continuing. It may contain administrator settings.")
    candidate = propose(current, profile, settings == "recommended", snapshotter, state != HOST)
    changed = json.dumps(candidate, sort_keys=True) != json.dumps(current, sort_keys=True)
    if changed:
        safety.editable(DAEMON)
    text = json.dumps(candidate, indent=2, allow_nan=False)
    require(len(text.encode()) + 1 <= safety.MAX_BYTES, "Expanded daemon settings exceed 1 MiB. Review manually.")
    print(int(changed))
    print(text)


def publish(mark, state, invocation, raw):
    data = regular(DAEMON, optional=True)
    require(("absent" if data is None else digest(data)) == mark,
            "Daemon configuration changed. Review again before activation.")
    if data is not None:
        # Save both the first administrator file and the immediate rollback input.
        if not (state/"daemon.json.original").exists() and not (state/"daemon-was-absent").exists():
            install.atomic(state/"daemon.json.original", data, 0o600)
        install.atomic(state/"daemon.json.previous", data, 0o600)
    if invocation:
        require(re.fullmatch("[a-f0-9]{32}", invocation) and invocation == safety.unit("docker", "InvocationID"),
                "Daemon changed during review.")
        install.atomic(state/"daemon-target", (digest(raw)+"\n").encode(), 0o600)
        install.atomic(state/"restart-from", (invocation+"\n").encode(), 0o600)
    safety.replace(DAEMON, data, raw)


def pending():
    if not (HOST/"restart-from").exists():
        return False
    require(regular(HOST/"daemon-target", private=True) == (safety.disk()[0]+"\n").encode(),
            "Staged daemon file changed. Reconcile the target and saved inputs before activation or release.")
    current = safety.unit("docker", "InvocationID")
    return (not re.fullmatch("[0-9a-f]{32}", current) or safety.unit("docker", "ActiveState") != "active"
            or regular(HOST/"restart-from", private=True) == (current+"\n").encode())


def identity():
    install.directory(HOST)
    safety.records(HOST)
    data = regular(HOST/"identity", private=True, optional=True)
    if data is None:
        return None
    fields = data.decode().splitlines()
    require(len(fields) == 3 and fields[0] in ("adopted", "fresh", "replaced") and
            fields[1] in ("regular", "networkless"), "Review the saved Engine identity.")
    require((HOST/"complete").exists(), "Incomplete Engine transaction. Review recovery before maintenance.")
    return fields[1]


def retire(scope, preview):
    """Release only the requested authority, leaving all live infrastructure alone."""
    purge = scope == "purge"
    engine = scope != "network" and identity()
    network = scope != "engine" and bridge.ownership()
    if engine:
        require(not pending(), "Activation is pending. Verify the daemon and finish activation before release.")
        if preview and scope == "removed":
            print(f"Retire {engine} Engine management on package removal. Keep daemon settings and workload data.")
        elif preview:
            print(f"Release {engine} Engine management. Keep packages, configuration, service and data.")
            if enforcement.associated() and not purge:
                print("Keep networkless enforcement and independent recovery files with the Engine.")
    if network and preview:
        print(f"Release bridge management. Keep {bridge.NAME} {network['id']} and all consumers.")
    require(engine or network or purge or scope == "removed", "No corresponding management authority.")
    if preview:
        return
    if network:
        bridge.RECORD.unlink()
        print("Shared network management released.")
    if engine:
        saved = [HOST/name for name in ("daemon.json.original", "daemon.json.previous", "docker.list.original")
                 if (HOST/name).exists()]
        if saved:
            directory = Path(tempfile.mkdtemp(prefix="saved-", dir=HOST))
            for file in saved:
                file.rename(directory/file.name)
            print(f"Preserved configuration backups under {directory}.")
        for name in ("packages.json", "complete", "restart-from", "daemon-target", "entry.sha256",
                     "daemon-was-absent", "daemon-keys.json", "replacement.json", "identity"):
            (HOST/name).unlink(missing_ok=True)
        try:
            HOST.rmdir()
        except OSError:
            pass
        print("Engine management released.")


def log_summary(rows, target):
    counts = Counter()
    for row in rows:
        policy = row["HostConfig"].get("LogConfig") or {}
        label = logging_text(policy.get("Type"), policy.get("Config"))
        counts[label] += 1
    if not counts:
        return []
    result = [f"Existing containers · {n} × {label}" for label, n in sorted(counts.items())]
    if set(counts) != {target}:
        result.append("Existing containers retain their settings. Review explicit overrides before deliberate recreation.")
    return result


def daemon_review(issues, limits):
    if subprocess.run(["/usr/bin/dockerd", "--validate", "--config-file="+str(DAEMON),
                       "-H", "fd://", "--containerd=/run/containerd/containerd.sock"],
                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20).returncode:
        issues.append("dockerd rejected daemon.json with the supported systemd unit arguments.")
    if not (HOST/"restart-from").exists():
        try:
            start = json.loads(command("busctl", "--json=short", "get-property", "org.freedesktop.systemd1",
                                       "/org/freedesktop/systemd1/unit/docker_2eservice",
                                       "org.freedesktop.systemd1.Service", "ExecMainStartTimestamp"))["data"]
            if DAEMON.stat().st_mtime_ns > start * 1000:
                limits.append("daemon.json postdates the current service. Confirm active options before native activation.")
        except (OSError, KeyError, ValueError, TypeError, subprocess.SubprocessError):
            limits.append("Could not compare daemon.json with the current service start time.")


def diagnosis(repo_ok):
    details, limits, issues = [], [], []
    profile = identity()
    managed = bool(profile)
    saved = bridge.ownership()
    require(not (saved and profile == "networkless"), "Networkless Engine has a conflicting bridge grant.")
    details.append("Engine management · " + (profile if profile else "independent"))
    if managed:
        import engine_apt
        if not repo_ok:
            issues.append("Review Docker's stable APT source and signing key.")
        try:
            engine_apt.packages(safety.CE)
        except (Refusal, OSError, subprocess.SubprocessError):
            issues.append("Check the five managed Docker packages, including Compose and Buildx, and dpkg --audit.")
        if regular(HOST/"entry.sha256", private=True) != (digest(regular(install.FIXED["bin/docker-kit"]))+"\n").encode():
            issues.append("Review the installed command checksum. Run docker-kit doctor --check.")
        if pending():
            issues.append("Daemon settings staged. Review activation with docker-kit engine repair --dry-run.")
    check = issues if managed else limits
    disk = safety.disk()[1]
    restricted = (profile == "networkless" or enforcement.associated() or
                  networkless.NAME in disk.get("authorization-plugins", []) or
                  all(disk.get(k) == v for k,v in networkless.RESTRICTED.items()))
    available = True
    if restricted:
        if profile == "regular" or saved:
            issues.append("Networkless enforcement conflicts with existing regular or bridge management.")
        available = enforcement.diagnosis(disk, details, issues)
        if os.path.lexists("/sys/class/net/docker0"):
            issues.append("Unexpected docker0 interface. Review host networking before activation.")
    want = desired()
    target = logging_text("json-file", want)
    actual = logging_text(disk.get("log-driver","json-file"), disk.get("log-opts", {}))
    details.append(f"Logging on disk · {actual}")
    if actual != target:
        if managed:
            hint = "" if restricted and issues else " Preview docker-kit engine repair --dry-run."
            issues.append(f"Expected {target}.{hint}")
        else:
            profile_option = " --profile networkless" if restricted else ""
            hint = "" if issues else f" Review docker-kit engine install{profile_option} --dry-run if adopting."
            details.append(f"Recommendation · {target}.{hint}")
    try:
        version = native.run(["compose","version"], timeout=8)[0].decode().strip()
        require(version and version.isprintable(), "Compose version unavailable.")
    except (OSError, ValueError, native.Failure):
        check.append("Compose unavailable. Install the Compose plugin for resolved inspection.")
    if not available and enforcement.associated():
        limits.append("Live Docker network and workload inventory unavailable for safe inspection.")
        return profile, saved, details, limits, issues
    try:
        info = safety.fs.decode(native.run(["info", "--format", "{{json .}}"], network=True)[0])
    except (OSError, ValueError, native.Failure):
        check.append("Cannot confirm a running Docker Engine. Check service state and socket access.")
        if saved:
            issues.append("Managed bridge unavailable for inspection.")
    else:
        driver = info.get("LoggingDriver")
        details.append(f"Active driver · {driver!a}. Docker info does not expose the active rotation limits.")
        if driver != disk.get("log-driver", "json-file"):
            check.append("The active driver differs from disk. Review the unit, configuration and restart history.")
        if managed:
            try:
                safety.daemon_process()
                safety.check_store(info, disk)
                daemon_review(issues, limits)
                propose(disk, profile, True, "", False)
            except (Refusal, OSError, subprocess.SubprocessError) as error:
                issues.append(str(error) if isinstance(error, Refusal) else "Cannot validate the Docker unit and daemon settings.")
        if restricted:
            try:
                networks = sorted((r["Name"], r["Driver"]) for r in bridge.inventory())
                if networks != [("host", "host"), ("none", "null")] or info["Swarm"]["LocalNodeState"] != "inactive":
                    issues.append("Unexpected Docker networks or Swarm state. Inspect before activation.")
                else:
                    details.append("Docker networks · host and none")
            except (ValueError, TypeError, KeyError, OSError, native.Failure, subprocess.SubprocessError):
                issues.append("Cannot verify networkless Engine inventory.")
        try:
            details.extend(log_summary(native.inventory(defaults=False), target))
        except (OSError, ValueError, native.Failure):
            limits.append("Container logging inventory unavailable.")
        if not restricted:
            try:
                network = bridge.review()
                if saved and network["action"] != "keep":
                    issues.append("Managed bridge missing or changed. Review docker-kit engine network --dry-run.")
                elif not saved and network["action"] == "adopt":
                    details.append("Shared bridge · independent. Review its ID with docker-kit engine network --dry-run.")
                elif not saved:
                    details.append("No shared bridge. For stacks requiring it, review docker-kit engine network --dry-run.")
                else:
                    details.append(f"Managed bridge · {network['subnet']} · {saved['id'][:12]}")
            except (ValueError, native.Failure, OSError, subprocess.SubprocessError) as error:
                text = str(error) if isinstance(error, Refusal) else "Cannot verify shared networking."
                (issues if saved else limits).append(text)
    return profile, saved, details, limits, issues


def report(repo_ok, machine):
    try:
        _, network, details, limits, issues = diagnosis(repo_ok)
        ownership = "managed" if network else "independent"
    except (OSError, ValueError, KeyError, TypeError, ImportError, native.Failure, subprocess.SubprocessError) as error:
        ownership = "unverified"
        details, limits = [], []
        issues = [str(error) if isinstance(error, Refusal) else "Review host records, Engine settings and service evidence."]
    assessment = "attention" if issues else "limited" if limits else "healthy"
    out = dict(schema="docker-kit.engine/1", assessment=assessment, network=ownership,
               details=details, limitations=limits, issues=issues)
    if machine:
        print(json.dumps(out, sort_keys=True))
    else:
        print("Docker Kit · Engine inspection\n")
        for prefix, messages in ((" ", details), ("!", limits), ("✗", issues)):
            for message in messages:
                print(f"  {prefix} {message}")
        print("\n  "+install.SUMMARY[assessment])
    return int(bool(issues))


def main(op, *args):
    if op == "plan":
        plan(*args[:4], Path(args[4]))
    elif op == "write":
        publish(args[0], Path(args[1]), args[2], sys.stdin.buffer.read())
    elif op == "retire":
        retire(args[0], args[1] == "preview")
    elif op == "doctor":
        return report(args[0] == "ok", args[1] == "1")
    elif op == "network":
        print(json.dumps(bridge.review(args[0], fresh=args[1]=="1", standalone=args[2]=="1")))
    elif op == "apply":
        bridge.apply(json.load(sys.stdin))
    else:
        raise Refusal("Unknown host inspection.")


if __name__ == "__main__":
    try:
        sys.exit(main(*sys.argv[1:]))
    except (Refusal, native.Failure) as error:
        sys.exit(f"docker-kit: {error}")
    except (OSError, ValueError, TypeError, AttributeError, KeyError, IndexError, ImportError, subprocess.SubprocessError):
        sys.exit("docker-kit: Cannot verify host configuration, ownership or network evidence. Review local settings and retry.")
