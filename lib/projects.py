# File:        lib/projects.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Compose selection and orchestration.
# SPDX-License-Identifier: 0BSD
"""Compose selection and orchestration. Operation decisions live in checks.py."""
import argparse
import os
from itertools import islice
import shutil
from pathlib import Path
import re
import sys

import disclosure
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
        if path is None and not args.host and native.incomplete(Path.cwd()):
            path = Path.cwd()/"compose.yaml"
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
        rows[-1]["disposition"] = "active"
    data["summary"]["waived"] = sum(r.get("disposition") == "waived" for r in rows)
    for key, severity in (("warnings", "warning"), ("errors", "error"), ("info", "info")):
        data["summary"][key] = sum(r["severity"] == severity and r.get("disposition") != "waived" for r in rows)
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
    if setup := data.get("setup"):
        status = setup["status"]
        icon = {"complete":"✓", "verified":"✓", "not_started":"○", "unknown":"?"}.get(status, "!")
        lines.append(f"    {'Setup':22} {icon} {status.replace('_',' ').capitalize()}")
        if verbose:
            for row in setup["outstanding"]:
                lines.append("      " + row["key"] + " · " + (row["detail"] or row["status"]))
            for key in setup.get("descendantsNotInspected", ()):
                lines.append("      " + key + " · descendants not inspected")
        if status not in ("complete", "verified"):
            lines.append("      Run docker-kit setup --check to review outstanding requirements.")
    for op, label in zip(OPERATIONS, labels):
        count = sum(op in r.get("blocks", []) and r["result"] == "deviation" for r in data["findings"])
        reason = f" ({count} blocker{'s' if count != 1 else ''})" if count else ""
        lines.append(f"    {label:22} {states[data['readiness'].get(op, 'unknown')]}{reason}")
        for row in data["findings"]:
            if op in row.get("blocks", ()) and row.get("disposition") == "waived":
                lines.append("      " + (row["target"].get("service") or "Stack") + " · " + row["message"])
    if verbose:
        lines.append("    Each operation rechecks prerequisites and its own safety limits before acting.")
    return "\n".join(lines)


def labels(container):
    return container["Config"].get("Labels") or {}


PREFIX = "com.docker.compose."


def deployed(review, data, full, active, inventory):
    import image_identity
    import runtime
    local = None
    if inventory is not None:
        lookup = getattr(review.args, "image_lookup", None) or image_identity.Lookup()
        private = review.preferences.private_fields if hasattr(review, "preferences") else ()
        local = lookup.collect(full, active, inventory, private)
    result = runtime.evaluate(full, active, inventory, local)
    if hasattr(review, "preferences") and review.args.redact:
        disclosure.protect_runtime(result, review.preferences.private_fields)
    material = [d for d in result["differences"] if d["material"]]
    installed = data["scope"].get("stage") == "installed" and data["scope"]["files"][0] == "compose.yaml"
    data["limitations"] = []
    for diff in result["differences"]:
        stage = "runtime" if inventory is not None else "native"
        note(data, diff["check"], diff["message"], service=diff["service"], stage=stage,
             rule=review.runtime_evidence(diff),
             result={"warning": "deviation", "info": "info", "error": "invalid"}[diff["severity"]])
        row = data["findings"][-1]
        row.update(expected=diff["expected"], observed=diff["observed"])
        for key in ("imageReference", "facts", "localId", "deployedId"):
            if key in diff:
                row[key] = diff[key]
        if diff["check"] == "image":
            row["action"] = "Review local image selection before deployment. A changed ID alone cannot establish a newer version."
        if diff["check"] == "probe":
            row["action"] = "Check the intended probe and its dependencies before redeploying."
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
              row["check"] in ("runtime-path", "runtime-service", "runtime-bind", "runtime-extra", "live-storage")]
    result["changes"] = sorted(set(result["changes"]).union(row["check"] for row in safety))
    result["differenceCount"] = len(material) + len(safety)
    data["runtime"] = result
    if installed and data["limitations"] and data["readiness"]["backup"] == "ready":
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
            profile = "" if service["active"] else " (outside selection)" if data["coverage"]["native"] == "complete" else " (check selection)"
            counts = ", ".join(f"{service[k] if service[k] is not None else '?'} {k}"
                               for k in ("expected", "running", "stopped", "missing", "completed"))
            lines.append(f"    {service['service']}{profile} · {counts}")
    advice = [r for r in runtime.get("considerations", ()) if verbose or r["compact"]]
    if advice:
        lines.extend(["", "  Deployment considerations"])
        for row in advice:
            lines.append(f"    {'!' if row['compact'] else '·'} {row['service']} · {row['message']}")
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
    from lint import service_key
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
    import settings
    reviews[0].preferences = settings.resolve(reviews, args)
    if not reviews[0].preferences.valid:
        reviews[0].preferences.private_fields.add("*")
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
            note(data, "inventory", "Cannot read local containers. Check the running Engine and socket access.",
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
    reviews[0].models = full, active
    hidden = args.redact and {"*", "name"} & reviews[0].preferences.private_fields
    scope.update(effectiveProject=disclosure.MASK if hidden else identifier(full["name"]),
                 activeServices=sorted(map(identifier, (active or {}).get("services", {}))),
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
                           files=[r.args.file for r in reviews], preferences=reviews[0].preferences)
    data["readiness"] = checks.readiness(facts)
    if any(code == "profile-inputs" for code, _ in notices):
        coverage["native"] = "partial"
        if data["readiness"]["backup"] == "ready":
            data["readiness"]["backup"] = "unknown"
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
        # In a portable recipe absent deployment paths are ordinary. Preserve
        # raw evidence, but report boundary uncertainty only for an installation.
        # Without a host layout a live match cannot be attempted. Keep the raw
        # unknown, but do not obscure the confirmed blocker that caused it.
        if row["status"] == "unknown" and (row["check"] == "storage-policy"
                or row["check"] == "live-storage" and any(
                    r["check"] in ("nested-mount", "bind-available") and r["status"] == "fail" for r in facts)
                or row["check"] == "nested-mount" and (not installed or any(
                    r["check"] == "bind-available" and r["status"] == "fail" for r in facts))):
            continue
        result = "unknown" if row["status"] == "unknown" else "deviation"
        note(data, row["check"], row["message"], stage=row["stage"], rule=row["rule"],
             service=service_key(row["service"]) if row["service"] else None,
             result=result, required=row["required_by"],
             action="Recheck the affected prerequisite with fresh local evidence." if row["required_by"]
             else "Review the effective service definition before changing it.")
        if row["check"] == "live-storage" and row["status"] == "fail":
            data["findings"][-1].update(action=checks.LIVE_GUIDANCE, bind=row.get("bind"))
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


def setup_inspection(review, reviews, data, state):
    """Source authoring must not probe deployment paths, native inputs or state."""
    if (not state.trusted or data["coverage"]["native"] not in ("complete", "partial")):
        return
    import environment
    import setup

    full, active = getattr(review, "models", (None, None))
    try:
        env = environment.Environment(reviews, state, review.args)
        progress = setup.Progress(env.base)
        plan = setup.Inspection(env, progress, full, active, check_network="runtime" in data)
        if not active and data["coverage"]["native"] == "partial":
            import filesystem
            plan.rows.append(filesystem.Item("model", "Compose", "unknown", "Resolve the missing deployment inputs."))
        if plan.rows or any(v.required for v in env.variables.values()) or progress.started:
            data["setup"] = plan.report()
            data["readiness"]["setup"] = plan.status
            if any(i.status == "invalid" for i in plan.rows):
                note(data, "declarations", "Resolve conflicting setup declarations.", stage="settings", result="invalid")
            # Declared but outstanding paths are one readiness discrepancy. Keep the
            # independent operation blockers without manufacturing a strict warning.
            if not review.args.operation and not progress.complete and not data.get("runtime", {}).get("containers"):
                declared = plan.fs.markers() | {i.resource.path for i in plan.issues if i.resource}
                pending = set()
                for service, spec in (full or {}).get("services", {}).items():
                    missing = {Path(m["source"]) for m in spec.get("volumes", [])
                               if m.get("type") == "bind" and not Path(m["source"]).exists()}
                    if missing and missing <= declared:
                        pending.add(service)
                for row in data["findings"]:
                    if row["result"] == "deviation" and (row["check"] == "declared-storage"
                            or row["check"] == "bind-available" and row["target"].get("service") in pending):
                        row.update(result="info", severity="info")
        return plan
    except (OSError, ValueError, native.Failure, KeyError, TypeError):
        if any(state.values.get(k) for k in ("accounts", "files", "directories", "environment")):
            data["setup"] = dict(status="unknown", outstanding=[
                dict(group="inputs", key="Setup inputs", status="unknown", detail="Review state and deployment input access.")])
            data["readiness"]["setup"] = "unknown"
            note(data, "setup", "Cannot verify setup inputs. Review configuration and state.", stage="settings",
                 result="unknown")


def stack_report(review, data, root, path, source_report, terminal, identifier,
                 inventory=None, inventory_error=False):
    args = review.args
    reviews = [review]
    try:
        incomplete = native.incomplete(path.parent)
    except OSError:
        incomplete = False  # source and settings inspection report access failures separately
    if incomplete:
        if not present(path):
            data["findings"] = [row for row in data["findings"] if row["check"] != "read"]
        data["coverage"]["native"] = "blocked"
        data["readiness"] = dict.fromkeys(OPERATIONS, "blocked")
        data["limitations"] = []
        note(data,"restore-incomplete","Incomplete restoration. Review .docker-kit/restore-incomplete.json before use.",
             stage="operation",result="deviation",required=OPERATIONS,
             action="Do not deploy. Inspect partial data, original filenames, storage and images.")
        summarize(data,args)
        if data["exitCode"] in (0,4):
            data["exitCode"] = 3
        return data, terminal(review,data)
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
    if all(r.root and r.root.mapping for r in reviews) and not any(
               r["result"] in ("failed", "invalid") and r["evidence"] == "source"
               for r in data["findings"]):
        import settings
        import waivers
        preferences = args
        if data["coverage"]["native"] in ("skipped", "blocked", "failed"):
            preferences = argparse.Namespace(**dict(vars(args), stage="skipped"))
        state = getattr(review, "preferences", None) or settings.resolve(reviews, preferences)
        if state.valid:
            from lint import setup_advice
            plan = setup_inspection(review, reviews, data, state)
            setup_advice(reviews, data, state, plan)
        if args.format == "json" or args.verbose:
            from lint import context
            for doc in reviews:
                safe = state.valid and not any(f["check"] == "override" for f in data["findings"])
                names = state.classified if state.trusted else state.historical
                context(doc, data["findings"], names if safe else None, state.historical)
        waivers.apply(data, state, args)
        summarize(data, args)
        if args.waivers and state.clean:
            return data, waivers.listing(state, args)
        if (args.waive or args.unwaive) and state.clean and data["exitCode"] not in (1, 2):
            args.saved = waivers.manage(reviews, data, state, args)
    else:
        summarize(data, args)
    return data, terminal(review, data)


def host_report(root, args, source_report, terminal, identifier):
    import socket
    projects = {}
    other = []
    inventory = None
    failure = False
    requested = args.stage not in ("source", "resolved") or args.operation == "backup"
    if requested:
        import image_identity
        args.image_lookup = image_identity.Lookup()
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
                if not any(present(folder/n) for n in BASES) and not native.incomplete(folder):
                    continue
                path = choose(folder, args) or folder/"compose.yaml"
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
    import settings
    ignored = []
    private_projects = set()
    if args.no_waivers:
        lines.insert(3, "  Saved waivers disabled for this inspection.")
    for project, path in projects.items():
        exclusion = None if native.incomplete(path.parent) else settings.discovery(path, args.stage == "source")
        if exclusion:
            members = [disclosure.MASK if args.redact else identifier(c["Name"].lstrip("/"))
                       for c in inventory or []
                       if labels(c).get(PREFIX+"project") == project]
            ignored.append(dict(stack=project, origin=exclusion,
                                containers=members if inventory is not None else None))
            continue
        options = argparse.Namespace(**dict(vars(args), file=str(path)))
        review, data = source_report(options)
        data, text = stack_report(review, data, root, path, source_report, terminal, identifier, inventory, failure)
        if data["scope"].get("effectiveProject") == disclosure.MASK:
            private_projects.add(review.models[0]["name"])
        data["stack"] = project
        reports.append(data)
        rt = data.get("runtime", {})
        health = ",".join(rt.get("health", ["?"])).capitalize()
        if any(row["rule"] == "HEALTH-01" and row["severity"] == "warning"
               and row.get("disposition") != "waived" for row in data["findings"]):
            health += " !"
        drift = drift_text(data)
        if any(r["check"] == "coverage" and r["severity"] == "warning" for r in data["findings"]):
            drift += " !"
        warnings = sum(row.get("disposition") != "waived" and row["severity"] == "warning" and row["rule"] not in ("DRIFT-01", "HEALTH-01")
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
        if "setup" in data:
            lines.append("    Setup · " + data["setup"]["status"].replace("_", " ").capitalize())
        if args.verbose:
            details.append(text)
        else:
            if data["summary"]["waived"]:
                lines.append(f"    {data['summary']['waived']} waived")
            for row in data["findings"]:
                if row.get("blocks") and row["result"] == "deviation":
                    lines.append("    " + ", ".join(row["blocks"]) + " · " + row["message"])
            for item in rt.get("considerations", ()):
                if item["compact"]:
                    lines.append(f"    ! {item['service']} · {item['message']}")
    if not expanded:
        lines += ["", "  B Backup · R Restore · M Monitoring"]
    lines += ["", "  ✓ Ready or clear   ! Limited   ✗ Blocked",
              "  ? Unknown   - Not applicable", "  + Partial drift count   Health or drift ! Warning",
              "", "  Run docker-kit lint <stack> for details."]
    accounted = {r["stack"] for r in reports if "runtime" in r}
    if ignored:
        lines += ["", "  Ignored stacks"]
        for entry in ignored:
            accounted.add(entry["stack"])
            n = len(entry["containers"] or [])
            count = f"{n} container{'s' if n != 1 else ''}" if inventory is not None else "inventory unavailable"
            label = " · " + settings.origin(entry["origin"]) if args.verbose else ""
            lines.append(f"  INFO  {entry['stack']} · {count}{label}")
    for item in inventory or []:
        project = labels(item).get(PREFIX+"project")
        if project in accounted:
            continue
        reason = ("Project comparison unavailable" if project in projects else
                  "Project outside discovery or missing definition" if project else "Standalone container")
        persistent = item["HostConfig"]["RestartPolicy"]["Name"] in ("always", "unless-stopped")
        withhold = args.redact and (project in projects or project in private_projects)
        other.append(dict(name=disclosure.MASK if withhold else identifier(item["Name"].lstrip("/")),
                          project=disclosure.MASK if project in private_projects else identifier(project) if project else None,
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
    return dict(schema="docker-kit.host/2", strict=bool(args.strict), redacted=args.redact,
                scope=dict(root=str(root), containers=len(inventory) if inventory is not None else None),
                stacks=reports, waiversDisabled=args.no_waivers, ignored=ignored, unmanaged=other, selectionErrors=errors,
                inventory="failed" if failure else "complete" if requested else "not_requested",
                exitCode=code), "\n".join(lines) + ("\n\n" + "\n\n".join(details) if details else "")
