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

import image_identity as images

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


def probe(spec, image):
    config = spec.get("healthcheck") or {}
    if config.get("disable"):
        return ["NONE"]
    test = config.get("test")
    if test:
        return [v.replace("$$", "$") for v in test]
    if image is not None:
        return (image.get("Healthcheck") or {}).get("Test") or ["NONE"]
    return None


def healthcheck(spec, members, desired, required, task, report):
    if task and not required:
        return
    explicit = probe(spec, None)
    missing = [c for c in members if
               (c["Config"].get("Healthcheck") or {}).get("Test") in (None, [], ["NONE"])
               and not (c["State"].get("Health") or {}).get("Status")]
    if explicit == ["NONE"]:
        reason = "Health check explicitly disabled."
    elif (required or not missing) and desired and all(d == ["NONE"] for d in desired):
        reason = "No effective health check in the selected definition and image."
    elif explicit or members and not missing or not members and desired and all(desired):
        return
    elif missing:
        reason = "No effective health check on a deployed container."
        if required and not all(d == ["NONE"] for d in desired):
            # Deployment evidence alone cannot invalidate a changed desired image.
            if not all(desired):
                report("dependency-health", reason + " Verify the required image probe.", severity="warning")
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
    if "Env" not in image:
        report("coverage", "Cannot compare image defaults for additional variables.", severity="info", comparison="environment")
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


def networking(model, spec, container, owners, report):
    host = container["HostConfig"]
    mode = spec.get("network_mode")
    if mode in ("host", "none", "bridge"):
        if mode != host.get("NetworkMode"):
            report("network", "Network mode differs.", mode, identifier(host.get("NetworkMode")))
    elif mode:
        shared = mode.removeprefix("service:")
        candidates = owners.get(shared, []) if mode.startswith("service:") else []
        owner = candidates[0].get("Id") if len(candidates) == 1 else ""
        if not re.fullmatch("[a-f0-9]{64}", owner or "") or not host.get("NetworkMode"):
            report("coverage", "Shared network namespace comparison unavailable.", severity="info", comparison="network-namespace")
        elif host["NetworkMode"].startswith("container:") and not re.fullmatch("container:[0-9a-f]{64}", host["NetworkMode"]):
            report("coverage", "Cannot identify the deployed namespace owner by full ID.", severity="info",
                   comparison="network-namespace")
        elif host["NetworkMode"] != "container:" + owner:
            report("network", "Shared network namespace owner differs.", identifier(shared), "different owner or mode")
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
    expected, ranges = [], set()
    for port in spec.get("ports", []):
        published = str(port.get("published") or "")
        endpoint = str(port["target"]) + "/" + port.get("protocol", "tcp"), port.get("host_ip") or ""
        if "-" in published:
            ranges.add(endpoint)
        expected.append((*endpoint, published))
    observed = [(target, binding["HostIp"], binding["HostPort"])
                for target, bindings in (host.get("PortBindings") or {}).items() for binding in bindings or []]
    if ranges:
        report("coverage", "Dynamic port range comparison unavailable.", severity="info", comparison="ports")
        expected = [p for p in expected if p[:2] not in ranges]
        observed = [p for p in observed if p[:2] not in ranges]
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
        elif key in image:
            expected = image.get(key) or []
            source = "image default" if value is None else "image default (empty command)"
        else:
            report("coverage", f"Cannot compare the image default for {field}.", severity="info", comparison=field)
            continue
        if field == "entrypoint" and expected == [""]:
            expected, source = [], "cleared entrypoint"
        observed = config[key] or []
        if expected != observed:
            report(field, f"Deployed {field} differs.", source, "different arguments" if observed else "empty")


def comparable(deployed, desired):
    """An image refresh can invalidate one default without affecting the others."""
    if deployed is None or desired is None:
        return {}
    return {key: deployed.get(key) for key in ("Cmd", "Entrypoint", "Env")
            if (deployed.get(key) or []) == (desired.get(key) or [])}


def compare_image(model, spec, container, local, report, advise):
    config = container["Config"]
    labels = config["Labels"]
    project = model.get("name") or labels.get(PREFIX + "project")
    ref = images.declared(project, labels[PREFIX + "service"], spec)
    created = config.get("Image")
    intended, original = images.key(ref), images.key(created)
    changed_name = intended and original and intended != original
    defaults = container.get("ImageConfig")
    if intended and intended == original and ref != created:
        advise("spelling", "Equivalent image spelling changed. Compose may still recreate this service.")
    if local is None:
        if changed_name:
            report("image", "Image reference differs.", ref, created)
            return {}, None
        return comparable(defaults, defaults), defaults

    requested = spec.get("platform") or ""
    target = local.get((ref, requested), {})
    deployed = container.get("Image")
    available = target.get("id")
    missing_id = not isinstance(deployed, str) or not images.IMAGE_ID.fullmatch(deployed)
    if not intended or not original:
        report("coverage", "Image reference or generated name uncertain.", severity="info", comparison="image-reference")
    if missing_id:
        report("coverage", "Deployed image ID unavailable.", severity="info", comparison="deployed-image")
    elif not container.get("ImageInfo") and defaults is None:
        report("coverage", "Exact deployed image metadata unavailable. Offline recovery may be incomplete.",
               severity="info", comparison="deployed-image")
    if intended and not available:
        missing = target.get("missing")
        report("coverage", "Declared image unavailable locally. Cannot compare image identity." if missing else
               "Could not establish local image identity.", severity="warning" if missing else "info",
               comparison="local-image", imageReference=ref)
        if missing and spec.get("pull_policy") == "never":
            advise("pull", "Pulling is disabled. Deployment may need a local image or build first.")
    if spec.get("pull_policy") == "always":
        advise("pull", "Compose may pull a different image. Comparison uses local evidence only.")

    system = target.get("platform")
    running = images.child(container.get("ImageManifestDescriptor"))
    selected = target.get("manifest")
    same_platform = (system and (not requested or system == requested)
                     and (not running or running[1] == system)
                     and (not selected or running)
                     and (not target.get("index") or running)
                     and not (target.get("single") and available == deployed and running and running[0] != available)
                     and ("ImageManifestDescriptor" not in container or running))
    if available and not same_platform:
        report("coverage", "Selected platform comparison unavailable.", severity="info", comparison="image-platform")
        advise("platform", "Confirm the selected platform and its local availability before deploying.")
    changed_id = available and not missing_id and deployed != available
    child_diff = same_platform and selected and running and selected != running
    if changed_name or changed_id or child_diff:
        facts = []
        if changed_name:
            facts.append("reference")
        if changed_id:
            facts.append("identity")
        if child_diff:
            facts.append("manifest")
        message = ("Image reference and local identity differ." if changed_name and changed_id else
                   "Image reference differs." if changed_name else
                   "Local image differs from deployed image." if changed_id else "Selected platform manifest differs.")
        if changed_id and selected and running == selected:
            message += " Selected platform manifest unchanged."
        expected, observed = ((ref, created) if changed_name else
                              (available, deployed) if changed_id else (selected[0], running[0]))
        report("image", message, expected, observed, imageReference=ref, facts=facts,
               localId=available, deployedId=None if missing_id else deployed)
    # Never borrow creation defaults from a replacement image.
    same = not missing_id and available == deployed and same_platform and not child_diff
    desired = target.get("config") if same_platform and isinstance(target.get("config"), dict) else None
    if same:
        defaults = defaults if defaults is not None else desired
        if desired is None:
            desired = defaults
    changed = changed_id or child_diff or changed_name and not same or (requested or available) and not same_platform
    return comparable(defaults, desired if changed else defaults), desired


def compare(model, spec, container, local, owners, report, advise):
    host = container["HostConfig"]
    labels = container["Config"]["Labels"]
    project = model.get("name") or labels.get(PREFIX + "project")
    service = labels[PREFIX + "service"]
    identity(spec, container, project, service, report)
    image, desired = compare_image(model, spec, container, local, report, advise)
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
    networking(model, spec, container, owners, report)
    test = probe(spec, desired)
    actual = (container["Config"].get("Healthcheck") or {}).get("Test") or ["NONE"]
    if test and test != actual:
        report("probe", "Deployed health check differs.", "disabled" if test == ["NONE"] else "configured probe",
               "absent" if actual == ["NONE"] else "different probe")
    return test


def evaluate(full, active, inventory, local=None):
    """Inventory is project-filtered. None requests definition-only health evidence."""
    services = full["services"]
    selected = active["services"] if active is not None else {}
    dependencies = defaultdict(set)
    members = defaultdict(list)
    probes = defaultdict(list)
    advice = []
    unavailable = set()
    observed = []
    differences = []
    summaries = []
    states = []

    def report(check, message, expected=None, observed=None, severity=None, comparison=None, **facts):
        if comparison == "local-image":
            if name in unavailable:
                return
            unavailable.add(name)
        differences.append(dict(check=check, message=message, service=identifier(name),
                                expected=expected, observed=observed, material=severity is None,
                                severity=severity or "warning", container=None if comparison == "local-image" else current,
                                comparison=comparison, **facts))

    def advise(check, message, compact=False):
        row = dict(service=identifier(name), check=check, message=message, compact=compact)
        if (active is not None and (name in selected or check == "profile")
                and row not in advice):
            advice.append(row)

    for container in inventory or []:
        labels = container["Config"].get("Labels") or {}
        name = labels.get(PREFIX + "service")
        if name in services and labels.get(PREFIX + "oneoff", "").lower() != "true":
            members[name].append(container)

    for consumer, definition in services.items():
        spec = selected.get(consumer, definition)
        for name, dep in (spec.get("depends_on") or {}).items():
            condition = dep.get("condition")
            if condition == "service_healthy" and (dep.get("required") is False or
                    consumer not in members and (consumer not in selected or
                    not spec.get("scale", (spec.get("deploy") or {}).get("replicas", 1)))):
                continue
            dependencies[name].add(condition)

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
        states.append(status)
        if status in ("unhealthy", "failed"):
            report("state", f"Container is {status}.", severity="warning")
        elif status == "unknown":
            report("coverage", "Container state unavailable.", severity="info", comparison="state")
        probes[name].append(compare(full, selected.get(name, services[name]), container, local, members, report, advise))

    deployed = bool(members)
    for name, definition in services.items():
        current = None
        spec = selected.get(name, definition)
        task = "service_completed_successfully" in dependencies[name]
        group = members[name]
        if (not group and local is not None and name in selected and
                spec.get("scale", (spec.get("deploy") or {}).get("replicas", 1))):
            ref = images.declared(full.get("name"), name, spec)
            info = local.get((ref, spec.get("platform") or ""), {})
            if info.get("platform") and info.get("config") is not None:
                probes[name].append(probe(spec, info["config"]))
        healthcheck(spec, group, probes[name], "service_healthy" in dependencies[name], task, report)
        if inventory is None or (name not in selected and not group):
            continue
        deploy = spec.get("deploy") or {}
        explicit = "scale" in spec or "replicas" in deploy
        expected = spec.get("scale", deploy.get("replicas", 1))
        if deploy.get("mode", "replicated") != "replicated" or type(expected) != int or expected < 0:
            expected = None
            report("coverage", "Replica target unavailable.", severity="info", comparison="replicas")
        count = len(group)
        if not count and expected and local is not None:
            ref = images.declared(full.get("name"), name, spec)
            info = local.get((ref, spec.get("platform") or ""), {})
            if ref and not info.get("id"):
                missing = info.get("missing")
                report("coverage", "Declared image unavailable locally." if missing else
                       "Could not establish local image availability.", severity="warning" if missing else "info",
                       comparison="local-image", imageReference=ref if images.key(ref) else None)
                if missing and spec.get("pull_policy") == "never":
                    advise("pull", "Pulling is disabled. Deployment may need a local image or build first.")
            elif spec.get("platform") and not info.get("platform"):
                report("coverage", "Selected platform availability unknown.", severity="info", comparison="image-platform")
                advise("platform", "Check local platform availability before deploying.")
        missing = max(0, expected - count) if expected is not None else None
        if name not in selected:
            expected = missing = None
            advise("profile", "Existing members are outside the selected profiles. Review them separately.")
        elif deployed and expected is not None and expected != count:
            if not explicit and count > expected:
                report("coverage", "Additional replicas may reflect a scale override.",
                       severity="info", comparison="replicas")
                expected = missing = None
            else:
                report("replicas", "Replica count differs.", str(expected), str(count))
                states.append("degraded")
            if count > (expected if explicit else 1):
                limit = f"declared count is {expected}" if explicit else "default is 1"
                advise("reduction", f"{count} container{'s' if count != 1 else ''} present, {limit}. "
                       "Compose may remove extra replicas.", True)
        totals = Counter(lifecycle(c["State"], task) for c in group)
        if name in selected and expected != 0:
            if totals["completed"]:
                advise("completed", "A completed initialization task may run again.")
            if totals["stopped"]:
                advise("stopped", "Compose may start stopped containers.")
        summaries.append(dict(service=identifier(name), active=name in selected, expected=expected, observed=count,
                              running=sum(c["State"].get("Status") == "running" for c in group),
                              missing=missing, stopped=totals["stopped"], completed=totals["completed"],
                              states=dict(totals)))
    return dict(containers=len(inventory or []), inventory=observed, services=summaries,
                health=[aggregate(states) if states or not inventory else "unknown"],
                changes=sorted({d["check"] for d in differences if d["material"]}), differences=differences,
                considerations=advice, partial=any(d["check"] == "coverage" for d in differences))
