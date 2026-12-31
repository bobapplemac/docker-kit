# File:        lib/checks.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Raw Compose checks, shared by lint and the transaction owners.
# SPDX-License-Identifier: 0BSD
"""Raw Compose checks, shared by lint and the transaction owners."""
from collections import deque
from functools import cache
import hashlib
import json
import os
from pathlib import Path
import re
import sys

# Pair the evaluator with exactly the reviewed requirements. Unrelated catalog
# changes need no update. This detects mismatches, it does not authenticate code.
REQUIREMENTS = "e4e8b1bf4b6ab641a4d8534b6246853881ecd6d0e90f39a1b1d8dcddc82b7d52"
PREFIX = "com.docker.compose."
OPERATIONS = ("backup", "restore", "monitor")


@cache
def bundled_requirements():
    directory = Path(__file__).resolve().parent
    data = (Path("/usr/local/share/docker-kit") if directory == Path("/usr/local/lib/docker-kit")
            else directory.parent / "standards")
    return requirements(json.loads((data / "rules.json").read_bytes()))


def requirements(catalog):
    if catalog is None:
        return bundled_requirements()
    rules = catalog["inspection"]
    if hashlib.sha256(json.dumps(rules, sort_keys=True).encode()).hexdigest() != REQUIREMENTS:
        raise ValueError("Check the installation of checks.py and rules.json.")
    return rules


def outcome(rows, phases):
    expected = {key for key, rule in requirements(None).items() if phases.intersection(rule["required_by"])}
    states = {r["status"] for r in rows if r["check"] in expected}
    if "fail" in states:
        return "blocked"
    if states != {"pass"} or expected.difference(r["check"] for r in rows):
        return "unknown"
    return "ready"


def readiness(rows):
    return {op: outcome(rows, {"restore-start", "restore-stage"} if op == "restore" else {op})
            for op in OPERATIONS}


def qualified(project, service):
    if service == project or service.startswith(project + "-"):
        return service
    return f"{project}-{service}"


def deployment_paths(root, files=None):
    return str(root), ",".join(map(str, files or [root / "compose.yaml"]))


def canonical(labels, root, files=None):
    observed = labels.get(PREFIX + "project.working_dir"), labels.get(PREFIX + "project.config_files")
    return observed == deployment_paths(root, files)


def projected(path, root, destination):
    """Follow staged symlinks where they will live after publication."""
    todo = deque(path.parts)
    resolved = Path("/")
    links = 0
    while todo:
        part = todo.popleft()
        if part == "..":
            resolved = resolved.parent
            continue
        virtual = resolved / part
        actual = root / virtual.relative_to(destination) if virtual.is_relative_to(destination) else virtual
        if actual.is_symlink():
            links += 1
            if links > 40:
                raise OSError("symlink cycle")
            todo.extendleft(reversed(actual.readlink().parts))
        else:
            if not actual.exists() or (todo and not actual.is_dir()):
                raise FileNotFoundError
            resolved = virtual
    return resolved


def host_profile():
    path = Path("/var/lib/docker-kit/host/identity")
    try:
        import stat
        # This identifies the intended profile only. Engine-only provisioning
        # and released hosts retain it independently of management ownership.
        from networkless import STATE, HOOK
        if os.path.lexists(STATE):
            info = STATE.lstat()
            if stat.S_ISDIR(info.st_mode) and not info.st_uid and not info.st_mode & 0o022:
                return "networkless"
            raise ValueError("Review networkless state ownership.")
        if os.path.lexists(HOOK):
            raise ValueError("Incomplete networkless installation.")
        info = path.lstat()
        if stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_size <= 4096:
            choice = path.read_text().splitlines()[1]
            if choice in ("regular", "networkless"):
                return choice
    except FileNotFoundError:
        return "regular"
    except (OSError, UnicodeError, IndexError):
        pass
    raise ValueError("Cannot verify the Docker Kit network profile.")


def needs_bridge(spec):
    return (spec.get("network_mode") not in ("host", "none") or
            any(spec.get(key) for key in ("networks", "ports", "links", "external_links")))


def replicas(spec):
    return spec.get("scale", spec.get("deploy", {}).get("replicas", 1))


def backup_identifiers(preferences):
    if {"*", "volumes", "configs", "secrets", "image", "name"} & preferences.private_fields:
        return "Do not use secret variables as project, image or storage identifiers."
    return ""


def consistent_state(state):
    pid = state.get("Pid")
    if type(pid) is not int or any(state.get(k) for k in ("Paused", "Restarting", "Dead")):
        return False
    if state["Status"] == "running":
        return state.get("Running") is True and pid > 1 and bool(state.get("StartedAt"))
    return state["Status"] in ("created", "exited") and state.get("Running") is False and pid == 0


def restart_order(members):
    """Only existing running container IDs can supply a namespace during recovery."""
    from graphlib import CycleError, TopologicalSorter
    from receiver import Refusal, require
    dependencies = {}
    for row in members:
        state = row["State"]
        if state["Status"] != "running":
            continue
        ident, host = row["Id"], row["HostConfig"]
        if not (re.fullmatch("[0-9a-f]{64}", ident) and host["AutoRemove"] is False and row["Platform"] == "linux"):
            raise ValueError
        timeout = row["Config"].get("StopTimeout")
        require(timeout is None or type(timeout) is int and 0 <= timeout <= 240,
                "Cold backup requires a bounded stop grace period within the lifecycle timeout (0–240s).")
        dependencies[ident] = {mode[10:] for mode in (host["NetworkMode"], host["PidMode"], host["IpcMode"])
                               if mode.startswith("container:")}
    require(all(owners <= dependencies.keys() for owners in dependencies.values()),
            "Cold recovery needs every shared namespace owner running in this stack by full ID.")
    order = TopologicalSorter(dependencies)
    try:
        order.prepare()
    except CycleError:
        raise Refusal("Resolve circular namespace ownership before cold backup.") from None
    layers = []
    while order.is_active():
        layer = sorted(order.get_ready())
        layers.append(layer)
        order.done(*layer)
    return dependencies, layers


LIVE_GUIDANCE = "Reconcile live data first. A restart may switch storage."


def inspect(model, project, root, inventory=None, *, catalog=None, networkless=False,
            active_model=None, destination=None, phase=None, files=None, storage=None, preferences=None, layouts=None,
            cold=None):
    """Use all-profile definitions and raw inspect records. Never run Docker here."""
    rules = requirements(catalog)
    root = Path(root)
    final = Path(destination) if destination else root
    rows = []
    completed = set()
    layout = None
    if cold is None:
        cold = preferences is None or preferences.values.get("backup", {}).get("mode") != "hot"

    def record(key, status, message="", service=None, bind=None):
        rule = rules[key]
        if phase and phase not in rule["required_by"] and not (
                (phase == "backup" and key in ("external-bind", "external-link")) or
                (phase == "restore-start" and key == "shared-alias")):
            return
        if service and not re.fullmatch(r"[A-Za-z0-9_.-]+", service):
            service = None
        rows.append(dict(rule=rule["rule"], check=key, stage=rule["stage"],
                         severity=rule["severity"], status=status, message=message, service=service,
                         required_by=sorted({p.split("-")[0] for p in rule["required_by"]})))
        if bind:
            rows[-1]["bind"] = bind

    def path_check(raw, kind, service):
        if not isinstance(raw, str) or not raw or "\0" in raw:
            raise ValueError
        path = Path(raw)
        if not path.is_absolute():
            if kind != "input":
                raise ValueError
            path = root / path
        if ".." in path.parts or path.anchor != "/":
            record(kind + "-location", "fail", "Use an unambiguous normalized path.", service)
            return
        if path.is_relative_to(root):
            path = final / path.relative_to(root)
        if not path.is_relative_to(final):
            if kind == "input" or not (
                str(path) in ("/etc/localtime", "/run/docker.sock", "/var/run/docker.sock") or
                any(path.is_relative_to(p) for p in ("/dev", "/proc", "/sys"))
            ):
                if kind == "input":
                    record("input-location", "fail", "Keep Compose inputs under the stack directory.", service)
                    return
                if kind == "bind":
                    label = ("<redacted>" if preferences and {"*", "volumes"} & preferences.private_fields
                             else ascii(str(path)))
                    record("external-bind", "fail", f"External bind {label} excluded from backup. "
                           "Verify its mount and protect it separately.", service)
            else:
                record("host-resource", "fail", "Verify this direct host resource on the restore host.", service)
        if phase == "restore-stage":
            return
        try:
            resolved = projected(path, root, final) if destination else path.resolve(strict=True)
        except OSError as error:
            state = "fail" if isinstance(error, (FileNotFoundError, NotADirectoryError)) else "unknown"
            record(kind + "-available", state, "Check required path availability and permissions.", service)
            return
        if path.is_relative_to(final) and not resolved.is_relative_to(final):
            record("external-link", "fail", "Verify external storage and review its archive policy.", service)

    def definitions():
        nonlocal layout
        if model.get("name") != project or not project:
            record("project", "fail", "Match the resolved project name to the installed stack.")
        services = model["services"]
        if not isinstance(services, dict) or not services:
            record("services", "fail", "Define at least one Compose service.")
            return
        completed.update(("project", "services"))
        if active_model is None:
            record("active-services", "unknown", "Active profile evidence is unavailable.")
        elif active_model.get("name") != project or not active_model["services"]:
            record("active-services", "fail", "Check the project and enable services to monitor.")
        else:
            for service, spec in active_model["services"].items():
                count = replicas(spec)
                if service not in services or type(count) != int or count < 0:
                    record("active-services", "fail", "Declare a nonnegative replica count.", service)
        completed.add("active-services")
        if networkless is None:
            record("networkless", "unknown", "Cannot determine the host networking profile.")
        if phase != "restore-stage":
            import filesystem
            try:
                if preferences is None:
                    raise filesystem.Incomplete("Missing evidence for declared storage.")
                facts = filesystem.declared_storage(root, model, preferences, final)
                if storage is not None:
                    storage.extend(facts)
                completed.add("declared-storage")
            except filesystem.Incomplete as error:
                record("declared-storage", "unknown", str(error))
            except ValueError:
                record("declared-storage", "fail", "Verify declared links, required mounts and canaries before proceeding.")
        for service, spec in services.items():
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", service) or not isinstance(spec, dict):
                raise ValueError
            if phase == "monitor":
                continue
            for section in ("volumes", "env_file", "configs", "secrets", "volumes_from"):
                if not isinstance(spec.get(section, []), list):
                    raise ValueError
            for section in ("configs", "secrets"):
                if any(not isinstance(entry.get("source"), str) or not entry["source"]
                       for entry in spec.get(section, [])):
                    raise ValueError
            if spec.get("volumes_from"):
                record("volumes-from", "fail", "Declare mounts directly instead of volumes_from.", service)
            for mount in spec.get("volumes", []):
                if mount["type"] == "bind":
                    if not isinstance(mount.get("target"), str) or not mount["target"]:
                        raise ValueError
                    path_check(mount["source"], "bind", service)
                elif mount["type"] != "tmpfs":
                    record("mount-type", "fail", "Use a bind or tmpfs in place of Docker volume storage.", service)
            for entry in spec.get("env_file", []):
                if isinstance(entry, str):
                    path_check(entry, "input", service)
                elif entry.get("required") is not False:
                    path_check(entry["path"], "input", service)
            if networkless:
                if needs_bridge(spec):
                    record("networkless", "fail", "Use network_mode host or none. Omit networks, links and ports.", service)
                build = spec.get("build")
                if build is not None and (not isinstance(build, dict) or build.get("network") not in ("host", "none")):
                    record("networkless-build", "fail",
                           "Set build.network to host or none on this networkless host.", service)
            elif networkless is False:
                for key, link in spec.get("networks", {}).items():
                    network = model.get("networks", {}).get(key) or {}
                    if network.get("external") and network.get("name", key) == "docker-internal":
                        aliases = (link or {}).get("aliases", [])
                        if not any(f"{name}.docker.internal" in aliases
                                   for name in (project, qualified(project, service))):
                            record("shared-alias", "fail", "Set a stack or stack-service .docker.internal alias without repeating the project prefix.", service)
        if phase != "monitor":
            for section in ("configs", "secrets"):
                for entry in model.get(section, {}).values():
                    if "file" in entry:
                        path_check(entry["file"], "input", None)

        if phase in (None, "backup"):
            import storage as archive_storage
            if preferences is not None:
                if reason := backup_identifiers(preferences):
                    record("backup-identifiers", "fail", reason)
                completed.add("backup-identifiers")
            try:
                if preferences is None:
                    raise filesystem.Incomplete("Missing storage policy.")
                layout = archive_storage.Layout(root, model, preferences)
                if layouts is not None:
                    layouts.append(layout)
                for path in sorted(layout.review):
                    record("storage-policy", "fail", "Review default backup policy for "
                           + ascii(archive_storage.relative(path, root)) + " with docker-backup setup.")
                completed.update(("nested-mount", "storage-policy"))
            except (FileNotFoundError, NotADirectoryError):
                # A known missing bind already fails its own mandatory check.
                missing = any(r["check"] == "bind-available" and r["status"] == "fail" for r in rows)
                record("nested-mount", "unknown" if missing else "fail",
                       "Required storage is missing. Review binds, links and mount points.")
            except (filesystem.Incomplete, OSError):
                record("nested-mount", "unknown", "Cannot confirm archive boundaries. Verify storage access.")
            except ValueError:
                record("nested-mount", "fail", "Check required resource types, mount identities and backup policy.")
        completed.update(("external-bind", "volumes-from", "mount-type", "input-location",
                          "input-available", "bind-location", "bind-available", "host-resource",
                          "external-link", "shared-alias", "networkless", "networkless-build"))

    def runtime():
        import live_storage
        from receiver import Refusal
        if not isinstance(inventory, list):
            raise ValueError
        members = []
        for container in inventory:
            labels = container["Config"]["Labels"] or {}
            if labels.get(PREFIX + "project") != project:
                if phase == "backup":
                    raise ValueError
                continue
            members.append(container)
            service = labels.get(PREFIX + "service")
            if container["State"]["Status"] not in ("running", "exited", "created"):
                record("runtime-state", "fail", "Resolve the unsupported container state before backup.", service)
            elif not consistent_state(container["State"]):
                record("runtime-state", "unknown", "Verify the original process and container state.", service)
            if (container["State"]["Status"] == "running"
                    and (labels.get(PREFIX+"oneoff", "").lower() == "true" or container.get("HostConfig", {}).get("AutoRemove"))
                    and cold):
                record("runtime-state", "fail", "Wait for transient or auto-remove containers before cold backup.", service)
            if not canonical(labels, final, files):
                record("runtime-path", "fail", "Container deployment path differs from the canonical compose.yaml.", service)
            declared = model["services"].get(service)
            if declared is None:
                record("runtime-service", "fail", "A project container has no matching Compose service.", service)
            mounts = container["Mounts"]
            if not isinstance(mounts, list):
                raise ValueError
            targets = set()
            if declared is not None:
                for section, prefix in (("configs", "/"), ("secrets", "/run/secrets/")):
                    for entry in declared.get(section, []):
                        target = entry.get("target") or entry["source"]
                        target = target if target.startswith("/") else prefix + target
                        source = model[section][entry["source"]].get("file")
                        if source:
                            targets.add(target)
                            if not any(m["Type"] == "bind" and m["Source"] == source
                                       and m["Destination"] == target and m["RW"] is False for m in mounts):
                                record("runtime-bind", "fail", "Verify the deployed read-only config or secret mount.", service)
                for bind in declared.get("volumes", []):
                    if bind["type"] == "bind":
                        targets.add(bind["target"])
                        if not any(m["Type"] == "bind" and m["Destination"] == bind["target"]
                                   and m["Source"] == bind["source"]
                                   and m["RW"] is (not bind.get("read_only", False)) for m in mounts):
                            record("runtime-bind", "fail", "A deployed bind differs in source, target or access mode.", service)
            for mount in mounts:
                if mount["Type"] == "bind":
                    path_check(mount["Source"], "runtime", service)
                    if declared is not None and mount["Destination"] not in targets:
                        record("runtime-extra", "fail", "A deployed bind has no matching declaration.", service)
                elif mount["Type"] != "tmpfs":
                    record("runtime-type", "fail", "Container uses unsupported volume storage.", service)
            try:
                private = preferences is None or bool({"*", "volumes", "configs", "secrets"} & preferences.private_fields)
                live_storage.verify(container, layout, private=private)
            except live_storage.Mismatch as exc:
                record("live-storage", "fail", str(exc), service, exc.bind)
            except (OSError, ValueError, KeyError, IndexError, TypeError, OverflowError):
                record("live-storage", "unknown",
                       "Cannot verify live bind identity. Check host process access, mount targets and storage.", service)
        if layout is not None and layout.live:
            try:
                layout.check()
            except (OSError, ValueError):
                record("live-storage", "unknown", "Host storage changed or became inaccessible during inspection.")
        if cold:
            try:
                restart_order(members)
            except Refusal as exc:
                record("cold-restart", "fail", str(exc))
            except (KeyError, TypeError, ValueError, AttributeError):
                record("cold-restart", "unknown", "Cannot establish original running state for cold recovery.")
        completed.update(("live-storage", "cold-restart"))
        completed.update(("runtime-state", "runtime-service", "runtime-path", "runtime-type", "runtime-bind",
                          "runtime-extra", "runtime-location", "runtime-available"))

    for stage, evidence, evaluate in (("resolved", model, definitions), ("runtime", inventory, runtime)):
        if phase and not any(r["stage"] == stage and phase in r["required_by"] for r in rules.values()):
            continue
        if evidence is not None and model is not None:
            try:
                if stage == "runtime" or phase in (None, "backup"):
                    from storage import deadline
                    with deadline(30):
                        evaluate()
                else:
                    evaluate()
            except (ValueError, TypeError, KeyError, AttributeError, RuntimeError, OSError):
                # Incomplete observations can never produce a passing check.
                pass
        seen = {r["check"] for r in rows}
        for key, rule in rules.items():
            if rule["stage"] == stage and key not in seen:
                state = "pass" if key in completed else "unknown"
                record(key, state, "" if state == "pass" else f"Missing or incomplete {stage} evidence.")
    return rows


def main():
    if sys.argv[1] == "profile":
        print(host_profile())
        return 0
    if sys.argv[1] == "links":
        _, _, links, source, destination = sys.argv
        for item in Path(links).read_bytes().split(b"\0")[:-1]:
            path = Path(destination) / Path(os.fsdecode(item)).relative_to(source)
            projected(path, Path(source), Path(destination))
        return 0
    phase, project, directory, model_path, *args = sys.argv[1:]
    root = Path(directory)
    model = json.loads(Path(model_path).read_bytes())
    options = {}
    import native
    import filesystem
    options["files"] = native.operational_files(root)
    if phase != "restore-stage":
        options["preferences"] = filesystem.operational_state(root)
    if phase == "backup":
        options["inventory"] = json.loads(Path(args[0]).read_bytes())
    elif phase == "monitor":
        options["active_model"] = model
        definitions = Path(model_path).with_name("definitions.json")
        if definitions.exists():
            model = json.loads(definitions.read_bytes())
    elif phase in ("restore-stage", "restore-start"):
        if Path(args[0]) != root:
            options["destination"] = Path(args[0])
        if phase == "restore-start":
            options["networkless"] = args[1] == "networkless"
    else:
        raise ValueError
    storage = []
    rows = inspect(model, project, root, phase=phase, storage=storage, **options)
    for row in rows:
        if row["status"] == "pass":
            continue
        detail = f'{row["rule"]} {project}/{row["service"] or "-"} | {row["message"]}'
        if row["required_by"]:
            print(detail, file=sys.stderr)
        elif row["status"] == "fail":
            print("WARN", detail)
    if outcome(rows, {phase}) != "ready":
        return 1
    if phase in ("backup", "restore-start"):
        path = Path(model_path).with_name("storage.json")
        current = json.dumps(storage)
        if path.exists() and path.read_text() != current:
            sys.exit("Declared storage identity changed. Review mounts, links and canaries.")
        path.write_text(current)
    if phase == "monitor":
        counts = {name: replicas(spec) for name, spec in options["active_model"]["services"].items()}
        optional = {name: replicas(spec) for name, spec in model["services"].items() if name not in counts}
        directory, files = deployment_paths(root, options.get("files"))
        jobs = sorted({name for spec in model["services"].values()
                       for name, dependency in spec.get("depends_on", {}).items()
                       if dependency.get("condition") == "service_completed_successfully"})
        sources = {key: {field:(value if field == "image" else {}) for field,value in spec.items()
                         if field in ("image","build")} for key,spec in model["services"].items()}
        data = dict(stack=project, services=counts, optional=optional, dir=directory, files=files, jobs=jobs,
                    definitions=sources)
        Path(args[0]).write_text(json.dumps(data) + "\n")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import native
    try:
        sys.exit(main())
    except (native.Failure, OSError, ValueError, KeyError, IndexError, TypeError, RecursionError):
        sys.exit("Cannot inspect Compose evidence. Verify the toolkit installation and inputs.")
