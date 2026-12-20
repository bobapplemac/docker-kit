# File:        lib/runtime.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Compare a native Compose model with one project inventory, without exposing raw settings.
# SPDX-License-Identifier: 0BSD
"""Compare a native Compose model with one project inventory, without exposing raw settings."""
from collections import Counter, defaultdict
from decimal import Decimal
import re
import socket

PREFIX = "com.docker.compose."


def identifier(value):
    return value if value and re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", value) else "<withheld>"


def lifecycle(state, task):
    status = state.get("Status")
    if status == "running":
        signal = (state.get("Health") or {}).get("Status")
        return signal if signal in ("healthy", "unhealthy", "starting") else "running"
    if status == "restarting":
        return "starting"
    if status == "paused":
        return "degraded"
    if status == "exited":
        if task:
            return "completed" if state.get("ExitCode") == 0 else "failed"
        if state.get("OOMKilled") or state.get("ExitCode") not in (0, 137, 143):
            return "failed"
        return "stopped"
    return {"created": "stopped", "dead": "failed"}.get(status, "unknown")


def aggregate(states):
    states = set(states)
    if len(states) > 1:
        states.discard("completed")
    if not states:
        return "undeployed"
    if len(states) == 1:
        return next(iter(states))
    if states <= {"healthy", "running", "starting"}:
        return "starting" if "starting" in states else "running"
    return "degraded"


def healthcheck(spec, members, required, task, report):
    config = spec.get("healthcheck") or {}
    disabled = config.get("disable") or config.get("test") == ["NONE"]
    if task and not required:
        return
    if disabled:
        reason = "Health check explicitly disabled."
    elif members:
        if all((c["Config"].get("Healthcheck") or {}).get("Test") not in (None, [], ["NONE"])
               or (c["State"].get("Health") or {}).get("Status") for c in members):
            return
        reason = "No effective health check on a deployed container."
    elif config.get("test"):
        return
    else:
        report("healthcheck", "Image health check unknown. Verify after deployment.", severity="info")
        return
    if required:
        report("dependency-health", reason + " A dependency requires service_healthy.", severity="error")
    else:
        report("healthcheck", reason, severity="warning")


def environment(spec, container, image, report):
    def parse(values):
        return dict(v.split("=", 1) for v in values or [] if "=" in v)

    declared = spec.get("environment") or {}
    actual = parse(container["Config"].get("Env"))
    for key, value in declared.items():
        if value is None:
            continue
        if key not in actual:
            report("environment", f"Missing variable {identifier(key)}.", "present", "absent")
        elif actual[key] != str(value).replace("$$", "$"):
            report("environment", f"Changed variable {identifier(key)}.", "configured value", "different value")
    if spec.get("env_file") and not spec.get("_resolved_env"):
        report("coverage", "Inactive service environment file unresolved.", severity="info", comparison="environment")
        return
    if image is None:
        report("coverage", "Image defaults unavailable for additional variables.", severity="info", comparison="environment")
        return
    defaults = parse(image.get("Env"))
    # A null pass-through without a resolved value may still inherit an image default.
    configured = {key for key, value in declared.items() if value is not None}
    for key in sorted(actual.keys() - configured):
        if key == "TERM" and container["Config"].get("Tty") and actual[key] == "xterm":
            continue
        if (key == "PATH" and key not in defaults and
                actual[key] == "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"):
            continue
        if actual[key] != defaults.get(key):
            report("environment", f"Additional variable {identifier(key)}.", "absent or image default", "set")


def networking(model, spec, container, report):
    host = container["HostConfig"]
    mode = spec.get("network_mode")
    if mode in ("host", "none", "bridge"):
        if mode != host.get("NetworkMode"):
            report("network", "Network mode differs.", mode, identifier(host.get("NetworkMode")))
    elif mode:
        report("coverage", "Shared network namespace comparison unavailable.", severity="info", comparison="network-namespace")
    else:
        actual = (container.get("NetworkSettings") or {}).get("Networks")
        networks = {model["networks"][key].get("name", key): link or {}
                    for key, link in spec.get("networks", {}).items()}
        if actual is None or not networks:
            report("coverage", "Network attachments unavailable.", severity="info", comparison="network")
        else:
            if actual.keys() != networks.keys():
                report("network", "Network attachments differ.",
                       ", ".join(sorted(map(identifier, networks))) or "none",
                       ", ".join(sorted(map(identifier, actual))) or "none")
            for key in sorted(networks.keys() & actual.keys()):
                link = actual[key] or {}
                aliases = set(networks[key].get("aliases") or [])
                deployed = set(link.get("Aliases") or [])
                for alias in sorted(aliases - deployed):
                    report("network", f"Missing alias on {identifier(key)}.", identifier(alias), "absent")
                implicit = {container["Name"].lstrip("/"), container["Config"]["Labels"].get(PREFIX + "service"),
                            container.get("Id", "")[:12]}
                for alias in sorted(deployed - aliases - implicit):
                    report("network", f"Additional alias on {identifier(key)}.", "absent", identifier(alias))
    expected = []
    for port in spec.get("ports", []):
        published = str(port.get("published") or "")
        if "-" in published:
            report("coverage", "Dynamic port range comparison unavailable.", severity="info", comparison="ports")
            return
        expected.append((str(port["target"]) + "/" + port.get("protocol", "tcp"),
                         port.get("host_ip") or "", published))
    observed = [(target, binding["HostIp"], binding["HostPort"])
                for target, bindings in (host.get("PortBindings") or {}).items() for binding in bindings or []]
    if Counter(expected) != Counter(observed):
        def display(ports):
            return ", ".join(f"{ip or '*'}:{number or 'auto'} → {target}"
                             for target, ip, number in sorted(ports)) or "none"
        report("ports", "Published ports differ.", display(expected), display(observed))


def identity(spec, container, project, service, report):
    config = container["Config"]
    hostname = spec.get("hostname")
    mode = spec.get("network_mode") or ""
    # A shared namespace inherits its owner's hostname. Networking already
    # records the corresponding limitation. Host mode uses the local Engine.
    if hostname or not mode.startswith(("service:", "container:")):
        if not hostname:
            hostname = socket.gethostname() if mode == "host" else container.get("Id", "")[:12]
        if not hostname or not config.get("Hostname"):
            report("coverage", "Generated or deployed hostname unavailable.", severity="info", comparison="hostname")
        elif hostname != config["Hostname"]:
            report("hostname", "Deployed hostname differs.", identifier(hostname), identifier(config["Hostname"]))

    name = container["Name"].lstrip("/")
    expected = spec.get("container_name")
    if not expected:
        labels = config.get("Labels") or {}
        number = labels.get(PREFIX + "container-number")
        if not project or not re.fullmatch(r"[1-9][0-9]*", number or ""):
            report("coverage", "Compose project or replica number unavailable.", severity="info",
                   comparison="container_name")
            return
        parts = (project, service, number)
        if name == "_".join(parts):  # Compose compatibility naming
            return
        expected = "-".join(parts)
    if name != expected:
        report("container_name", "Deployed container name differs.", identifier(expected), identifier(name))


def execution(spec, container, image, report):
    config = container["Config"]
    for field, key in (("command", "Cmd"), ("entrypoint", "Entrypoint")):
        value = spec.get(field)
        if key not in config:
            report("coverage", f"Deployed {field} unavailable.", severity="info", comparison=field)
            continue
        # Engine merges image Cmd when both argument vectors have length
        # zero. Entrypoint itself is inherited only when null, never for [].
        if field == "command" and not value and spec.get("entrypoint"):
            expected, source = [], "no default arguments" if value is None else "explicitly empty"
        elif value or (field == "entrypoint" and value is not None):
            expected = [v.replace("$$", "$") for v in value]
            source = "declared arguments" if expected else "explicitly empty"
        elif image is not None:
            expected = image.get(key) or []
            source = "image default" if value is None else "image default (empty command)"
        else:
            report("coverage", f"Image default unavailable for {field}.", severity="info", comparison=field)
            continue
        if field == "entrypoint" and expected == [""]:
            expected, source = [], "cleared entrypoint"
        observed = config[key] or []
        if expected != observed:
            report(field, f"Deployed {field} differs.", source, "different arguments" if observed else "empty")


def compare(model, spec, container, report):
    config = container["Config"]
    host = container["HostConfig"]
    labels = config["Labels"]
    project = model.get("name") or labels.get(PREFIX + "project")
    service = labels[PREFIX + "service"]
    identity(spec, container, project, service, report)
    image = container.get("ImageConfig")
    reference_name = spec.get("image")
    if not reference_name and project and "build" in spec:
        reference_name = f"{project}-{service}"
        if config.get("Image") == f"{project}_{service}":
            reference_name = config["Image"]
    if reference_name and reference_name != config.get("Image"):
        def reference(value):
            return value if re.fullmatch(r"[a-zA-Z0-9_./:-]{1,160}(@sha256:[a-f0-9]{64})?", value or "") else "<withheld>"
        report("image", "Image reference differs.", reference(reference_name), reference(config.get("Image")))
        # The deployed image cannot establish defaults for another reference.
        image = None
    execution(spec, container, image, report)
    policy = host["RestartPolicy"]
    actual = policy.get("Name") or "no"
    if policy.get("MaximumRetryCount"):
        actual += ":" + str(policy["MaximumRetryCount"])
    deploy = spec.get("deploy") or {}
    restart = deploy.get("restart_policy")
    expected = spec.get("restart") or "no"
    if restart:
        expected = {"any": "always", "none": "no", "on-failure": "on-failure"}.get(restart.get("condition"))
        if expected == "on-failure" and restart.get("max_attempts"):
            expected += ":" + str(restart["max_attempts"])
    if expected == "on-failure:0":
        expected = "on-failure"
    if not expected or not re.fullmatch(r"always|unless-stopped|no|on-failure(:[0-9]+)?", expected):
        report("coverage", "Restart policy comparison unavailable.", severity="info", comparison="restart")
    elif expected != actual:
        report("restart", "Restart policy differs.", expected, actual)
    limits = (deploy.get("resources") or {}).get("limits") or {}
    for field, limit, key in (("cpus", "cpus", "NanoCpus"), ("mem_limit", "memory", "Memory"),
                              ("pids_limit", "pids", "PidsLimit")):
        expected = spec.get(field, limits.get(limit)) or 0
        if field == "cpus":
            expected = int(Decimal(str(expected)) * 10**9)
        actual = host.get(key) or 0
        if int(expected) != actual and not (field == "pids_limit" and expected in (0, -1) and actual in (0, -1)):
            report("limits", f"{key} differs.", str(expected), str(actual))
    environment(spec, container, image, report)
    networking(model, spec, container, report)


def evaluate(full, active, inventory):
    """Inventory is project-filtered. None requests definition-only health evidence."""
    services = full["services"]
    selected = active["services"] if active is not None else {}
    dependencies = defaultdict(set)
    for spec in services.values():
        for name, dep in (spec.get("depends_on") or {}).items():
            dependencies[name].add(dep.get("condition"))
    members = defaultdict(list)
    observed = []
    differences = []
    summaries = []
    states = []

    def report(check, message, expected=None, observed=None, severity=None, comparison=None):
        differences.append(dict(check=check, message=message, service=identifier(name),
                                expected=expected, observed=observed, material=severity is None,
                                severity=severity or "warning", container=current, comparison=comparison))

    for container in inventory or []:
        labels = container["Config"].get("Labels") or {}
        name = labels.get(PREFIX + "service")
        oneoff = labels.get(PREFIX + "oneoff", "").lower() == "true"
        task = "service_completed_successfully" in dependencies[name]
        status = lifecycle(container["State"], task or oneoff)
        current = identifier(container["Name"].lstrip("/"))
        observed.append(dict(name=current, service=identifier(name), state=status, oneoff=oneoff))
        if oneoff or name not in services:
            report("coverage", "One-off or unmatched container excluded from comparison.", severity="info", comparison="inventory")
            continue
        members[name].append(container)
        states.append(status)
        if status in ("unhealthy", "failed"):
            report("state", f"Container is {status}.", severity="warning")
        elif status == "unknown":
            report("coverage", "Container state unavailable.", severity="info", comparison="state")
        compare(full, selected.get(name, services[name]), container, report)

    deployed = bool(members)
    for name, definition in services.items():
        current = None
        spec = selected.get(name, definition)
        task = "service_completed_successfully" in dependencies[name]
        group = members[name]
        healthcheck(spec, group, "service_healthy" in dependencies[name], task, report)
        if inventory is None or (name not in selected and not group):
            continue
        deploy = spec.get("deploy") or {}
        explicit = "scale" in spec or "replicas" in deploy
        expected = spec.get("scale", deploy.get("replicas", 1))
        if deploy.get("mode", "replicated") != "replicated" or type(expected) != int or expected < 0:
            expected = None
            report("coverage", "Replica target unavailable.", severity="info", comparison="replicas")
        count = len(group)
        missing = max(0, expected - count) if expected is not None else None
        if deployed and expected is not None and expected != count:
            if not explicit and count > expected:
                report("coverage", "Additional replicas may reflect a scale override.", str(expected), str(count),
                       severity="info", comparison="replicas")
            else:
                report("replicas", "Replica count differs.", str(expected), str(count))
                states.append("degraded")
        totals = Counter(lifecycle(c["State"], task) for c in group)
        summaries.append(dict(service=identifier(name), active=name in selected, expected=expected, observed=count,
                              running=sum(c["State"].get("Status") == "running" for c in group),
                              missing=missing, stopped=totals["stopped"], completed=totals["completed"],
                              states=dict(totals)))
    return dict(containers=len(inventory or []), inventory=observed, services=summaries,
                health=[aggregate(states) if states or not inventory else "unknown"],
                changes=sorted({d["check"] for d in differences if d["material"]}), differences=differences,
                partial=any(d["check"] == "coverage" for d in differences))
