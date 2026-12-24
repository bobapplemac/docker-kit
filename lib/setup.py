# File:        lib/setup.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Inspect, plan and prepare one Compose stack. Never deploy it.
# SPDX-License-Identifier: 0BSD
"""The wizard and lint share inspection. Neither state nor lint authorizes a change."""
import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import textwrap

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import checks
import config
import disclosure
import environment
import filesystem
import lint
import localfiles
import native
import projects
import settings
import show

LABELS = {"environment": "Environment", "accounts": "System accounts", "networks": "Networking",
          "storage": "External storage", "directories": "Directories", "files": "Files",
          "model": "Deployment inputs"}
OK = "ready"


def unique(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("Duplicate state key. Inspect .docker-kit/state.json.")
    return value


class Progress:
    """Persist decisions and canary history, never answers or authorization."""
    def __init__(self, base):
        localfiles.private_directory(base)
        self.path = base/localfiles.STATE
        self.raw = localfiles.read(self.path)
        try:
            self.data = json.loads(self.raw, object_pairs_hook=unique) if self.raw is not None else {}
            self.setup = self.data.get("setup", {})
            self.started = "setup" in self.data and set(self.setup) != {"canaries"}
            self.answers = self.setup.get("environment", {})
            self.history = self.setup.get("canaries", {})
            if (not all(isinstance(k, str) and v in ("default", "unset", "deferred", "review")
                        for k, v in self.answers.items())
                    or not all(isinstance(v, list) and all(isinstance(n, str) for n in v)
                               for v in self.history.values())
                    or not isinstance(self.setup.get("completed_at", ""), str)):
                raise ValueError
        except (ValueError, TypeError, AttributeError, RecursionError):
            raise ValueError("Invalid .docker-kit/state.json. Review and recover the file before continuing.") from None

    @property
    def complete(self):
        return bool(self.setup.get("completed_at"))

    def save(self, *, reset=False):
        if reset:
            self.setup = {}
            self.answers = {}
        if self.answers:
            self.setup["environment"] = self.answers
        else:
            self.setup.pop("environment", None)
        if self.history:
            self.setup["canaries"] = self.history
        if self.history and not reset and set(self.setup) == {"canaries"}:
            self.setup["started"] = True
        if self.complete:
            self.setup.pop("started", None)
        if self.setup or not reset:
            self.data["setup"] = self.setup
        else:
            self.data.pop("setup", None)
        updated = (json.dumps(self.data, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()
        if updated != self.raw and (self.data or self.raw is not None):
            localfiles.write(self.path, updated, self.raw)
            self.raw = updated
        self.started = not reset

    def remember(self, items):
        for row in items:
            if row.established:
                name = str(Path(row.resource.spec["canary"]))
                key = row.resource.history_key(self.path.parent.parent)
                group = self.history.setdefault(key, [])
                if name not in group:
                    group.append(name)


def networks(model, hide=False, *, inspect_engine=True):
    """Query only external networks referenced by the active Compose model."""
    if not model:
        return []
    selected = {key for service in model["services"].values() for key in service.get("networks") or {}}
    needed = {n.get("name", key) for key, n in model.get("networks", {}).items()
              if key in selected and n.get("external")}
    rows = []
    if any(checks.needs_bridge(s) for s in model["services"].values()):
        try:
            if checks.host_profile() == "networkless":
                rows.append(filesystem.Item("networks", "Host profile", "blocked",
                            "Networkless host. Review service networking and docker-kit doctor."))
        except ValueError:
            rows.append(filesystem.Item("networks", "Host profile", "unknown",
                        "Check the recorded network profile and permissions with docker-kit doctor.",
                        privileged=bool(os.geteuid())))
    if not needed:
        return rows
    if not inspect_engine:
        return rows + [filesystem.Item("networks", "External networks", "unknown",
                       "Engine inspection was not requested. Use setup --check to verify external networks.")]
    try:
        if len(needed) > 64:
            raise ValueError
        raw = native.run(["network", "ls", "--no-trunc", "--format", "{{json .}}"], network=True)[0]
        available = [json.loads(line) for line in raw.splitlines()]
        for name in sorted(needed):
            known = [n for n in available if n["Name"] == name]
            managed = name == "docker-internal"
            row = filesystem.Item("networks", disclosure.MASK if hide else lint.identifier(name))
            if len(known) != 1:
                row.block("Run docker-kit doctor to review the shared bridge." if managed else
                          "Verify the external Docker network name and provision it independently.")
            elif managed:
                network, = json.loads(native.run(["network", "inspect", "docker-internal"], network=True)[0])
                if (network["Driver"] != "bridge" or network["Scope"] != "local" or network["Internal"]
                        or network.get("EnableIPv4") is False):
                    row.block("Run docker-kit doctor. Review host profile and shared bridge settings.")
            rows.append(row)
    except (native.Failure, OSError, ValueError, KeyError, TypeError):
        return rows + [filesystem.Item("networks", "External networks", "unknown",
                                "Cannot verify local networks. Check the Engine and socket access.",
                                privileged=bool(os.geteuid()))]
    return rows


def outstanding(var, decisions):
    if var.present:
        return var.missing or decisions.get(var.name) == "review"
    return var.required or decisions.get(var.name) == "deferred"


def answered(var, decisions):
    if outstanding(var, decisions):
        return False
    choice = decisions.get(var.name)
    return bool(var.present or choice == "unset" or choice == "default" and var.defaults)


class Inspection:
    """The same plan supplies the wizard, check and trusted deployment inspection."""
    def __init__(self, env, progress, full, active, *, recursive=False, admin=None, check_network=True):
        self.env, self.progress = env, progress
        env.resolved_services(active)
        self.full, self.active = full, active
        self.fs = filesystem.Plan(env.base, env.state.values, None if env.unsafe_bind else full,
                                  env.values, env.secrets, progress.history, recursive, admin,
                                  unavailable=env.unavailable, protected=env.inputs)
        self.rows = []
        self.proposed = []
        self.new = [k for k, v in env.variables.items() if not v.present and not answered(v, progress.answers)
                    and progress.answers.get(k) not in ("deferred", "review")]
        if env.needs_file and env.raw is None:
            self.rows.append(filesystem.Item("environment", ".env", "missing", "Create the referenced service environment file."))
        for name, var in env.variables.items():
            action, _ = var.suggested(env.values)
            if outstanding(var, progress.answers):
                detail = ("Keep existing value or edit it deliberately." if action == "keep" else
                          "Generate " + var.spec["generate"] if action == "generate" else
                          "Accept the proposed deployment value." if action == "write" else
                          "Review competing defaults or service input and supply the intended value." if action == "review" else
                          "Supply a nonempty value." if var.nonempty else "Set a value or review this question.")
                self.rows.append(filesystem.Item("environment", name, "missing", detail))
            elif not answered(var, progress.answers) and action in ("write", "generate"):
                self.proposed.append(name)
        self.rows.extend(self.fs.items)
        self.rows.extend(networks(active, bool({"*", "networks", "name"} & env.private_fields),
                                  inspect_engine=check_network))

    @property
    def issues(self):
        return [i for i in self.rows if i.status != OK]

    @property
    def status(self):
        if self.issues:
            if all(i.status == "unknown" for i in self.issues):
                return "unknown"
            return ("attention_required" if self.progress.complete else "incomplete" if self.progress.started
                    else "not_started")
        return "complete" if self.progress.complete else "verified"

    def report(self):
        return dict(status=self.status, outstanding=[i.report() for i in self.issues],
                    verified=[i.report() for i in self.rows if i.status == OK],
                    variables=list(self.env.variables), proposed=self.proposed, descendantsNotInspected=self.fs.skipped)

    def code(self):
        states = {i.status for i in self.issues}
        return (2 if "failed" in states else 1 if "invalid" in states else 3 if "unknown" in states else
                5 if states else 0)


def read_project(args):
    docs = [show.read_document(p) for p in args.paths]
    state = settings.resolve(docs, args)
    for problem in state.problems:
        if problem["result"] in ("invalid", "failed"):
            print("  " + settings.origin(problem) + " · " + problem["message"], file=sys.stderr)
            raise ValueError("Correct the stack configuration before setup.")
    if state.ambiguous:
        native.unavailable("Cannot determine setup declarations. Use explicit top-level metadata.")
    if not state.trusted:
        raise OSError("Unsafe stack inputs")
    env = environment.Environment(docs, state, args)
    return env, Progress(env.base)


def models(env):
    full = active = None
    issue = None
    try:
        command, inputs, _, _ = native.prepare(env.docs, env.args)
        if any(env.inputs.get(p) != raw for p, raw in inputs.items()):
            raise ValueError("Deployment inputs changed. Retry with stable inputs.")
        full, missing = native.render(env.base, command, ["*"], definitions=True)
        native.verify_paths(full, inputs, env.base)
        active, pending = native.render(env.base, command, env.args.profile) if env.args.profile or any(
            spec.get("profiles") or spec.get("env_file") for spec in full["services"].values()) else (full, False)
        if missing or pending:
            message = "Compose substituted empty values. Review optional deployment inputs."
            if message not in env.notes:
                env.notes.append(message)
    except native.Failure as error:
        issue = filesystem.Item("model", "Compose", error.result, str(error))
        if env.unavailable and error.result == "unknown" and str(error).startswith("Required deployment inputs"):
            issue.status = "missing"
    return full, active, issue


def inspect(env, progress, recursive, admin=None):
    with administrator(admin):
        full, active, issue = models(env)
    result = Inspection(env, progress, full, active, recursive=recursive, admin=admin)
    if issue:
        result.rows.append(issue)
    return result


def notices(env):
    if env.conflicts:
        yield "    ! Different shell inputs ignored · " + ", ".join(env.conflicts)
    for note in env.notes:
        yield "    ! " + note


def details(plan, summary=False, *, review=False):
    lines = []
    env = plan.env
    count = len(env.variables)
    if count:
        ready = sum(answered(v, plan.progress.answers) for v in env.variables.values())
        lines.append(f"\n  Environment · {ready} of {count} configured" + (f" · {len(plan.new)} new" if plan.new else ""))
    if review and not summary:
        for name, variable in env.variables.items():
            source = "deployment file" if variable.present else plan.progress.answers.get(name, "not set")
            lines.append(f"    {name:<18} {source}" + (" · secret" if variable.secret else ""))
    if plan.proposed:
        lines.append("    + Proposed deployment values · " + ", ".join(plan.proposed))
    lines.extend(notices(env))
    symbols = {"ready":"✓", "create":"+", "change":"~", "unknown":"?"}
    for group, title in LABELS.items():
        items = [i for i in plan.rows if i.group == group]
        if not items:
            continue
        if group != "environment":
            ready = sum(i.status == OK for i in items)
            lines.append(f"\n  {title}" + (f" · {ready} of {len(items)} verified" if summary else ""))
        for item in items:
            if summary and item.status == OK:
                continue
            line = f"    {symbols.get(item.status, '!')} {item.key}"
            obj = item.resource
            if obj and settings.MOUNT_REF.fullmatch(item.key):
                line += f" → {obj.path}"
            if obj and obj.link:
                line += f" → {obj.target}"
            if item.description:
                line += "  " + item.description.strip()
            if item.inherited_change:
                line += " · inherited attributes"
            if count := item.descendant_changes:
                line += f" · recursive ({count} descendant{'s' if count != 1 else ''})"
            if item.external and not item.recreate:
                line += " · external modification"
            if item.privileged:
                line += " · requires root"
            if review and not summary:
                section = "directories" if obj and obj.directory else "files" if obj else group
                provenance = {v["source"] for path,v in env.state.origins.items() if path[:2] == (section,item.key)}
                if provenance:
                    line += " · " + ", ".join(sorted(provenance))
            line = lint.safe(line)
            if not review and sys.stdout.isatty():
                line = textwrap.fill(line, width=max(30, shutil.get_terminal_size().columns-1),
                                     subsequent_indent="      ", break_on_hyphens=False, break_long_words=False,
                                     replace_whitespace=False)
            lines.append(line)
    if plan.fs.skipped:
        lines.append("  Descendant contents not inspected. Use full setup for recursive review.")
    if plan.issues:
        n = len(plan.issues)
        lines.append(f"\n  {n} item{'s' if n != 1 else ''} require{'s' if n == 1 else ''} attention.")
    return "\n".join(lines)


def display(plan, summary=False):
    print(details(plan,summary)+"\n")


def review_screen(plan):
    return lambda verbose: details(plan, not verbose, review=True).strip("\n")


def heading(env):
    return ("Docker Kit · Stack Setup\n\n  STACK · " + lint.safe(env.project or env.base.name)
            + " · " + lint.safe(str(env.base/localfiles.LOCAL)))


def guidance(plan):
    """Print commands only. Never call a lifecycle, image retrieval or build command."""
    env = plan.env
    if not plan.active:
        return
    services = plan.active["services"]
    if not services:
        print("  No active services. Review the selected Compose profiles.")
        return
    build = any(s.get("build") for s in services.values())
    images = [k for k, s in services.items() if s.get("image") and not s.get("build")]
    pull = [k for k in images if services[k].get("pull_policy") not in ("never", "build")]
    command = ["docker", "compose"]
    if env.args.paths != [env.base/"compose.yaml"] or env.conflicts:
        for path in env.args.paths:
            command.extend(["-f", os.path.relpath(path, env.base)])
    for profile in env.args.profile:
        command.extend(["--profile", profile])
    deployed = None
    try:
        deployed = bool(native.run(["container", "ls", "-aq", "--filter",
                                     "label=com.docker.compose.project="+plan.active["name"]], network=True)[0])
    except (native.Failure, OSError):
        pass
    if deployed is None:
        print("  ! Runtime inventory unavailable. Review pull and build suggestions against any existing deployment.")
    if env.conflicts:
        print("  ! Reconcile shell inputs before deploying. Compose can prefer them to .env.")
    print("  Suggested native commands" + (" · reconcile the existing deployment" if deployed else ""))
    if env.base != Path.cwd():
        print("    " + lint.safe(shlex.join(["cd", str(env.base)])))
    if pull and not deployed:
        targets = pull if pull != images else (["--ignore-buildable"] if build else [])
        print("    " + lint.safe(shlex.join(command + ["pull", *targets])))
    if build and not deployed:
        print("    " + lint.safe(shlex.join(command + ["build", "--pull"])))
    print("    " + lint.safe(shlex.join(command + ["up", "-d"])))


def suggest(var, values):
    action, value = var.suggested(values)
    if action == "keep":
        text = "Keep existing"
    elif action == "generate":
        text = "Generate " + var.spec["generate"]
    elif action == "default":
        text = "Compose defaults" if len(var.defaults) > 1 else "Compose default"
        if not var.secret and not var.private_default and len(var.defaults) == 1 and "$" not in var.defaults[0]:
            text += " · " + (var.defaults[0] or "empty")
    elif action in ("example", "write"):
        text = ("Example · " if action == "example" else "") + (
            "Use supplied default" if var.secret else value or "Empty")
    elif not var.required:
        action, text = "unset", "Leave unset"
    else:
        text = ""
    return action, value, text


def ask(var, progress, env):
    from terminal import question, menu, confirm, screen
    labels = [("ansiyellow","Required") if var.required else ("","Optional"),
              ("ansimagenta","Secret") if var.secret else ("","Plain text")]
    default, value, text = suggest(var, env.values)
    description = var.spec.get("description", "")
    if disclosure.references(description) & env.secrets:
        description = "Description contains a classified reference."
    if var.service_input:
        description += " Check this service’s own env_file before adding a deployment override."
    if var.present and var.empty and var.nonempty:
        description += " The current assignment is empty. Supply a nonempty value or defer."
    if var.present and var.secret:
        description += " A changed credential may also need rotation in the application."
    if var.present and not var.secret:
        description += " Current value · " + lint.excerpt(env.values[var.name].replace("$$", "$"))
    while True:
        with screen(heading(env)):
            action, typed = question(var.name, progress, labels, description.strip(), text,
                                     secret=var.secret, require_value=var.required)
        if action == "options":
            choices = []
            if "generate" in var.spec:
                choices.append(("generate", "Generate credential"))
            if not var.required:
                choices.append(("unset", "Leave unset"))
                if var.defaults:
                    choices.append(("default", "Inherit Compose defaults"))
            if not var.nonempty:
                choices.append(("empty", "Set explicitly empty"))
            choices.extend([("deferred", "Skip for now"), ("previous", "Previous question"),
                            ("review", "Review all questions"), ("exit", "Save and exit")])
            action = menu(var.name + " · " + progress, choices)
            if not action:
                continue
        if action == "accept":
            if typed:
                action, value = "write", typed
            else:
                action = default
        if action == "generate":
            value = environment.generate(var.spec["generate"])
        elif action == "empty":
            value = ""
        elif action in ("unset", "default"):
            value = None
        if var.present and action in ("generate","write","empty","default","unset") and not confirm(
                "Replace the existing .env assignment for " + var.name + "?"):
            continue
        return action, value


def configure(env, progress, *, automatic=False, revisit=False):
    """Answers commit immediately. Deferral never ends the remaining interview."""
    def pending(v):
        return not answered(v, progress.answers) or v.present and not progress.started

    def reconcile_services():
        if (env.service_requirements and not automatic) or env.needs_file:
            env.resolved_services(models(env)[1])

    reconcile_services()
    if automatic:
        for name, var in env.variables.items():
            if var.present and not var.missing:
                progress.answers.pop(name, None)  # --yes keeps even an interrupted review intact.
        # An accepted answer can activate another required expression or
        # supply an input for a later metadata default. Re-read through Compose.
        count = generated = 0
        for _ in range(16):
            writes = {}
            suggestions = {name: var.suggested(env.values) for name, var in env.variables.items()
                           if pending(var) and not var.present and name not in env.keys}
            proposed = {name for name, (action, _) in suggestions.items()
                        if action in ("generate", "write") or
                        action == "deferred" and "default" in env.variables[name].spec}
            for name, (action, value) in suggestions.items():
                var = env.variables[name]
                if disclosure.references(var.spec.get("default", "")) & proposed:
                    continue  # Never commit a fallback while its input is being supplied.
                if action == "generate":
                    writes[name] = environment.generate(var.spec["generate"])
                    generated += 1
                elif action == "write" and (value or not var.nonempty):
                    writes[name] = value
                elif action == "default":
                    progress.answers[name] = "default"
                elif (not var.required and name not in progress.answers and
                      action != "review" and "default" not in var.spec):
                    progress.answers[name] = "unset"
            if not writes:
                break
            env.save(writes)
            count += len(writes)
            for name in writes:
                progress.answers.pop(name, None)
        else:
            raise ValueError("Review deeply nested deployment defaults and resume setup.")
        if count:
            print(f"  Saved {count} missing deployment value{'s' if count != 1 else ''} · {generated} generated.")
        progress.save()
        return

    import terminal
    names = [v.name for v in env.variables.values() if pending(v)]
    if revisit:
        if not env.variables:
            print("  No configurable deployment variables.")
            return
        names = terminal.choose(list(env.variables))
        if names is None:
            raise terminal.Finished
    if not progress.started:
        for name in names:
            if env.variables[name].present:
                progress.answers[name] = "review"
    index = 0
    while index < len(names):
        name = names[index]
        if name not in env.variables:
            index += 1
            continue
        var = env.variables[name]
        action, value = ask(var, f"{index+1} of {len(names)}", env)
        if action == "exit":
            raise terminal.Finished
        if action == "previous":
            index = max(0, index-1)
            continue
        if action == "review":
            selection = terminal.choose(list(env.variables))
            if selection:
                names = selection
                index = 0
            continue
        previous = env.unavailable
        if action in ("write","generate","empty","example") or var.present and action in ("default","unset"):
            env.save({name:value})
            reconcile_services()
        if action in ("deferred","unset","default"):
            progress.answers[name] = "review" if action == "deferred" and var.present else action
        else:
            progress.answers.pop(name, None)
        progress.save()
        result = {"deferred":"deferred", "unset":"left unset", "default":"inherited",
                  "keep":"retained", "generate":"generated"}.get(action, "saved")
        print("  " + ("○" if action == "deferred" else "✓") + f" {name} · {result}")
        if not revisit:
            for v in env.variables.values():
                if v.name not in names and pending(v):
                    names.append(v.name)
                elif (v.missing and v.name not in previous and v.name not in names[index+1:]
                      and progress.answers.get(v.name) not in ("deferred", "review") and names.count(v.name) < 2):
                    names.append(v.name)
        index += 1


def reset(progress, automatic):
    if not automatic:
        from terminal import confirm
        if not confirm("Reset wizard progress? Keep .env, resources, settings and canary history."):
            print("  Nothing changed.")
            return
    progress.save(reset=True)
    print("  Setup progress reset. Deployment values, resources and canary history preserved.")


def maintenance(plan):
    from terminal import menu, screen
    options = []
    if plan.issues or plan.new:
        options.append(("resolve", "Resolve outstanding items" if plan.issues else "Review new questions"))
    if plan.env.variables:
        options.append(("configure", "Reconfigure environment"))
    if any(i.group in ("files", "directories") for i in plan.rows):
        options.append(("local", "Review filesystem and permissions"))
    if any(i.group == "storage" for i in plan.rows):
        options.append(("storage", "Review external storage"))
    options.extend([("full","Run full setup with recursive inspection"),
                    ("reset","Reset setup progress"), ("exit","Exit")])
    with screen(heading(plan.env)):
        return menu("Maintenance", options, 0 if plan.issues else len(options)-1, cancel="exit",
                    review=review_screen(plan))


def in_scope(item, scope):
    if scope == "local":
        return item.group in ("directories", "files")
    if scope == "storage":
        return item.group == "storage"
    return True


def approve(plan, scope):
    from terminal import Finished, menu, confirm, screen
    candidates = [i for i in plan.fs.items if in_scope(i, scope) and not i.privileged
                  and (i.actions or i.group == "accounts" and i.status == "create")]
    if not candidates:
        return []
    with screen(heading(plan.env)):
        action = menu("Preparation plan", [("apply","Apply planned changes"), ("review","Review individual changes"),
                                           ("exit","Save and exit")], cancel="exit", review=review_screen(plan))
    if action == "exit":
        raise Finished
    accepted = []
    for item in candidates:
        key = item.key
        if item.recreate and not confirm(f"Storage integrity warning · {key}. Investigated and safe to recreate canary?"):
            continue
        if item.group == "accounts" and not confirm(f"Create locked system identity {key} · {item.description}?"):
            continue
        if item.descendant_changes or item.inherited_change:
            prompt = "Apply recursive changes under" if item.descendant_changes else "Apply inherited attributes to"
            if not confirm(f"{prompt} {key} · {item.description.strip()}?"):
                continue
        if item.external and not confirm(f"Modify external storage at {item.resource.target}?"):
            continue
        if action == "review" and not confirm(f"Apply {key} · {item.description or item.status}?"):
            continue
        accepted.append(item)
    return accepted


def fingerprint(env, progress):
    digest = hashlib.sha256()
    for path, value in sorted({**env.inputs, progress.path:progress.raw}.items()):
        digest.update(os.fsencode(path) + b"\0")
        digest.update(hashlib.sha256(value).digest() if value is not None else bytes(32))
    return digest.digest()


def elevate(args, env, progress, scope):
    """Only the installed dispatcher can cross a privilege boundary. No plan is passed."""
    dispatcher = "/usr/local/bin/docker-kit"
    if Path(__file__).resolve().parent != Path("/usr/local/lib/docker-kit") or not Path("/usr/bin/sudo").is_file():
        print("  ! Use an installed docker-kit with sudo for privileged preparation.", file=sys.stderr)
        return 2
    command = ["/usr/bin/sudo"] + (["-n"] if args.yes else [])
    command += ["--", dispatcher, "setup", "--elevated", scope, str(args.paths[0])]
    for path in args.paths[1:]:
        command.extend(["--override", str(path)])
    for profile in args.profile:
        command.extend(["--profile", profile])
    if args.yes:
        command.append("--yes")
    # A fixed-size freshness check, never a credential, user command or serialized plan.
    sys.stdout.flush()
    result = subprocess.run(command, input=fingerprint(env, progress), check=False)
    if result.returncode not in (0, 3, 5, 130):
        print("  ! Privileged preparation incomplete. Check sudo access and the plan.", file=sys.stderr)
    return result.returncode


def administrator(admin):
    """During sudo re-entry read projects, invoke Compose and write state as their owner."""
    from contextlib import contextmanager

    @contextmanager
    def as_admin():
        if not admin:
            yield
            return
        uid, gid = admin
        saved = os.getgroups()
        try:
            os.setgroups([])
            os.setresgid(gid, gid, 0)
            os.setresuid(uid, uid, 0)
            yield
        finally:
            os.setresuid(0, 0, 0)
            os.setresgid(0, 0, 0)
            os.setgroups(saved)

    return as_admin()


def stable(plan, admin):
    with administrator(admin):
        env = plan.env
        if not native.trusted(env.base, directory=True) or filesystem.probe(env.base).identity != plan.fs.base_id:
            raise ValueError("The stack directory changed during setup.")
        for path, before in {**env.inputs, plan.progress.path:plan.progress.raw}.items():
            if before is None:
                if os.path.lexists(path):
                    raise ValueError("A deployment input appeared. Review the plan again.")
            elif (path.resolve() != path or path != config.HOST and not native.trusted(path)
                  or lint.read_source(path) != before):
                raise ValueError("A deployment input changed. Review the plan again.")


def execute(plan, selected, automatic, admin):
    for item in selected:
        while True:
            stable(plan, admin)
            try:
                plan.fs.apply(item, recreate=not automatic and item.recreate)
                print("  ✓ " + lint.safe(item.key))
                if item.resource and item.resource.canary:
                    filesystem.storage_identity([item.resource])
                    item.established = True
                    with administrator(admin):
                        plan.progress.remember([item])
                        plan.progress.save()
                break
            except (ValueError, OSError, subprocess.SubprocessError) as error:
                detail = "Cannot create the declared account." if isinstance(
                    error, subprocess.SubprocessError) else filesystem.describe(error)
                print("  ! " + lint.safe(item.key+" · "+detail), file=sys.stderr)
                if automatic:
                    break
                from terminal import menu, Finished
                result = menu("Preparation interrupted", [("retry","Reinspect and retry"), ("skip","Skip"),
                                                          ("exit","Save and exit")], default=1, cancel="skip")
                if result == "retry":
                    return False
                if result == "exit":
                    raise Finished
                break
    return True


def prepare(args, env, progress, scope, admin=None):
    automatic = args.yes
    recursive = not progress.complete or scope in ("full", "local", "storage")
    while True:
        plan = inspect(env, progress, recursive, admin)
        invalid = any(row.status == "invalid" for row in plan.rows)
        if invalid or automatic:
            display(plan)
        if invalid:
            return 1
        stable(plan, admin)
        with administrator(admin):
            progress.remember(plan.fs.items)
            progress.save()
        privileged = any(i.privileged and in_scope(i, scope) for i in plan.rows)
        if privileged and not automatic:
            from terminal import confirm, screen
            with screen(heading(env)):
                if confirm("Reinspect and prepare privileged resources using sudo?", review=review_screen(plan)):
                    return elevate(args, env, progress, scope)
        if automatic:
            # Finish safe local work even on hosts without noninteractive sudo.
            selected = [i for i in plan.fs.items if not i.privileged and i.status in ("change", "create")]
        else:
            selected = approve(plan, scope)
        if execute(plan, selected, automatic, admin):
            break
    stable(plan, admin)
    if privileged and automatic:
        return elevate(args, env, progress, scope)
    final = inspect(env, progress, recursive, admin)
    with administrator(admin):
        progress.remember(final.fs.items)
        if not final.issues and not progress.complete:
            progress.setup["completed_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        progress.save()
        if not automatic:
            print(heading(env)+"\n")
        if final.issues:
            display(final, summary=True)
            print("  Setup incomplete. Resolve outstanding items and run docker-kit setup again.")
        else:
            if not automatic:
                for note in notices(env):
                    print(note)
            print("  ✓ Setup complete")
            if final.active and final.active.get("services"):
                print("  ✓ Inspected deployment prerequisites satisfied\n")
            guidance(final)
    return final.code()


def arguments():
    elevated = None
    if sys.argv[1:2] == ["--elevated"]:
        if (os.geteuid() or not os.getenv("SUDO_UID") or
                Path(__file__).resolve() != Path("/usr/local/lib/docker-kit/setup.py")):
            raise PermissionError
        elevated = (int(os.environ["SUDO_UID"]), int(os.environ["SUDO_GID"]))
        if min(elevated) < 1:
            raise PermissionError
        scope = sys.argv[2]
        if scope not in ("full","resolve","local","storage","configure"):
            raise PermissionError
        del sys.argv[1:3]
    else:
        scope = "resolve"

    class Usage(argparse.ArgumentParser):
        def error(self, message):
            self.exit(2, "docker-kit setup: Invalid arguments. See docker-kit setup --help.\n")

    parser = Usage(prog="docker-kit setup", allow_abbrev=False,
        description="Prepare one trusted stack. Never pull, build, deploy or start services.")
    parser.add_argument("file", nargs="?", default=".", metavar="STACK|PATH")
    parser.add_argument("--override", action="append", default=[], help="Ordered Compose override (repeatable)")
    parser.add_argument("--profile", action="append", default=[], help="Select a Compose profile (repeatable)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Inspect and plan only, without elevation")
    mode.add_argument("--reconfigure", action="store_true", help="Review selected deployment questions")
    mode.add_argument("--reset", action="store_true", help="Reset wizard progress and keep resources and canary history")
    parser.add_argument("--yes", action="store_true",
                        help="Authorize declared changes, including accounts, permissions and external storage")
    parser.set_defaults(stage="source", host=False, env_file=None)
    args = parser.parse_args()
    if (args.yes and (args.check or args.reconfigure) or len(args.override) > 8 or
            any(not re.fullmatch("[A-Za-z0-9][A-Za-z0-9_.-]*|[*]", p) for p in args.profile)):
        parser.error("Invalid setup options.")
    args.format = "json" if args.yes or args.check else "text"
    return args, elevated, scope


def run():
    args, admin, scope = arguments()
    if admin:
        expected = sys.stdin.buffer.read(32)
        if not args.yes:
            with open("/dev/tty") as tty:
                os.dup2(tty.fileno(), 0)
    if not args.check and not args.yes:
        if not all(s.isatty() for s in (sys.stdin, sys.stdout, sys.stderr)):
            print("docker-kit setup needs a terminal. Use --check to inspect or --yes to authorize.", file=sys.stderr)
            return 2
        try:
            import terminal
        except ImportError:
            print("Install python3-prompt-toolkit or run docker-kit doctor --repair.", file=sys.stderr)
            return 2
    with administrator(admin):
        _, path = projects.select(args)
        if native.incomplete(path.parent):
            print("Incomplete restoration. Inspect .docker-kit/restore-incomplete.json before setup.", file=sys.stderr)
            return 5
        if not projects.present(path):
            print("No Compose file here. Use docker-kit setup STACK|PATH.", file=sys.stderr)
            return 2
        extra = [Path(x).absolute() for x in args.override]
        if not extra and path.name in native.BASES:
            override = projects.choose(path.parent, args, native.OVERRIDES)
            if override:
                extra.append(override)
        args.paths = [path, *extra]
        if len(set(args.paths)) != len(args.paths) or any(not p.as_posix().isprintable() for p in args.paths):
            raise ValueError("Use distinct, readable Compose paths.")
        args.file = str(path)
        if not args.check and not admin:
            lock = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.reset and not admin:
            if not native.trusted(path.parent, directory=True) or path.parent.resolve() != path.parent:
                raise OSError
            reset(Progress(path.parent), args.yes)
            return 0
        env, progress = read_project(args)
        if admin:
            if fingerprint(env, progress) != expected:
                raise ValueError("The deployment changed across privilege elevation. Reinspect locally.")
        else:
            if args.check or args.yes:
                print(heading(env))
            if args.check:
                plan = inspect(env, progress, not progress.complete)
                display(plan)
                if not plan.issues:
                    print("  ✓ All inspected setup requirements satisfied.")
                return plan.code()
            if progress.complete and not (args.yes or args.reconfigure):
                scope = maintenance(inspect(env, progress, False))
                if scope == "exit":
                    return 0
                if scope == "reset":
                    reset(progress, False)
                    return 0
            if scope not in ("local", "storage"):
                configure(env, progress, automatic=args.yes, revisit=args.reconfigure or scope in ("full","configure"))
                env.ensure_file()
    return prepare(args, env, progress, scope, admin)


def main():
    try:
        return run()
    except (KeyboardInterrupt, EOFError):
        print("\n  Setup interrupted. Accepted answers are saved. Run docker-kit setup to resume.")
        return 130
    except native.Failure as error:
        print("docker-kit setup: " + str(error), file=sys.stderr)
        return {"unknown":3, "invalid":1}.get(error.result, 2)
    except (ValueError, show.Invalid) as error:
        print("docker-kit setup: " + lint.safe(str(error)), file=sys.stderr)
        return 1
    except (OSError, lint.Limit):
        print("docker-kit setup: Cannot inspect or save inputs. Check locks, ownership and permissions.",
              file=sys.stderr)
        return 2
    except Exception as error:
        if "terminal" in sys.modules and isinstance(error, sys.modules["terminal"].Finished):
            print("  Accepted answers saved. Run docker-kit setup to resume.")
            return 0
        print("docker-kit setup: Inspection failed. Review inputs and dependencies.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
