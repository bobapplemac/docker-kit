# File:        lib/inspection.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Compose selection and orchestration.
# SPDX-License-Identifier: 0BSD
"""Compose selection and orchestration. Operation decisions live in checks.py."""
import argparse
import json
import os
import signal
from itertools import islice
import shutil
from pathlib import Path
import re
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import native
from native import BASES, OVERRIDES, conventional
OPERATIONS = ("backup", "restore", "monitor")


def present(path):
    try:
        path.lstat()
        return True
    except FileNotFoundError:
        return False


def interactive(args):
    return args.format != "json" and sys.stdin.isatty() and sys.stdout.isatty()


def choose(directory, args, names=BASES):
    found = conventional(directory, names)
    if len(found) > 1:
        if interactive(args) and not args.host:
            for n, path in enumerate(found, 1):
                print(f"  [{n}] {path.name}", file=sys.stderr)
            print("Select a definition [cancel]: ", end="", file=sys.stderr, flush=True)
            answer = sys.stdin.readline().strip()
            if answer in map(str, range(1, len(found)+1)):
                return found[int(answer)-1]
        raise ValueError("Multiple Compose definitions. Select a file explicitly.")
    return found[0] if found else None


def host_root():
    try:
        import config
        return Path(config.load()["stack_root"])
    except (ImportError, ValueError, OSError):
        raise ValueError("Cannot read or validate host configuration.") from None


def select(args):
    value = args.file
    if not value:
        path = None if args.host else choose(Path.cwd(), args)
        if path is None:
            if args.host or (args.stage != "source" and not
                             (args.project or args.override or args.env_file or args.operation)):
                args.host = True
                return host_root(), None
            return None, Path.cwd()/"compose.yaml"
    elif value != "." and "/" not in value and not value.endswith((".yaml", ".yml")):
        if not re.fullmatch("[a-z0-9][a-z0-9_-]{0,127}", value):
            raise ValueError("Use a stack name or explicit path.")
        root = host_root()
        directory = root/value
        if directory.is_symlink():
            raise ValueError("Stack directory is a symbolic link.")
        return root, choose(directory, args) or directory/"compose.yaml"
    else:
        path = Path(value).absolute()
        if not path.is_symlink() and path.is_dir():
            path = choose(path, args) or path/"compose.yaml"
    if args.stage == "source":
        return None, path
    return host_root(), path


def inspect_request(args, source_report, terminal, identifier):
    try:
        root, path = select(args)
    except (ValueError, OSError) as error:
        args.file = args.file or "compose.yaml"
        message = str(error) if isinstance(error, ValueError) else "Cannot inspect the selected location."
        review, data = source_report(args, failure=message)
        return data, terminal(review, data)
    if path is not None:
        args.file = str(path)
        review, data = source_report(args)
        if args.stage == "source" and not args.override and root is None:
            return data, terminal(review, data)
        return stack_report(review, data, root, path, source_report, terminal, identifier)
    return host_report(root, args, source_report, terminal, identifier)


def note(data, check, message, *, result="deviation", stage="native", rule=None, service=None,
         required=(), action="Review the selected project and local deployment inputs."):
    severity = {"deviation": "warning", "unknown": None, "invalid": "error", "failed": "error", "info": "info"}
    data["findings"].append(dict(domain="standard" if rule else stage, rule=rule, check=check,
                                 result=result, severity=severity[result], evidence=stage,
                                 target={"service": service} if service else {}, location=None,
                                 message=message, action=action, observed=None, expected=None,
                                 why=None, snippet=None, blocks=list(required)))


def summarize(data, args):
    rows = data["findings"]
    if len(rows) > 500:
        del rows[499:]
        note(data, "limit", "Too many diagnostics. Inspect a smaller scope.", result="failed")
    for key, severity in (("warnings", "warning"), ("errors", "error"), ("info", "info")):
        data["summary"][key] = sum(r["severity"] == severity for r in rows)
    data["summary"]["unknown"] = sum(r["result"] == "unknown" for r in rows)
    results = {r["result"] for r in rows}
    focused = data.get("readiness", {}).get(args.operation)
    data["exitCode"] = (2 if "failed" in results else 1 if "invalid" in results else
                        3 if "unknown" in results or focused in ("unknown", "not_applicable") else
                        5 if focused == "blocked" else 4 if args.strict and data["summary"]["warnings"] else 0)


def readiness_text(data, verbose):
    labels = ("Backup", "Restore prerequisites", "Monitoring")
    states = {"unknown": "? Unknown", "blocked": "✗ Blocked", "ready": "✓ Ready",
              "ready_with_limitations": "! Ready with limitations", "not_applicable": "– Not applicable"}
    lines = ["", "  Operational readiness"]
    for op, label in zip(OPERATIONS, labels):
        count = sum(op in r.get("blocks", []) and r["result"] == "deviation" for r in data["findings"])
        reason = f" ({count} blocker{'s' if count != 1 else ''})" if count else ""
        lines.append(f"    {label:22} {states[data['readiness'].get(op, 'unknown')]}{reason}")
    if (data["readiness"]["backup"] == "blocked" and
            any(d["material"] for d in data.get("runtime", {}).get("differences", []))):
        lines.append("    Review drift before backup. --allow-drift covers DRIFT-01 only, never safety checks.")
    if verbose:
        lines.append("    Each operation rechecks prerequisites and its own safety limits before acting.")
    return "\n".join(lines)


def labels(container):
    return container["Config"].get("Labels") or {}


PREFIX = "com.docker.compose."


def deployed(review, data, full, active, inventory):
    import runtime
    result = runtime.evaluate(full, active, inventory)
    material = [d for d in result["differences"] if d["material"]]
    installed = data["scope"].get("stage") == "installed" and data["scope"]["files"][0] == "compose.yaml"
    data["limitations"] = []
    for diff in result["differences"]:
        stage = "runtime" if inventory is not None else "native"
        blocks = ["backup"] if installed and diff["material"] else []
        note(data, diff["check"], diff["message"], service=diff["service"], stage=stage,
             rule=review.runtime_evidence(diff), required=blocks,
             result={"warning": "deviation", "info": "info", "error": "invalid"}[diff["severity"]])
        row = data["findings"][-1]
        row.update(expected=diff["expected"], observed=diff["observed"])
        if diff["material"] and diff["check"] in ("command", "entrypoint"):
            row["action"] = "Review image defaults and deployed arguments privately before backing up."
        if diff["check"] == "coverage":
            row["action"] = "Review this comparison manually before relying on the deployed configuration."
            row["comparison"] = diff["comparison"]
            data["limitations"].append(dict(service=diff["service"], container=diff["container"],
                                            check=diff["comparison"], reason=diff["message"],
                                            operations=["backup"] if installed else []))
        if diff["container"]:
            row["target"]["container"] = diff["container"]
    if inventory is None:
        return
    safety = [row for row in data["findings"] if row["result"] == "deviation" and
              row["check"] in ("runtime-path", "runtime-service", "runtime-bind", "runtime-extra")]
    result["changes"] = sorted(set(result["changes"]).union(row["check"] for row in safety))
    result["differenceCount"] = len(material) + len(safety)
    data["runtime"] = result
    if installed and material:
        data["readiness"]["backup"] = "blocked"
    elif installed and data["limitations"] and data["readiness"]["backup"] == "ready":
        data["readiness"]["backup"] = "ready_with_limitations"


def drift_text(data):
    result = data.get("runtime", {})
    if not result.get("containers"):
        return "?"
    count = result["differenceCount"]
    if data["coverage"]["runtime"] != "complete":
        return f"{count}+" if count else "?"
    return str(count) if count else "✓"


def runtime_text(data, verbose):
    runtime = data["runtime"]
    count = runtime["containers"]
    health = runtime["health"][0]
    noun = "container" if count == 1 else "containers"
    if health == "healthy":
        healthy = sum(service["states"].get("healthy", 0) for service in runtime["services"])
        status = f"✓ {healthy} healthy container{'s' if healthy != 1 else ''}"
        if count > healthy:
            status += f" · {count} total"
    else:
        status = f"{count} {noun} · {health.capitalize()}"
    drift = drift_text(data)
    if drift == "✓":
        change = "✓ No configuration drift"
    elif drift == "?":
        change = "Configuration drift unknown"
    else:
        n = runtime["differenceCount"]
        categories = len(runtime["changes"])
        change = ("At least " if drift.endswith("+") else "") + (
            f"{n} drift difference{'s' if n != 1 else ''} in {categories} categor{'ies' if categories != 1 else 'y'}")
    lines = ["  " + status, "  " + change]
    if verbose:
        for service in runtime["services"]:
            profile = "" if service["active"] else " (inactive profile)"
            counts = ", ".join(f"{service[k] if service[k] is not None else '?'} {k}"
                               for k in ("expected", "running", "stopped", "missing", "completed"))
            lines.append(f"    {service['service']}{profile} · {counts}")
    return lines


def automatic_trust(args, installed):
    if installed:
        return True  # native.resolve still verifies owner, path and permissions.
    if args.stage in ("resolved", "runtime") or args.operation:
        return True
    if interactive(args):
        print("Resolve this trusted project with local Compose and environment files? [y/N] ",
              end="", file=sys.stderr, flush=True)
        return sys.stdin.readline().strip().lower() in ("y", "yes")
    return False


def inspect_models(reviews, data, path, root, identifier, inventory, inventory_error):
    import checks
    import native
    args = reviews[0].args
    installed = root is not None and path.parent.parent == root
    scope = data["scope"]
    scope.update(stage="installed" if installed else "template", operation=args.operation,
                 profiles=args.profile or ["native-default"])
    coverage = data["coverage"]
    data["readiness"] = dict.fromkeys(OPERATIONS, "unknown")
    if not automatic_trust(args, installed):
        coverage.update(native="skipped", runtime="skipped")
        note(data, "trust", "Source only. Use --resolved for a trusted checkout.", result="info")
        return
    need_inventory = (args.stage == "runtime" or args.operation == "backup" or
                      (args.stage is None and installed and (args.host or not args.operation)))
    if need_inventory:
        if not args.host:
            try:
                inventory = native.inventory()
            except (native.Failure, OSError, ValueError, KeyError, TypeError):
                inventory_error = True
        if inventory_error:
            coverage["runtime"] = "unavailable"
            explicit = args.stage == "runtime" or args.operation == "backup"
            note(data, "inventory", "Cannot read local containers. Check Docker socket access.",
                 stage="runtime", result="failed" if explicit else "unknown")
        else:
            coverage["runtime"] = "blocked"
    try:
        full, active, notices, has_env = native.resolve(reviews, args)
    except native.Failure as error:
        coverage["native"] = {"unknown": "partial", "failed": "failed", "invalid": "blocked"}[error.result]
        deployed_here = installed and any(labels(c).get(PREFIX+"project") == path.parent.name for c in inventory or [])
        if error.check == "inputs" and (deployed_here or present(path.parent/".env")):
            note(data, "deployment", "Review missing or unsafe inputs for this deployment." if deployed_here
                 else "Check the existing configuration before deployment.")
        note(data, error.check, str(error), result=error.result,
             action="Verify deployment-local inputs. A reusable recipe can be checked with --source.")
        return
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        coverage["native"] = "failed"
        note(data, "execution", "Cannot inspect the selected inputs. Check Docker CLI and file access.", result="failed")
        return
    coverage["native"] = "complete"
    scope.update(effectiveProject=identifier(full["name"]), activeServices=sorted(map(identifier, (active or {}).get("services", {}))),
                 environment="explicit" if args.env_file else "local" if has_env else "none")
    for code, message in notices:
        note(data, code, message, result="info" if code in ("ambient-unknown", "template-unused") else "deviation")
    expected = path.parent.name if installed else args.project or full["name"]
    if installed and args.project and args.project != expected:
        note(data, "expectation", "Expected identity differs from installation directory.", rule="ID-02")
    selected = None
    if need_inventory and inventory is not None:
        selected = [c for c in inventory if labels(c).get(PREFIX + "project") == expected]
    networkless = False
    if installed:
        try:
            networkless = checks.host_profile() == "networkless"
        except ValueError:
            networkless = None
            note(data, "profile", "Host network profile is unavailable.", result="unknown")
    facts = checks.inspect(full, expected, path.parent, selected, active_model=active, networkless=networkless,
                           files=[r.args.file for r in reviews])
    data["readiness"] = checks.readiness(facts)
    if active is None:
        coverage["native"] = "partial"
    if active is None or any(code == "unset" for code, _ in notices):
        for op in OPERATIONS:
            if data["readiness"][op] in ("ready", "ready_with_limitations"):
                data["readiness"][op] = "unknown"
    data["prerequisites"] = facts
    for row in facts:
        if row["status"] == "pass" or row["stage"] == "runtime" and selected is None:
            continue
        result = "unknown" if row["status"] == "unknown" else "deviation"
        note(data, row["check"], row["message"], stage=row["stage"], rule=row["rule"],
             service=identifier(row["service"]) if row["service"] else None,
             result=result, required=row["required_by"],
             action="Recheck the affected prerequisite with fresh local evidence." if row["required_by"]
             else "Review the effective service definition before changing it.")
    deployed(reviews[0], data, full, active, selected)
    if selected is not None:
        incomplete = any(r["stage"] == "runtime" and r["status"] == "unknown" for r in facts)
        coverage["runtime"] = ("partial" if incomplete or active is None or data["runtime"]["partial"]
                               else "complete")
    if not installed or path.name != "compose.yaml":
        data["readiness"] = dict.fromkeys(OPERATIONS, "not_applicable")
        for finding in data["findings"]:
            finding.pop("blocks", None)
    elif (args.override or args.env_file or args.profile or conventional(path.parent, BASES) != [path]
          or len(conventional(path.parent, OVERRIDES)) > 1):
        for op in OPERATIONS:
            if data["readiness"][op] in ("ready", "ready_with_limitations"):
                data["readiness"][op] = "unknown"
        note(data, "selection", "Recheck one compose.yaml and at most one conventional override with deployment defaults.",
             result="info")
    if args.operation and data["readiness"][args.operation] in ("unknown", "not_applicable"):
        note(data, "scope", "The selected inputs cannot establish readiness for this operation.", result="unknown")


def stack_report(review, data, root, path, source_report, terminal, identifier,
                 inventory=None, inventory_error=False):
    args = review.args
    reviews = [review]
    if root and path.parent.parent == root:
        data["scope"]["stage"] = "installed"
        if (review.project and review.project != "<withheld>" and review.project != path.parent.name
                and args.project != path.parent.name):
            note(data, "directory-name", "Declared project differs from the installation directory.",
                 stage="source", rule="ID-02", action="Review deployment identity before renaming a stack.")
    try:
        extra = [Path(p).absolute() for p in args.override]
        if not extra and args.stage != "source" and path.name in BASES:
            auto = choose(path.parent, args, OVERRIDES)
            if auto:
                extra.append(auto)
        for candidate in extra:
            name = identifier(candidate.name)
            if name in data["scope"]["files"]:
                raise ValueError("Use distinct filenames for ordered inputs.")
            child, fragment = source_report(argparse.Namespace(**dict(vars(args), file=str(candidate))), fragment=True)
            reviews.append(child)
            data["scope"]["files"].append(name)
            data["findings"].extend(fragment["findings"])
            if fragment["coverage"]["source"] != "complete":
                data["coverage"]["source"] = fragment["coverage"]["source"]
    except (OSError, ValueError):
        note(data, "override", "Cannot select unique overrides. Specify an explicit ordered list.", result="failed")
    review.contexts = {r.file: r for r in reviews}
    if args.stage != "source":
        if any(r["result"] in ("invalid", "failed") for r in data["findings"]):
            data["coverage"]["native"] = "blocked"
            data["readiness"] = dict.fromkeys(OPERATIONS, "unknown")
        else:
            inspect_models(reviews, data, path, root, identifier, inventory, inventory_error)
    if "readiness" in data:
        data.setdefault("limitations", [])
    if "readiness" in data and (not root or path.parent.parent != root or path.name != "compose.yaml"):
        data["readiness"] = dict.fromkeys(OPERATIONS, "not_applicable")
    summarize(data, args)
    return data, terminal(review, data)


def host_report(root, args, source_report, terminal, identifier):
    import native
    import socket
    projects = {}
    other = []
    inventory = None
    failure = False
    requested = args.stage not in ("source", "resolved") or args.operation == "backup"
    if requested:
        try:
            inventory = native.inventory()
        except (native.Failure, OSError, ValueError, KeyError, TypeError):
            failure = True
    errors = []
    try:
        entries = list(islice(root.iterdir(), 4097))
        if len(entries) > 4096:
            raise OSError
        for folder in sorted(entries):
            if folder.is_symlink() or not folder.is_dir():
                continue
            try:
                if not any(present(folder/n) for n in BASES):
                    continue
                path = choose(folder, args)
                if not re.fullmatch("[a-z0-9][a-z0-9_-]{0,127}", folder.name):
                    raise ValueError
                if len(projects) >= 128:
                    errors.append("stack count above 128")
                    break
                projects[folder.name] = path
            except (OSError, ValueError):
                errors.append(identifier(folder.name))
    except OSError:
        errors.append("stack root")
    reports = []
    details = []
    width = shutil.get_terminal_size().columns
    narrow = width < 70
    expanded = width >= 86
    heading = "  Stack / Health · Standards · Drift · B R M" if narrow else (
        "  Stack                  Health       Standards     Drift   " +
        ("Backup  Restore  Monitor" if expanded else "B R M"))
    lines = ["Docker Kit · Host Inspection", "",
             f"  {identifier(socket.gethostname())} · {len(projects)} stack{'s' if len(projects) != 1 else ''} · " +
             (f"{len(inventory)} container{'s' if len(inventory) != 1 else ''}" if inventory is not None else "inventory unavailable" if requested
              else "inventory not requested"), "", heading, "  " + "─" * (min(width, len(heading))-2)]
    mapping = {"ready_with_limitations": "!", "unknown": "?", "ready": "✓", "blocked": "✗", "not_applicable": "-"}
    for project, path in projects.items():
        options = argparse.Namespace(**dict(vars(args), file=str(path)))
        review, data = source_report(options)
        data, text = stack_report(review, data, root, path, source_report, terminal, identifier, inventory, failure)
        data["stack"] = project
        reports.append(data)
        rt = data.get("runtime", {})
        health = ",".join(rt.get("health", ["?"])).capitalize()
        if any(row["rule"] == "HEALTH-01" and row["severity"] == "warning" for row in data["findings"]):
            health += " !"
        drift = drift_text(data)
        warnings = sum(row["severity"] == "warning" and row["rule"] not in ("DRIFT-01", "HEALTH-01")
                       for row in data["findings"])
        status = ("Error" if data["summary"]["errors"] else
                  f"{warnings} warning{'s' if warnings != 1 else ''}" if warnings
                  else "?" if data["summary"]["unknown"] else "✓")
        ready = " ".join(mapping[data.get("readiness", {}).get(op, "not_applicable")] for op in OPERATIONS)
        if expanded:
            ready = "       ".join(ready.split())
        if narrow or len(project) > 22 or len(health) > 12:
            lines.extend([f"  {project}", f"    {health} · {status} · {drift} · {ready}"])
        else:
            lines.append(f"  {project:22} {health:12} {status:13} {drift:7} {ready}")
        if args.verbose:
            details.append(text)
    if not expanded:
        lines += ["", "  B Backup · R Restore · M Monitoring"]
    lines += ["", "  ✓ Ready or clear   ! Limited   ✗ Blocked",
              "  ? Unknown   - Not applicable", "  + Partial drift count   Health ! Warning",
              "", "  Run docker-kit lint <stack> for details."]
    accounted = {r["stack"] for r in reports if "runtime" in r}
    for item in inventory or []:
        project = labels(item).get(PREFIX+"project")
        if project in accounted:
            continue
        reason = ("Project comparison unavailable" if project in projects else
                  "Project outside discovery or missing definition" if project else "Standalone container")
        persistent = item["HostConfig"]["RestartPolicy"]["Name"] in ("always", "unless-stopped")
        other.append(dict(name=identifier(item["Name"].lstrip("/")), project=identifier(project) if project else None,
                          severity="warning" if project or persistent else "info", message=reason))
    if other:
        lines += ["", "  Unmanaged workloads"]
        for row in other:
            lines.append(f"  {row['severity'].upper()}  {row['name']} · {row['message']}")
    if failure:
        lines.append("  Cannot inspect the local Docker socket. Check Engine and permissions.")
    for name in errors:
        lines.append(f"  Incomplete selection for {name}. Check access and specify one Compose file.")
    codes = {r["exitCode"] for r in reports}
    if failure or errors:
        codes.add(2)
    if args.strict and any(r["severity"] == "warning" for r in other):
        codes.add(4)
    code = next((n for n in (2, 1, 3, 5, 4) if n in codes), 0)
    if code in (1, 2, 3):
        lines.append("  Host inspection incomplete.")
    return dict(schema="docker-kit.host/1", strict=bool(args.strict), redacted=args.redact,
                scope=dict(root=str(root), containers=len(inventory) if inventory is not None else None),
                stacks=reports, unmanaged=other, selectionErrors=errors,
                inventory="failed" if failure else "complete" if requested else "not_requested",
                exitCode=code), "\n".join(lines) + ("\n\n" + "\n\n".join(details) if details else "")


# Source preview. Keep this entry point in the installed inspection module:
# older updaters publish a fixed list of private files.
class Invalid(Exception):
    pass


class Partial(Exception):
    pass


def read_document(path, text=None):
    import lint
    if text is None:
        try:
            text = lint.read_source(path).decode("utf-8")
        except UnicodeError:
            raise Invalid(f"{lint.identifier(path.name)}: invalid UTF-8.") from None
    doc = lint.Review(argparse.Namespace(file=str(path)))
    doc.raw = text.encode()
    doc.text = text
    doc.lines = text.splitlines(keepends=True)
    try:
        doc.root = doc.parse(text)
        if not doc.root or not doc.root.mapping:
            raise Invalid(f"{doc.file}:1:1: Expected one Compose mapping.")
        doc.check_keys(doc.root)
    except lint.yaml.YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        pos = f":{mark.line+1}:{mark.column+1}" if mark else ""
        raise Invalid(f"{doc.file}{pos}: Invalid YAML.") from None
    for row in doc.findings:
        if row["result"] == "invalid":
            loc = row["location"]
            raise Invalid(f"{doc.file}:{loc['line']}:{loc['column']}: {row['message']}")
    return doc


def walk(node, path=(), masking=False):
    """Yield authored scalars with their enclosing property names. Never follow aliases."""
    if masking and node.event.anchor:
        path = ("content", *path)  # Aliases can place the value in a sensitive field.
    if node.mapping:
        for key, value in node.pairs():
            if key.value is None:
                raise Invalid("Unsupported non-scalar mapping key.")
            yield key, path, True
            yield from walk(value, path + (key.value,), masking)
    elif node.value is not None:
        if re.search(r"[\ud800-\udfff]", node.value):
            mark = node.event.start_mark
            raise Invalid(f"Invalid Unicode scalar at {mark.line+1}:{mark.column+1}.")
        yield node, path, False
    else:
        for child in node.children:
            yield from walk(child, path, masking)


def line_end(node):
    line = node.last_line()
    if line is None:
        raise Partial
    return line + 1


def merge_document(base, layer):
    """Splice unambiguous block properties. Decline merges requiring normalization."""
    import lint
    services = base.root.fields().get("services")
    extra = layer.root.fields()
    if not services or not services.mapping or set(extra) != {"services"} or not extra["services"].mapping:
        raise Partial
    if any(doc.root.opaque or doc.root.event.anchor or "<<" in doc.root.fields() for doc in (base, layer)):
        raise Partial
    if any(symbol in doc.text for doc in (base, layer) for symbol in ("\r", "\t")):
        raise Partial
    if any(line.lstrip().startswith("#") or re.search(r":\s+#", line) for line in layer.lines):
        raise Partial
    lines = base.lines.copy()
    inserts = {}

    def annotate(index, raw):
        indent = " " * (len(raw)-len(raw.lstrip()))
        if "#" in raw:
            inserts.setdefault(index, []).append(f"{indent}# From {layer.file}\n")
            return raw
        return raw.rstrip("\n") + f"  # {layer.file}\n"

    def block(node):
        if node.opaque or not node.mapping or node.event.flow_style or node.event.anchor or "<<" in node.fields():
            raise Partial
        return {k.value: (k, v) for k, v in node.pairs()}

    def combine(current, override, depth):
        before = block(current)
        items = block(override).items()
        if depth == 1:
            items = sorted(items, key=lambda pair: lint.RANK.get(pair[0], (99, 0)))
        for name, (key, value) in items:
            if key.opaque or value.opaque or value.event.anchor or name == "<<":
                raise Partial
            start = key.event.start_mark
            raw = layer.lines[start.line]
            if raw[:start.column].strip() or key.end.line != start.line:
                raise Partial
            if depth == 0:
                if name not in before:
                    raise Partial
                combine(before[name][1], value, 1)
                continue
            if depth == 1 and name not in ("image", "hostname", "container_name", "restart", "user",
                                           "working_dir", "pull_policy", "environment", "labels", "ports",
                                           "domainname", "platform", "stop_grace_period", "stop_signal"):
                raise Partial
            if name in before:
                old_key, old = before[name]
                if depth == 1 and name in ("environment", "labels"):
                    combine(old, value, 2)
                elif depth == 1 and name == "ports":
                    # Append only literal, distinct short bindings. Compose can
                    # otherwise replace entries by their normalized identity.
                    ports = set()
                    for seq in (old, value):
                        if (not isinstance(seq.event, lint.ev.SequenceStartEvent) or seq.event.flow_style
                                or seq.opaque or seq.event.anchor):
                            raise Partial
                        for item in seq.children:
                            match = re.fullmatch(r"(\d+):(\d+)(?:/(tcp|udp))?", item.value or "")
                            if not match or item.opaque or item.event.anchor:
                                raise Partial
                            port = int(match[1]), int(match[2]), match[3] or "tcp"
                            if port in ports:
                                raise Partial
                            ports.add(port)
                            if seq is value:
                                index = line_end(old)
                                indent = old.children[0].event.start_mark.column - 2
                                source = layer.lines[item.event.start_mark.line].lstrip()
                                if not source.startswith("- ") or item.end.line != item.event.start_mark.line:
                                    raise Partial
                                added = annotate(index, " "*indent + source)
                                inserts.setdefault(index, []).append(added)
                else:
                    if (old.value is None or value.value is None or old.opaque or old.event.anchor
                            or not old.value and not old.event.style or not value.value and not value.event.style
                            or old.event.start_mark.line != old_key.event.start_mark.line
                            or value.event.start_mark.line != start.line or value.end.line != start.line
                            or old.end.line != old.event.start_mark.line):
                        raise Partial
                    line = old.end.line
                    left = lines[line][:old.event.start_mark.column]
                    right = lines[line][old.end.column:]
                    new = raw[value.event.start_mark.column:value.end.column]
                    comment = raw[value.end.column:].strip()
                    if comment and "#" in right:
                        raise Partial
                    if comment:
                        right = "  " + comment + "\n"
                    lines[line] = annotate(line, left + new + right)
            else:
                if value.value is None or value.end.line != start.line or depth == 1 and name in ("ports", "environment", "labels"):
                    raise Partial
                index = line_end(current)
                if depth == 1:
                    for field, (k, _) in before.items():
                        if field in lint.RANK and lint.RANK[field] > lint.RANK[name]:
                            index = k.event.start_mark.line
                            if index and lines[index-1].lstrip().startswith("#"):
                                raise Partial
                            if lint.RANK[field][0] != lint.RANK[name][0]:
                                while index and not lines[index-1].strip():
                                    index -= 1
                            break
                indent = current.event.start_mark.column
                added = annotate(index, " "*indent + raw.lstrip())
                inserts.setdefault(index, []).append(added)

    combine(services, extra["services"], 0)
    for index in sorted(inserts, reverse=True):
        if index and not lines[index-1].endswith("\n"):
            lines[index-1] += "\n"
        lines[index:index] = inserts[index]
    try:
        return read_document(Path(base.args.file), "".join(lines))
    except Invalid:
        raise Partial from None


def env_sources(doc, base):
    """Collect only explicit, local service env_file inputs for --expand."""
    services = doc.root.fields().get("services")
    if not services:
        return
    if services.opaque or not services.mapping or "<<" in services.fields():
        raise Partial
    total = 0
    for service, spec in services.fields().items():
        if spec.opaque or not spec.mapping or "<<" in spec.fields():
            raise Partial
        fields = spec.fields()
        if "env_file" not in fields:
            continue
        env = fields.get("environment")
        if spec.event.flow_style or env and (env.opaque or env.event.anchor or not env.mapping or env.event.flow_style or "<<" in env.fields()):
            raise Partial
        ref = fields["env_file"]
        if ref.opaque or ref.event.anchor:
            raise Partial
        origins, sources = {}, []
        for entry in ([ref] if ref.mapping or ref.value is not None else ref.children):
            item = entry.fields()
            if entry.opaque or entry.event.anchor or any(n.opaque or n.event.anchor for n in entry.children):
                raise Partial
            if entry.mapping and (set(item) - {"path", "required"} or "path" not in item):
                raise Partial
            name = item["path"].value if item else entry.value
            if not name or not re.fullmatch(r"[a-zA-Z0-9_./-]+", name):
                raise Partial
            path = base/name
            if not path.is_relative_to(base) or ".." in path.parts or path.resolve() != path:
                raise Partial
            if any(not native.trusted(base/parent, directory=True) for parent in path.relative_to(base).parents):
                raise Partial
            raw = native.read_local(path, optional=True)
            if raw is None:
                if item.get("required") and item["required"].value == "false":
                    continue
                raise Partial
            total += len(raw)
            if len(sources) >= 32 or total > 2 << 20:
                raise Partial
            sources.append(raw)
            # Only infer attribution for unambiguous single-line assignments.
            for line in raw.decode("utf-8-sig").splitlines():
                if not line.strip() or line.lstrip().startswith("#"):
                    continue
                key = re.match(r"\s*(?:export\s+)?([a-zA-Z_]\w*)\s*=", line)
                if not key or key[1] == "<<":
                    raise Partial
                origins[key[1]] = name
        yield service, sources, origins


def expand_document(doc, values, origins):
    lines = doc.lines.copy()
    changes = []
    services = doc.root.fields()["services"].fields()
    for name, variables in values.items():
        fields = {k.value: (k, v) for k, v in services[name].pairs()}
        key, ref = fields["env_file"]
        indent = " " * key.event.start_mark.column
        if any("#" in line for line in lines[key.event.start_mark.line:line_end(ref)]):
            raise Partial
        env = fields.get("environment")
        inline = env[1].fields() if env else {}
        extra = []
        previous = None
        if variables.keys() != origins[name].keys():
            raise Partial
        for var, origin in origins[name].items():
            if var in inline:
                continue
            if origin != previous:
                extra.append(indent + "  # From " + origin + "\n")
                previous = origin
            if not isinstance(variables[var], str):
                raise Partial
            extra.append(f"{indent}  {var}: {quoted(variables[var])}\n")
        changes.append((key.event.start_mark.line, line_end(ref), []))
        if env and extra:
            start = env[0].event.start_mark.line + 1
            if env[1].event.start_mark.column != len(indent)+2:
                raise Partial
            changes.append((start, start, extra + [f"\n{indent}  # From {doc.file}\n"]))
        elif extra:
            changes[-1] = (*changes[-1][:2], [indent + "environment:\n", *extra])
    for start, end, replacement in sorted(changes, reverse=True):
        lines[start:end] = replacement
    try:
        return read_document(Path(doc.args.file), "".join(lines))
    except Invalid:
        raise Partial from None


VARIABLE = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")
SUPPLIED, DEFAULT, MISSING = "32", "33", "1;31"


def bounded(parts):
    import lint
    size = 0
    for text, style in parts:
        size += len(text)
        if size > 8 << 20:
            raise lint.Limit
        yield text, style


def interpolate(value, values, observe, level=0):
    """Split substitutions for display. Preserve the literal of each missing expression."""
    if level > 16:
        raise Partial
    cursor = 0
    while (start := value.find("$", cursor)) >= 0:
        if start > cursor:
            yield value[cursor:start], None
        cursor = start + 1
        if value.startswith("$", cursor):
            cursor += 1
            yield "$$", None
            continue
        braced = value.startswith("{", cursor)
        match = VARIABLE.match(value, cursor + int(braced))
        if not match:
            if braced:
                raise Partial
            yield "$$", None
            continue
        key, cursor = match[0], match.end()
        op = body = ""
        if braced:
            depth = 1
            end = cursor
            while end < len(value) and depth:
                depth += (value[end] == "{") - (value[end] == "}")
                end += 1
            if depth:
                raise Partial
            tail = value[cursor:end-1]
            cursor = end
            if tail:
                operator = re.match(r":?[-?+]", tail)
                if not operator:
                    raise Partial
                op, body = operator[0], tail[operator.end():]
        literal = value[start:cursor]
        present = values is not None and key in values
        available = present and (values[key] != "" or not op.startswith(":"))
        if values is None or not available and (not op or op.endswith("?")):
            observe(key, MISSING)
            yield literal, MISSING
        elif op.endswith("+") or (not available and op.endswith("-")):
            observe(key, DEFAULT)
            if available or not op.endswith("+"):
                nested = list(bounded(interpolate(body, values, observe, level+1)))
                if any(style == MISSING for _, style in nested):
                    yield literal, MISSING
                else:
                    yield "".join(v for v, _ in nested), DEFAULT
            else:
                yield "", DEFAULT
        else:
            observe(key, SUPPLIED)
            yield values[key], SUPPLIED
    if cursor < len(value):
        yield value[cursor:], None


def mask_scalar(path, original, value):
    import lint
    fields = path[2:] if path[:1] == ("services",) else path
    sensitive = any(lint.CREDENTIAL.search(k) or k in ("command", "entrypoint", "test", "script", "content")
                    for k in fields)
    if sensitive or "\n" in value or re.search(r"(?i)[?&](auth\w*|pwd|sig|key|token)=", value):
        return "<redacted>" if value else None
    # Preserve the user and host only for unambiguous user:password URLs.
    url = re.fullmatch(r"([A-Za-z][\w+.-]*://[\w.-]+:)([^@/\s?#]+)(@[\w.:\[\]-]+(?:/[\w./-]*)?)", value)
    if url and re.match(r"^[\w+.-]+://(?:[\w.-]+|\$\{?\w+\}?):", original):
        user = original.split("://", 1)[1].split(":", 1)[0]
        suffix = original.rsplit("@", 1)[-1]
        if (not lint.CREDENTIAL.search(user) and not lint.CREDENTIAL.search(suffix)
                and not lint.MATERIAL.search(url[1]) and not lint.MATERIAL.search(url[3]) and not lint.CREDENTIAL.search(url[3])):
            return url[1] + "<redacted>" + url[3]
    if path and path[-1] in ("environment", "labels") and "=" in value:
        key, raw = value.split("=", 1)
        if lint.conceal(raw, key) or lint.CREDENTIAL.search(original):
            return key + "=<redacted>" if VARIABLE.fullmatch(key) else "<redacted>"
    if (lint.conceal(value, path[-1] if path else "") or
            lint.CREDENTIAL.search(original) and "$" in original or "://" in value and "@" in value):
        return "<redacted>" if value else None
    return None


def colorize(text, style, color):
    return f"\033[{style}m{text}\033[0m" if color and text and style else text


def quoted(text):
    # JSON escapes are valid in double-quoted YAML, except surrogate pairs.
    # Keep non-BMP characters intact even alongside invisible controls.
    encoded = json.dumps(text, ensure_ascii=False)
    return re.sub(r"[\x7f-\x9f\u061c\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]",
                  lambda m: f"\\u{ord(m[0]):04x}", encoded)


def quote_parts(parts, style, color):
    value = "".join(text for text, _ in parts)
    # Keep plain scalars only when both YAML syntax and string type are clear.
    if (not style and re.fullmatch(r"[A-Za-z_./][A-Za-z0-9_:./@+-]*", value)
            and not value.endswith(":") and value.lower() not in
            ("yes", "no", "y", "n", "true", "false", "on", "off", "null", ".nan", ".inf")):
        quote = ""
    else:
        quote = "'" if style == "'" and value.isprintable() else '"'

    def escape(text):
        if quote == "'":
            return text.replace("'", "''")
        if quote:
            return quoted(text)[1:-1]
        return text
    return quote + "".join(colorize(escape(text), tint, color) for text, tint in parts) + quote


def safe_source(text):
    text = re.sub(r"\r(?!\n)", "\n", text)
    return "".join(c if c in "\r\n\t\ufeff" or c.isprintable() or c.isspace() and ord(c) >= 160
                   else ascii(c)[1:-1] for c in text)


def display(doc, values, args, occurrences, issues):
    import lint

    def comment(match):
        text = match[0]
        provenance = text.removeprefix("# ") in args.layers or text.startswith("# From ")
        if args.redact and (lint.CREDENTIAL.search(text) or lint.MATERIAL.search(text) or re.search(r"(?i)[?&](pwd|sig)=", text)):
            return colorize("# <redacted>", "35", args.color)
        return colorize(safe_source(text), "35" if provenance else "2;37", args.color)

    def gap(text):
        # Only gaps between parser spans contain YAML comments.
        return re.sub(r"#[^\r\n]*", comment, safe_source(text))

    output = []
    cursor = 0
    size = 0
    for node, path, key in walk(doc.root, masking=args.redact):
        event = node.event
        start, end = event.start_mark.index, node.end.index
        output.append(gap(doc.text[cursor:start]))
        raw = doc.text[start:end]
        cursor = end
        value = node.value
        if key:
            output.append(colorize(safe_source(raw), "1;36" if path == ("services",) else "36", args.color))
            continue
        where = (doc.file, event.start_mark.line+1)

        def observe(name, kind):
            if occurrences is not None:
                occurrences.append((name, kind, *where))

        try:
            if event.tag or event.anchor or event.style in ("|", ">"):
                if "$" in value:
                    raise Partial
                parts = [(value, None)]
            else:
                parts = list(bounded(interpolate(value, values, observe)))
        except Partial:
            issues.add("Unsupported interpolation at %s:%d." % where)
            parts = [(value, MISSING)]
        nonempty = [(t, c) for t, c in parts if t]
        if any(style == MISSING and VARIABLE.fullmatch(text[1:]) and
               re.match("[A-Za-z_0-9]", nonempty[i+1][0]) for i, (text, style) in enumerate(nonempty[:-1])):
            parts = [(value, MISSING)]
        rendered = "".join(text for text, _ in parts)
        masked = mask_scalar(path, value, rendered) if args.redact else None
        if args.redact and (event.anchor or event.style in ("|", ">")):
            masked = "<redacted>"
        if masked:
            prefix = f"&{event.anchor} " if event.anchor else ""
            result = prefix + quote_parts([(masked, "35")], event.style, args.color)
            if raw.endswith("\n"):
                result += "\n"
        elif not any(t for _, t in parts) or (rendered == value and not args.color):
            result = safe_source(raw)
        elif rendered == value and raw in (value, f"'{value}'", f'"{value}"'):
            result = (event.style or "") + "".join(colorize(safe_source(t), c, args.color)
                                                    for t, c in parts) + (event.style or "")
        elif rendered == value:
            result = safe_source(raw)
        elif event.anchor or event.tag or event.style in ("|", ">"):
            result = colorize(safe_source(raw), MISSING, args.color)
        else:
            result = quote_parts(parts, event.style, args.color)
        size += len(result)
        if size > 8 << 20:
            raise lint.Limit
        output.append(result)
    output.append(gap(doc.text[cursor:]))
    return "".join(output)


def runtime_preview(docs, args):
    """Supplementary evidence only. Bound the whole lookup, including Compose."""
    if args.no_runtime or args.env_file or args.override or not Path("/var/run/docker.sock").exists():
        return
    import checks
    import runtime
    base = Path(args.file).parent
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,127}", base.name):
        return
    signal.setitimer(signal.ITIMER_REAL, 0.36)
    try:
        if base.parent != host_root() or native.operational_files(base) != [Path(d.args.file) for d in docs]:
            return
        rows = native.inventory(base.name)
        if not any(r["State"]["Status"] == "running" for r in rows):
            return
        if not all(checks.canonical(labels(r), base, [d.args.file for d in docs]) for r in rows):
            return
        command, inputs, _, _ = native.prepare(docs, args)
        model, missing = native.render(base, command, [])
        if missing or model["name"] != base.name:
            return
        if any(native.read_local(p, optional=True) != raw for p, raw in inputs.items()):
            return
        report = runtime.evaluate(model, model, rows)
        changes = [d for d in report["differences"] if d["material"]]
        if changes:
            count = len(changes)
            services = len({d["service"] for d in changes})
            kinds = ", ".join(report["changes"])
            print("⚠ Running deployment differs from saved configuration.", file=sys.stderr)
            print(f"  {count} difference{'s' if count != 1 else ''} across {services} "
                  f"service{'s' if services != 1 else ''} ({kinds}).", file=sys.stderr)
            if args.verbose:
                for row in changes:
                    print(f"  {row['service']} · {row['check']} · {row['message']}", file=sys.stderr)
            print(f"  Run 'docker-kit lint {base.name}' for details.", file=sys.stderr)
    except Exception:
        if args.verbose:
            print("  Runtime comparison unavailable.", file=sys.stderr)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)


def show_args():
    class Parser(argparse.ArgumentParser):
        def error(self, message):
            self.exit(2, "docker-kit show: Invalid arguments. See docker-kit show --help.\n")

    parser = Parser(prog="docker-kit show", allow_abbrev=False,
                    description="Preview a trusted Compose recipe. Output may contain credentials.")
    parser.add_argument("file", nargs="?", metavar="STACK|PATH")
    parser.add_argument("--verbose", "-v", action="store_true", help="Explain inputs on stderr")
    parser.add_argument("--expand", action="store_true", help="Include reviewed service environment files")
    parser.add_argument("--no-runtime", action="store_true", help="Skip local Engine comparison")
    parser.add_argument("--env-file", help="Select an interpolation file instead of local .env")
    parser.add_argument("--override", action="append", default=[], help="Supply an ordered override (repeatable)")
    disclosure = parser.add_mutually_exclusive_group()
    disclosure.add_argument("--redact", action="store_true", help="Conceal likely credentials")
    disclosure.add_argument("--unredacted", dest="redact", action="store_false", help="Show actual values (default)")
    colors = parser.add_mutually_exclusive_group()
    colors.add_argument("--plain", dest="color", action="store_const", const="never")
    colors.add_argument("--color", choices=("auto", "always", "never"), default="auto")
    parser.set_defaults(stage="source", format="text", host=False, color="auto", redact=False)
    args = parser.parse_args()
    args.color = args.color == "always" or (args.color == "auto" and sys.stdout.isatty()
        and os.getenv("TERM", "dumb") not in ("", "dumb") and "NO_COLOR" not in os.environ)
    return args


def show():
    import lint
    args = show_args()
    if not lint.yaml:
        raise OSError
    signal.signal(signal.SIGALRM, lint.timeout)
    signal.alarm(12)
    args.file = args.file or "."
    try:
        _, path = select(args)
        layers = [Path(p).absolute() for p in args.override]
        if not layers and path.name in BASES:
            override = choose(path.parent, args, OVERRIDES)
            if override:
                layers.append(override)
    except ValueError as error:
        print("docker-kit show:", error, file=sys.stderr)
        return 2
    if not present(path) or len(layers) > 8 or len({p.name for p in [path, *layers]}) != len(layers)+1:
        print("docker-kit show: Select a readable Compose file and distinct overrides. "
              "Usage: docker-kit show [STACK|PATH]", file=sys.stderr)
        return 2
    args.file = str(path)
    if sum(p.lstat().st_size for p in [path, *layers]) > 4 << 20:
        raise lint.Limit
    docs = [read_document(p) for p in [path, *layers]]
    args.layers = [doc.file for doc in docs[1:]]
    issues = set()
    merged = docs[0]
    try:
        for layer in docs[1:]:
            merged = merge_document(merged, layer)
        output_docs = [merged]
    except Partial:
        issues.add("Cannot safely consolidate overrides. Showing separate source documents.")
        output_docs = docs
    project = docs[0].root.fields().get("name")
    declared = project is not None
    project = project.value if project and re.fullmatch("[a-z0-9][a-z0-9_-]*", project.value or "") else None
    names = set()
    for doc in docs:
        for node, fields, key in walk(doc.root):
            if key:
                if not fields and node.value == "include" or len(fields) == 2 and node.value in ("extends", "provider"):
                    issues.add("External composition preserved without loading other projects.")
                continue
            names.update(filter(None, re.findall(r"\$\$|\$\{?([a-zA-Z_]\w*)", node.value, re.ASCII)))

    base = path.parent
    env = Path(args.env_file).absolute() if args.env_file else base/".env"
    inputs, files, origins = {}, {}, {}
    trusted = (base.resolve() == base and native.trusted(base, directory=True)
               and all(p.resolve() == p and native.trusted(p) for p in [path, *layers]))
    if args.expand and len(output_docs) == 1:
        try:
            if not trusted and any(key and node.value == "env_file" for node, _, key in walk(merged.root)):
                raise Partial
            for service, sources, keys in env_sources(merged, base):
                if len(files) >= 64:
                    raise Partial
                files[service], origins[service] = sources, keys
        except (Partial, native.Failure, OSError, UnicodeError):
            issues.add("Service environment inputs missing or unsupported. Keeping env_file declarations.")
            files.clear()
    values = {}
    expanded = {}
    if names or files or args.env_file:
        try:
            if (args.env_file or present(env) or files) and not trusted:
                raise Partial
            env = native.selected_environment(base, args, inputs)
            raw_inputs = [inputs[env], *(s for sources in files.values() for s in sources)]
            if names.intersection({"HOME", "DOCKER_CONFIG", "PATH", "LC_ALL"}) or any(
                    re.search(rb"\$\{?(?:HOME|DOCKER_CONFIG|PATH|LC_ALL)\b", raw or b"")
                    for raw in raw_inputs):
                raise Partial
            if declared and not project and ("COMPOSE_PROJECT_NAME" in names or
                    any(b"COMPOSE_PROJECT_NAME" in (raw or b"") for raw in raw_inputs)):
                raise Partial
            if inputs[env] or files or names.intersection({"COMPOSE_PROJECT_NAME", "PWD"}):
                values, expanded = native.preview_values(base, project, inputs[env], names, files)
            if expanded:
                output_docs = [expand_document(merged, expanded, origins)]
        except (Partial, native.Failure, OSError, UnicodeError, ValueError, KeyError):
            if not expanded:
                values = None
            issues.add("Cannot safely resolve selected inputs. Check local files, permissions and Compose.")
    occurrences = []
    # Compose interpolates before merging. Check even replaced values and
    # retain the real source coordinates across line insertions.
    if layers or expanded:
        for doc in docs:
            for node, _, key in walk(doc.root):
                if key or "$" not in node.value:
                    continue
                where = (doc.file, node.event.start_mark.line+1)

                def record(name, kind):
                    occurrences.append((name, kind, *where))

                try:
                    if node.event.tag or node.event.anchor or node.event.style in ("|", ">"):
                        raise Partial
                    for _ in bounded(interpolate(node.value, values, record)):
                        pass
                except Partial:
                    issues.add("Unsupported interpolation at %s:%d." % where)
        if layers and (issues or any(kind == MISSING for _, kind, *_ in occurrences)):
            issues.add("Cannot safely consolidate overrides. Showing separate source documents.")
            output_docs = docs
    documents = [display(doc, values, args, None if layers or expanded else occurrences, issues)
                 for doc in output_docs]
    if len(documents) == 1:
        rendered = documents[0]
    else:
        rendered = "\n".join(f"# Source: {doc.file}\n" + ("" if doc.document.explicit else "---\n") + text
                             for doc, text in zip(docs, documents))
    if len(rendered.encode()) > 12 << 20:
        raise lint.Limit
    signal.alarm(0)

    def notice(message):
        print(message, file=sys.stderr)

    notice("⚠ Best-effort redaction. Review before sharing." if args.redact else
           "⚠ Unredacted output. Use --redact before sharing.")
    unresolved = sorted({key for key, kind, *_ in occurrences if kind == MISSING})
    if unresolved:
        issues.add("Unresolved: " + ", ".join(unresolved))
    conflicts = sorted({key for key, *_ in occurrences if key in os.environ and values is not None and
                        os.environ[key].replace("$", "$$") != values.get(key)})
    if conflicts:
        notice("⚠ Different shell inputs ignored: " + ", ".join(conflicts))
    if args.verbose:
        notice("Docker Kit · Compose Preview\n")
        notice("  Stack          " + (project or lint.identifier(base.name)))
        notice("  Source         " + docs[0].file)
        env_name = env.name if re.fullmatch(r"\.env(?:\.[\w.-]+)?", env.name) else lint.identifier(env.name)
        notice("  Environment    " + (env_name if env.exists() else "none"))
        notice("  Overrides      " + (", ".join(args.layers) or "none"))
        if expanded and len(output_docs) == 1:
            for service, entries in origins.items():
                notice(f"  Service files  {lint.identifier(service)} · " + (", ".join(dict.fromkeys(entries.values())) or "empty"))
        lines = {}
        for number, line in enumerate((inputs.get(env) or b"").decode(errors="replace").splitlines(), 1):
            assignment = re.match(r"\s*(?:export\s+)?([a-zA-Z_]\w*)\s*=", line)
            if assignment:
                lines[assignment[1]] = number
        for style, label in ((SUPPLIED, "Supplied"), (DEFAULT, "Defaults"), (MISSING, "Unresolved")):
            uses = [(name, file, line) for name, kind, file, line in occurrences if style == kind]
            if uses:
                notice(f"\n  {label} · {len(uses)}")
                for name, file, line in uses:
                    source = f"{env_name}:{lines[name]} → " if style == SUPPLIED and name in lines else ""
                    notice(f"    {name:24} {source}{file}:{line}")
    for issue in sorted(issues):
        notice("⚠ " + issue)
    if not issues:
        runtime_preview(docs, args)
    sys.stdout.buffer.write(rendered.encode("utf-8"))
    return 3 if issues else 0


if __name__ == "__main__":
    try:
        sys.exit(show())
    except Invalid as error:
        sys.exit("docker-kit show: " + str(error))
    except Exception:
        print("docker-kit show: Cannot inspect the selected inputs. Check permissions, limits and dependencies.",
              file=sys.stderr)
        sys.exit(2)
