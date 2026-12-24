# File:        lib/backup_setup.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Review backup enrollment, repository ownership and operator-managed cron jobs.
# SPDX-License-Identifier: 0BSD
"""Interactive only. Propose sparse settings, confirm storage separately and recheck before saving."""
from contextlib import redirect_stderr, redirect_stdout
import copy
import difflib
import io
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import subprocess
import sys
from types import SimpleNamespace

import backup_policy as policy
import backup_run as run
import backup_status as status
import backup_schedule as schedule
import config
import distribution
import localfiles
import receiver as fs
from receiver import require
import repository as repo
import settings
import storage
from stack_archive import Inventory, estimate

JOBS = (("Backup", "02:00", "*", "docker-backup --all"),
        ("Prune and GC", "06:00", "*", "docker-backup prune --gc"),
        ("Verification on Sunday", "09:00", "0", "docker-backup verify --older-than 30d"))
DEST = policy.DEST
BACKUP = ("backup",)


def field(name):
    if re.fullmatch(r"[a-z_][a-z0-9_-]*", name) and name not in ("true","false","null","yes","no","on","off"):
        return name
    return settings.describe(name)


def replace(raw, path, value):
    """One reviewed scalar or list, never regenerate the surrounding document."""
    root = settings.document(raw, "settings")
    text = raw.decode()
    error = "Cannot safely edit this mapping. Use a two-space block mapping or edit it manually."
    require(not re.search(r"[\r\ufeff\x85\u2028\u2029]|^(?:---|\.\.\.|%)",text,re.M),error)
    node = root
    depth = 0
    while node and depth < len(path):
        require(node.mapping and not node.opaque and not node.event.anchor, error)
        fields = node.fields()
        require("inherit" not in fields or fields["inherit"].mapping, error)
        if path[depth] not in fields:
            break
        node = fields[path[depth]]
        depth += 1
    description = settings.describe(value)
    if depth == len(path):
        start, end = node.event.start_mark, node.end
        if start.line != end.line:
            require(getattr(node.event, "flow_style", True) is False and not node.mapping and
                    all(n.value and not n.opaque for n in node.children), error)
            end = node.children[-1].end
            require("#" not in text[start.index:end.index],error)
        return (text[:start.index] + description + text[end.index:]).encode()
    if node and node.event.flow_style:
        require(node.event.start_mark.line == node.end.line,error)
        for name in reversed(path[depth+1:]):
            description = "{"+field(name)+": "+description+"}"
        pos = node.end.index-1
        require(text[pos] == "}" and not text[:pos].rstrip().endswith(","),error)
        return (text[:pos]+(", " if node.children else "")+field(path[depth])+": "+description+text[pos:]).encode()
    lines = text.splitlines(True)
    at = len(lines)
    if node:
        require(node.event.start_mark.column == depth*2 and node.last_line() is not None,error)
        at = node.last_line()+1
    if at and not lines[at-1].endswith("\n"):
        lines[at-1] += "\n"
    for n, name in enumerate(path[depth:], depth):
        lines.insert(at,"  "*n+field(name)+":"+(" "+description if n+1 == len(path) else "")+"\n")
        at += 1
    return "".join(lines).encode()


def value_at(values, path):
    for key in path:
        if key not in values:
            return None
        values = values[key]
    return values


def heading(path, stack=None):
    scope = "STACK · "+stack.base.name if stack else "SYSTEM · "+status.safe(repo.SYSTEM)
    return f"Docker Kit · Backup Setup\n\n  {scope} · {status.safe(path)}"


def question(title, default="", description="", *, progress=""):
    action, text = ui.question(title, progress, [], description, str(default), selection=True)
    if action != "accept":
        raise ui.Finished
    value = text or str(default)
    require(value.isprintable() and len(value) <= 4096, "Use one printable value.")
    return value


def form(fields, start=0):
    """Retain edited defaults across Tab and Shift+Tab. Escape abandons this group."""
    answers = {}
    i = 0
    while i < len(fields):
        key, default, hint = fields[i]
        current = answers.get(key, default)
        title = key.replace("_"," ").capitalize()
        action, value = ui.question(title, f"{start+i+1} of {start+len(fields)}", [], hint, str(current))
        if action == "previous":
            i = max(0, i-1)
        elif action == "options":
            raise ui.Finished
        else:
            value = value or str(current)
            require(value.isprintable() and len(value) <= 4096, "Use one printable value.")
            answers[key] = value
            i += 1
    return answers


def yes(title, default=False, **kwargs):
    value = ui.menu(title, [(True,"Yes"),(False,"No")], default=int(not default), **kwargs)
    if value is None:
        raise ui.Finished
    return value


def minute(choice):
    match = re.fullmatch(r"([01]?[0-9]|2[0-3]):([0-5][0-9])",choice)
    if not match:
        raise ValueError("Use local 24-hour times such as 02:30.")
    return int(match[1]),int(match[2])


def cron_text(times):
    lines = [
        "# Docker Kit · automatic backups and maintenance",
        "# Edit here to change the schedule. Docker Kit reads these jobs directly.",
        "# Host-local time. Overlapping jobs can fail on a lock. No automatic retries.",
        "# Minute (0-59)  hour (0-23)  day (1-31)  month (1-12)  weekday (0-7, Sunday 0/7)  user  command",
        "SHELL=/bin/bash", "PATH=/usr/local/bin:/usr/local/sbin:/usr/bin:/usr/sbin:/bin"]
    for (job, default, day, cmd), choice in zip(JOBS, times, strict=True):
        hour, mins = minute(choice or default)
        lines.extend(["", "# "+job, ("" if choice else "# ")+f"{mins} {hour} * * {day} root {cmd}"])
    lines.extend(["", "# Examples · adjust times and selection before enabling",
                  "# 15 */6 * * * root docker-backup --tag critical",
                  "# 0 3 * * 0 root docker-backup nextcloud",""])
    return "\n".join(lines).encode()


def preserve(raw):
    target = Path("/var/backups/docker-kit")
    with fs.folder(target, secure=True, create=True) as (fd, _):
        name = "docker-kit-backup."+secrets.token_hex(12)
        file = os.open(name,os.O_CREAT | os.O_EXCL | os.O_WRONLY,0o600,dir_fd=fd)
        with os.fdopen(file,"wb") as out:
            out.write(raw)
            out.flush()
            os.fsync(file)
        os.fsync(fd)
    print(f"  Previous copy · {target/name}")


def cron():
    with ui.screen(heading(schedule.CRON)):
        schedule_jobs()


def schedule_review(raw, text):
    """Keep the actual file or the replacement diff visible below the recognized jobs."""
    jobs, notes = schedule.parse(raw, Path(config.load()["stack_root"]), original=True)
    if not jobs and not notes:
        return text
    lines = ["  Recognized jobs · host-local time"]
    for job in jobs.values():
        lines.append(f"    {schedule.caption(job)} · {schedule.describe(job['selection'],human=True)}")
    lines.extend("    ! "+note for note in notes)
    return "\n".join(lines)+"\n\n"+text


def schedule_jobs():
    path = schedule.CRON
    before = localfiles.read(path)
    identity = path.lstat() if before is not None else None
    if not shutil.which("cron"):
        if yes("Install Debian cron via APT? This may start the service.",review="  Debian cron is unavailable."):
            subprocess.run(["/usr/bin/apt-get","install","--no-remove","-y","cron"],timeout=600,
                           check=True,stdin=subprocess.DEVNULL)
        else:
            status.warn("Jobs will not run without a compatible cron service.")
    options = ([("keep","Keep existing file"),("view","View existing file"),("generate","Generate replacement"),
                ("examples","Commented examples only")] if identity else
               [("generate","Select jobs and times"),("examples","Commented examples only"),("keep","Skip")])
    while True:
        choice = ui.menu("Cron scheduling · host-local time", options)
        if choice in (None,"keep"):
            return
        if choice == "view":
            ui.menu("Current schedule",[(None,"Back")],review=schedule_review(before,before.decode()))
            continue
        times = []
        total = len(JOBS)
        n = 0
        for name, default, day, _ in JOBS:
            if choice != "generate":
                times.append(None)
                continue
            n += 1
            rule = ("Daily" if day == "*" else "Sunday")+" at "+default+" by default."
            if not yes("Enable "+name.lower()+"?", True, progress=f"{n} of {total}",review="  "+rule):
                times.append(None)
                continue
            total += 1
            n += 1
            times.append(question(name,default,"Host-local time · HH:MM",progress=f"{n} of {total}"))
        new = cron_text(times)
        if new == before:
            print("  Schedule unchanged.")
            return
        enabled = [minute(t) for t in times if t]
        if len(set(enabled)) < len(enabled) and not yes("Keep overlapping start times?",review=(
                "  ! Enabled jobs coincide. One can fail on a lock without a retry.")):
            continue
        def visible(raw):
            # Make a missing final LF and non-Unix endings visible, even when
            # every printable character in the two schedules is identical.
            return [status.safe(line.removesuffix("\n").replace("\r",r"\r"))+
                    ("" if line.endswith("\n") else " [missing final LF]")
                    for line in raw.decode().splitlines(keepends=True)]
        diff = "\n".join(difflib.unified_diff(visible(before or b""),visible(new),
                                             fromfile=str(path),tofile="proposed",lineterm=""))
        if yes("Replace the current cron file?" if identity else "Write this cron file?",
               review=schedule_review(new,diff)):
            if before is not None:
                preserve(before)
            localfiles.system(path,new,before,identity)
            print(f"  Saved {path}")
        return


def origin(state, path):
    entry = state.winner(path)
    source = entry["source"]
    if entry.get("inherit"):
        source += " → "+entry["inherit"]
    return source + (f":{entry['line']}" if entry.get("line") else "")


def reserve(value):
    return value if value.endswith("%") or value == "0" else status.size(policy.size(value))


def separate_locations(pending):
    """Each initialization must leave every other reviewed parent intact."""
    locations = []
    for dest, before in pending:
        path = Path(dest.path)
        if not before["exists"]:
            parent = Path(before["directory"])
            path = parent/path.relative_to(parent).parts[0]
        location = repo.projected(path,before)
        for host,other in locations:
            require(host != dest.host or not repo.overlap(location,other),
                    "Use separate destination directories. Create any shared parent first or save one at a time.")
        locations.append((dest.host,location))


def location_summary(facts):
    return f"{facts['fs']} · {status.size(facts['available'])} free of {status.size(facts['total'])}"


def capacity_summary(stack, layout, delta, added):
    """Run the normal read-only planning steps once. Keep partial results for review."""
    lines = []
    details = []
    limit = policy.size(stack.policy["max_size"])
    stack.check()
    layout.check()
    inventory = Inventory(layout,collect=False)
    if delta or added:
        # Forecast the local settings bytes and any new control directory after saving.
        inventory.size += delta
        inventory.groups[".docker-kit"] += delta
        inventory.estimate = estimate(inventory.size,inventory.count+added)
    lines.extend([f"Included data   {status.size(inventory.size)}",
                  f"Maximum size    {status.size(limit)}"+(" · exceeds limit" if inventory.size > limit else ""),
                  f"Stack archive   {status.size(inventory.estimate)} estimated"])
    details.extend(f"{status.size(amount):>12}  ./{name}" for name,amount in inventory.contributors())
    notes = io.StringIO()
    attempt = status.Attempt("backup", True, stack.base.name)
    args = SimpleNamespace(target=None,dry_run=True)
    with redirect_stdout(io.StringIO()), redirect_stderr(notes):
        try:
            batch = distribution.Distribution(stack,args,attempt)
            batch.preflight(layout)
            deployment = run.Deployment(stack,attempt.warn)
            layout.check()
            require(deployment.layout.proof == layout.proof and deployment.layout.records == layout.records,
                    "Storage changed. Reopen setup before estimating.")
            batch.plan_images(deployment)
            ids = sorted(batch.evidence)
            lines.append(f"Image IDs       {len(ids)}"+(" · historical" if ids and not batch.current else ""))
            details.extend(ids)
            batch.capacity(inventory,before_images=True,report=lambda text: lines.append(text.strip()))
        except (OSError, ValueError, run.native.Failure, subprocess.TimeoutExpired) as error:
            lines.append("! Partial estimate · "+status.error(error)[1])
        stack.check()
        layout.check()
    lines.extend("! "+s for s in notes.getvalue().splitlines())
    return lines, details


class Wizard:
    def __init__(self, stack=None):
        self.stack = stack
        self.path = stack.base/localfiles.LOCAL if stack else config.HOST
        self.before = localfiles.read(self.path)
        self.identity = self.path.lstat() if self.before is not None else None
        self.raw = self.before or b""
        self.original = self.state = stack.state if stack else run.host()
        self.changes = {}
        self.pending = {}
        self.layout = None
        self.estimate = None
        self.previous = {}
        self.notes = []
        if stack:
            require(self.before == self.state.inputs[self.path], "Stack settings changed. Review again.")
            if self.state.winner(BACKUP+("enabled",))["source"] != "local" and not self.prefs["enabled"]:
                self.edit({BACKUP+("enabled",):True})
            self.model, _ = stack.models()
            self.scan()
            try:
                self.previous = status.read_result(status.path("backup",stack.base.name,None)) or {}
            except (OSError, ValueError):
                self.notes.append("Previous local backup evidence unavailable.")

    @property
    def prefs(self):
        return self.state.values["backup"]

    def edit(self, fields):
        changes = self.changes.copy()
        for key, value in fields.items():
            if value_at(self.original.values,key) == value:
                changes.pop(key,None)
            else:
                changes[key] = value
        if changes == self.changes:
            return
        raw = self.before or b""
        for key, value in changes.items():
            raw = replace(raw, key if self.stack else ("defaults",*key), value)
        if self.stack:
            proposed = settings.resolve(self.stack.docs,self.stack.args,replacement=raw)
        else:
            root = settings.document(raw,str(self.path))
            proposed = settings.Settings()
            if root and "defaults" in root.fields():
                proposed.apply("host",str(self.path),root.fields()["defaults"])
            proposed.validate()
        if not proposed.valid or proposed.ambiguous:
            raise ValueError("Review proposed settings. "+next((p["message"] for p in proposed.problems
                               if p["result"] not in ("deviation","info")), "Use simple YAML mappings."))
        expected = copy.deepcopy(self.original.values)
        for key,value in changes.items():
            part = expected
            for name in key[:-1]:
                part = part.setdefault(name,{})
            part[key[-1]] = value
        require(proposed.values == expected, "The proposed change affects unrelated settings. Review manually.")
        if self.stack and any(path[0] in policy.SCOPE for path in fields):
            # Never display or persist a proposed resource policy for a different layout.
            storage.Layout(self.stack.base, self.model, proposed)
        if self.raw != raw:
            self.estimate = None
        self.state, self.raw, self.changes = proposed, raw, changes

    def scan(self):
        layout = storage.Layout(self.stack.base,self.model,self.state)
        updates = {}
        for path in sorted(layout.review):
            if any(parent in layout.links for parent in path.parents):
                # Preparation never follows a parent link. Preserve the observed
                # boundary without proposing a shared declaration through it.
                continue
            item = layout.records[path]
            if item["type"] == "symlink" and not path.exists():
                self.notes.append(f"Broken external link {path} will remain a link. Review it independently.")
                continue
            if item["type"] == "symlink" and path.resolve().is_relative_to(self.stack.base):
                continue
            updates.update(self.resource(layout,path,item["backup"]))
        if not updates:
            self.layout = layout
            return
        try:
            # Validate ordinary policies together. Isolate conflicting aliases
            # only when a combined proposal cannot be represented.
            self.edit(updates)
        except (ValueError, OSError):
            for key,value in updates.items():
                try:
                    self.edit({key:value})
                except (ValueError, OSError):
                    self.notes.append(f"Cannot safely adopt {key[1]}. Review it in the stack settings.")
        self.layout = storage.Layout(self.stack.base,self.model,self.state)

    def resource(self, layout, path, choice):
        item = layout.records[path]
        declared = layout.declared.get(path)
        group = "directories" if path.is_dir() else "files"
        key = (group,declared.key if declared else storage.relative(path,layout.base))
        spec = value_at(self.state.values,key) or {}
        fields = {(*key,"backup"):choice}
        if choice != "contents":
            return fields
        if item["type"] == "symlink" and not spec.get("symlink"):
            require("$" not in item["target"],"Declare a literal link containing dollar signs manually.")
            fields[(*key,"symlink")] = item["target"]
        if not spec.get("require_mount"):
            if item["type"] == "mountpoint":
                fields[(*key,"require_mount")] = True
            else:
                actual = path.resolve(strict=True)
                mid = storage.snapshot(actual,layout.table)[1]
                mount = layout.table[mid]["point"]
                if mount != "/":
                    fields[(*key,"require_mount")] = mount
        return fields

    def proposed(self):
        candidate = copy.copy(self.stack)
        candidate.inputs = dict(self.stack.inputs)
        candidate.state, candidate.policy = self.state, self.prefs
        return candidate

    def calculate(self):
        self.estimate = None
        added = 0
        if self.changes and self.before is None:
            added = 1 + int(not self.path.parent.exists())
        self.estimate = capacity_summary(self.proposed(), self.layout,
                                         len(self.raw)-len(self.before or b""), added)

    def estimate_screen(self, verbose):
        lines = ["  Size estimate · proposed configuration"]
        lines.extend("    "+line for line in self.estimate[0])
        if verbose:
            lines.append("    Largest contributors and image references")
            lines.extend("      "+line for line in self.estimate[1])
        return "\n".join(lines)

    def storage_lines(self, verbose):
        layout = self.layout
        lines = []
        for path, record in sorted(layout.records.items()):
            if record["type"] == "contents" and not verbose:
                continue
            label = storage.relative(path,layout.base)
            where = record.get("target",record.get("source"))
            if where and str(path) != where:
                label += " → "+where
            action = {"symlink":"link only", "mountpoint":"empty mountpoint",
                      "contents":"include contents"}[record["backup"]]
            lines.append(f"    {label} · {action if not record.get('omitted') else 'canary omitted'}")
            if any(parent in layout.links for parent in path.parents):
                lines.append("      Under a symlink · review manually")
            if verbose:
                obj = layout.declared.get(path)
                if obj:
                    key = "directories" if obj.directory else "files"
                    if "backup" in obj.spec:
                        lines.append("      Policy · "+origin(self.state,(key,obj.key,"backup")))
                if record.get("services"):
                    lines.append("      Services · "+", ".join(record["services"]))
                if record.get("require_mount"):
                    lines.append("      Required mount · "+str(record["require_mount"]))
                if record.get("canary"):
                    lines.append("      Canary · "+record["canary"])
        for source in sorted(layout.excluded):
            lines.append(f"    {source} · external bind excluded · recover separately")
        if verbose:
            for path, services in sorted(layout.uses.items()):
                label = storage.relative(path,layout.base) if path.is_relative_to(layout.base) else str(path)
                lines.append(f"    Bind · {label} · " + ", ".join(sorted(services)))
        return lines or ["    Ordinary stack files · no special boundaries detected"]

    def change_lines(self):
        lines = []
        for key,value in self.changes.items():
            old = value_at(self.original.values,key)
            before = settings.describe(old)+" → " if old is not None else ""
            label = " → ".join(key) if key[0] in policy.SCOPE else ".".join(key)
            lines.append(f"    {'~' if before else '+'} {label}  {before}{settings.describe(value)}")
        return lines

    def show(self, verbose=False):
        """All facts are captured before opening the screen. A repaint must not probe SSH or disk."""
        prefs = self.prefs
        lines = []

        def source(path):
            return " · "+origin(self.state,path) if verbose else ""

        def section(title):
            if lines:
                lines.append("")
            lines.append("  "+title)

        def setting(name,value,path):
            lines.append(f"    {name:<15} {value}"+source(path))

        def destinations():
            section("Destinations")
            try:
                selected = policy.targets(prefs)
            except ValueError:
                selected = {}
                lines.append("    ! No valid selection. Check targets and defaults.")
            for name,spec in prefs["destinations"].items():
                flags = " · default" if spec.get("default") else ""
                if name not in selected:
                    flags += " · not selected"
                if verbose:
                    setting(name,spec["path"],(*DEST,name,"path"))
                    if spec.get("ssh"):
                        setting("  SSH",spec["ssh"],(*DEST,name,"ssh"))
                    setting("  Default","Yes" if spec.get("default") else "No",(*DEST,name,"default"))
                    lines.append("      Selected" if name in selected else "      Not selected")
                else:
                    setting(name,repo.label(spec)+flags,(*DEST,name,"path"))
                if name in self.pending:
                    _, facts = self.pending[name]
                    lines.append("      "+location_summary(facts))
                    if not facts["marker"]:
                        lines.append("      Pending initialization" if facts["contents"] in ("missing","empty")
                                     else "      Adoption needs explicit confirmation")
                if verbose:
                    setting("  Reserve",reserve(spec.get("min_free_space",policy.RESERVE)),(*DEST,name,"min_free_space"))
                    if spec.get("require_mount"):
                        setting("  Mount",spec["require_mount"],(*DEST,name,"require_mount"))

        if not self.stack:
            destinations()
        section("Backup settings" if self.stack else "Backup defaults")
        setting("Enrollment","Enabled" if prefs["enabled"] else "Disabled",("backup","enabled"))
        setting("Mode",prefs["mode"].capitalize(),("backup","mode"))
        setting("Maximum size",status.size(policy.size(prefs["max_size"])),("backup","max_size"))
        setting("Targets",", ".join(prefs["targets"]) if prefs["targets"] != ["default"]
                else "Default destinations",("backup","targets"))
        setting("Tags",", ".join(prefs["tags"]) or "None",("backup","tags"))
        if self.previous.get("last_size") is not None:
            amount = self.previous["last_size"]
            extra = " · exceeds limit" if amount > policy.size(prefs["max_size"]) else ""
            lines.append(f"    Prior data      {status.size(amount)}{extra}")
        if self.stack:
            destinations()
            section("Storage")
            lines.extend(self.storage_lines(verbose))
        if self.estimate:
            lines.extend(["",self.estimate_screen(verbose)])
        section("Retention")
        if verbose:
            for key,value in prefs["retention"].items():
                setting(key[5:].capitalize(),value,("backup","retention",key))
            section("Staging and compression")
            for group in ("staging","compression"):
                for key,value in prefs[group].items():
                    setting(key.replace("_"," ").capitalize(),value,("backup",group,key))
            section("Monitoring")
            setting("Start grace",self.state.values["monitor"]["backup"]["grace_period"],("monitor","backup","grace_period"))
        else:
            rules = [f"{key[5:].capitalize()} {v}" for key,v in prefs["retention"].items() if v]
            lines.append("    "+(" · ".join(rules) or "Disabled"))
        if self.changes:
            section("Proposed changes")
            lines.extend(self.change_lines())
        if self.notes:
            lines.extend("    ! "+note for note in self.notes)
        return "\n".join(lines)

    def destination(self):
        existing = list(self.prefs["destinations"])
        name = ui.menu("Destination",[(key, key) for key in existing]+[("+","Add destination")]) if existing else "+"
        if name is None:
            return
        if name == "+":
            name = question("Destination name","primary" if not existing else "archive",
                            "Use a short lowercase name for --target.",progress="1 of 3")
            if (not policy.NAME.fullmatch(name) or len(name)>128 or name in ("all","default") or name in existing):
                raise ValueError("Use a new lowercase kebab-case name other than all or default.")
        current = self.prefs["destinations"].get(name,{})
        spec = dict(current)
        remote = bool(spec.get("ssh"))
        if not current:
            kind = ui.menu("Storage type", [("fs","Filesystem or mounted share"),("ssh","SSH")],progress="2 of 3")
            if not kind:
                return
            remote = kind == "ssh"
        total = (1 if current else 3) + int(remote)
        if remote:
            spec["ssh"] = question("SSH destination",spec.get("ssh",""),
                                   "Use a trusted noninteractive SSH alias or user@host.",
                                   progress=f"{total-1} of {total}")
        spec["path"] = question("Destination path",current.get("path","/srv/backups/"+repo.SYSTEM),
                                "Use a dedicated directory for this host.\nDocker Kit will use the exact path provided.",
                                progress=f"{total} of {total}")
        safe_location(spec, self.stack)
        incoming = repo.Repository(spec)
        before = incoming.describe()
        if self.layout and not incoming.host:
            self.layout.separate(incoming.info)
        require(before["writable"], "Check write permissions and mount availability before setup.")
        if before["marker"]:
            incoming.owned(before)
        mount = before["mount"]
        info = f"  {incoming.label}\n    {location_summary(before)} · {before['contents']}"
        if mount != "/" and not spec.get("require_mount"):
            if before["fs"] in ("cifs","smb3","nfs","nfs4") or "fuse" in before["fs"]:
                info += "\n    ! Network storage. Requiring the exact mount is strongly recommended."
            if yes("Require the containing mount "+mount+"?", True,review=info):
                spec["require_mount"] = mount
        if spec.get("require_mount"):
            info += "\n    Required mount · "+str(spec["require_mount"])
        value = question("Minimum free space",current.get("min_free_space",policy.RESERVE),
                         location_summary(before)+"\nReserve per filesystem · 2G, 5% or 0.",progress="1 of 2")
        policy.reserve(value,100)
        if "min_free_space" in spec or value != policy.RESERVE:
            spec["min_free_space"] = value
        participate = yes("Include by default?",current.get("default",not current),progress="2 of 2",review=info)
        if participate or current.get("default"):
            spec["default"] = participate
        pending = {**self.pending,name:(repo.Repository(spec),before)}
        separate_locations(pending.values())
        self.edit({(*DEST,name,k):v for k,v in spec.items()})
        self.pending = pending
        self.estimate = None

    def preferences(self, key):
        if key == "monitor":
            section = ("monitor","backup")
        else:
            section = (*BACKUP,key)
        values = value_at(self.state.values,section)
        hints = {"threads":"auto or a positive thread count", "nice":"Compression only · 0 to 19",
                 "level":"pigz level · 1 to 9", "path":"Absolute local staging directory",
                 "min_free_space":"Reserve · 2G, 5% or 0"}
        options = [(name,val,hints.get(name,"0 disables this rule." if key=="retention" else
                   "Allowed delay after a scheduled start · 5m by default, 0 for no grace.")) for name,val in values.items() if name != "require_mount"]
        changes = {}
        for name,value in form(options).items():
            if key in ("retention","compression") and value != "auto":
                value = int(value) if re.fullmatch(r"[0-9]{1,10}",value) else value
            changes[(*section,name)] = value
        if key == "staging":
            spec = {**values, **{k[-1]:v for k,v in changes.items()}}
            facts = repo.Stage(spec).before
            if facts["mount"] != "/" and not spec.get("require_mount") and yes("Require "+facts["mount"]+"?",True):
                changes[(*section,"require_mount")] = facts["mount"]
        self.edit(changes)

    def behavior(self):
        prefs = self.prefs
        if self.stack:
            enabled = yes("Enroll in automatic backup selection?",prefs["enabled"],progress="1 of 5")
        else:
            enabled = yes("Enable by default for every stack? Per-stack enrollment is safer.",
                          prefs["enabled"],progress="1 of 5")
        mode = ui.menu("Capture mode", [("cold","Cold · stop and safely recover"),("hot","Hot · no application consistency")],
                       default=int(prefs["mode"]=="hot"),progress="2 of 5")
        if not mode:
            return
        answers = form([("max_size",prefs["max_size"],"Uncompressed file data per stack · e.g. 5G"),
                        ("targets",", ".join(prefs["targets"]),"Comma-separated names, default or all"),
                        ("tags",", ".join(prefs["tags"]) or "-","Comma-separated tags or - for none")], start=2)
        for key in ("tags","targets"):
            answers[key] = [] if answers[key]=="-" else [v.strip() for v in answers[key].split(",")]
        self.edit({(*BACKUP,k):v for k,v in dict(answers, enabled=enabled, mode=mode).items()})

    def resources(self):
        paths = [(p,storage.relative(p,self.stack.base)+" · "+v["backup"]) for p,v in self.layout.records.items()
                 if v["type"] != "contents" and not any(parent in self.layout.links for parent in p.parents)]
        if not paths:
            ui.menu("Storage",[(None,"Back")],review=lambda v: "\n".join(self.storage_lines(v)))
            return
        path = ui.menu("External resource",paths,review=lambda v: "\n".join(self.storage_lines(v)))
        if not path:
            return
        item = self.layout.records[path]
        label = "symlink · preserve the link text" if item["type"] == "symlink" else "mountpoint · retain its empty location"
        info = "  "+storage.relative(path,self.stack.base)+" · "+item.get("target",item.get("source",""))
        choice = ui.menu("Archive scope",[(item["type"],label.capitalize()+" only"),
                         ("contents","Contents · archive the whole dataset, including unused descendants")],
                         default=int(item["backup"]=="contents"),review=info)
        if not choice:
            return
        if choice == "contents" and not yes("Archive the entire target including unrequested descendants?",review=info):
            return
        self.layout.check()
        fields = self.resource(self.layout,path,choice)
        extra = [f"    {' → '.join(k)}  {settings.describe(v)}" for k,v in fields.items() if k[-1] != "backup"]
        if extra and not yes("Also declare these shared storage requirements?", review=(
                "  Pin the target or required mount before including its data.\n"
                "  These settings also apply to stack setup and storage checks.\n"+"\n".join(extra))):
            return
        self.layout.check()
        prior = self.state, self.raw, self.changes, self.layout, self.estimate
        try:
            self.edit(fields)
            self.scan()
        except Exception:
            self.state, self.raw, self.changes, self.layout, self.estimate = prior
            raise

    def save(self):
        def recheck():
            if self.stack:
                self.stack.check()
                self.layout.check()
                latest = storage.Layout(self.stack.base, self.model, self.state)
                require(latest.records == self.layout.records and latest.proof == self.layout.proof,
                        "Storage or backup policy changed. Review again.")
            require(localfiles.read(self.path) == self.before, "Settings changed. Review again.")
        recheck()
        def inspect(dest, before):
            current = dest.describe()
            require(all(current[k] == before[k] for k in ("identity","marker","contents","directory")),
                    "Destination changed. Inspect again.")
            return current

        separate_locations(self.pending.values())
        accepted, initialized, skipped = [], [], []
        for dest, before in self.pending.values():
            current = inspect(dest, before)
            if before["marker"]:
                accepted.append((dest,before,False))
                continue
            adopt = before["contents"] not in ("missing","empty")
            title = {"repository":"Adopt this markerless repository", "other":"Adopt this nonempty directory"}.get(
                    before["contents"],"Initialize this destination")
            text = ("  "+dest.label+"\n    "+location_summary(current)+"\n"
                    f"    Create the directory if missing and record ownership in {fs.MARKER}.\n"
                    f"    Keep a matching local record for {status.safe(repo.SYSTEM)}.")
            if adopt:
                text += "\n    ! Existing data will remain. Use dedicated storage with no other writer."
            if not yes(title+"?", not adopt, review=text):
                skipped.append(dest.label)
                continue
            accepted.append((dest,before,adopt))
        # Esc on any confirmation leaves all destinations untouched.
        for dest,before,adopt in accepted:
            recheck()
            inspect(dest, before)
            if before["marker"]:
                dest.preflight(True)
                continue
            dest.initialize(before,adopt=adopt)
            initialized.append(dest.label)
            print("  Initialized and verified ·",dest.label)
        recheck()
        if self.changes:
            if self.stack:
                localfiles.write(self.path,self.raw,self.before,inputs=self.stack.inputs,identity=self.identity)
            else:
                localfiles.system(self.path,self.raw,self.before,self.identity)
        self.complete(initialized, skipped)

    def complete(self, initialized, skipped):
        print(heading(self.path,self.stack))
        enabled = self.prefs["enabled"]
        changed = enabled != self.original.values["backup"]["enabled"]
        if self.stack and changed:
            outcome = "Stack enrolled" if enabled else "Stack unenrolled · recovery points preserved"
        else:
            outcome = "Settings updated" if self.changes else "Settings unchanged"
        print("\n  ✓ "+outcome)
        if self.changes:
            print("    Saved          ",status.safe(self.path))
        if initialized:
            print("    Initialized    ",", ".join(initialized))
        for name in skipped:
            print("    ! "+name+" needs an ownership marker. Run setup before backup.")
        if not self.stack:
            print("\n  Next steps\n    docker-backup setup <stack>\n    docker-backup setup --cron")
            return
        try:
            selected = ", ".join(policy.targets(self.prefs))
        except ValueError:
            selected = ""
        print("    Destinations   ",selected or "No valid selection · run docker-backup setup --host or review targets.")
        print("    Mode           ",self.prefs["mode"].capitalize())
        print("    Tags           ",", ".join(self.prefs["tags"]) or "None")
        name = str(self.stack.base)
        try:
            root = Path(config.load()["stack_root"])
            installed = self.stack.base.parent == root
            from backup import COMMANDS
            if installed and self.stack.base.name not in COMMANDS:
                name = self.stack.base.name
            jobs,notes,_ = schedule.read(root,original=True)
            proposed = self.proposed()
            matching = [job for job in jobs.values() if (installed or job["selection"].get("stack") == name)
                        and schedule.matches(job,proposed)]
            if matching:
                for job in matching:
                    print(f"    Schedule        {schedule.caption(job)} · {schedule.CRON}:{job['line']}")
            else:
                print("    No matching schedule · use docker-backup setup --cron to review.")
            if notes:
                print("    ! Some cron entries need review. See docker-backup status --verbose.")
        except (OSError,ValueError):
            print("    ! Cannot check the automatic schedule. Review "+str(schedule.CRON))
        if not enabled:
            print("    Excluded from enrollment-based jobs. Explicit stack commands still work.")
        if enabled and selected and not skipped:
            cmd = shlex.join(["docker-backup",name])
            print(f"\n  Next steps\n    {cmd} --dry-run\n    {cmd}")

    def run(self):
        with ui.screen(heading(self.path,self.stack)):
            self.review()

    def review(self):
        if not self.stack and not self.prefs["destinations"]:
            while True:
                try:
                    self.destination()
                    if not self.pending or not yes("Add another destination?"):
                        break
                except ui.Finished:
                    break
                except (ValueError,OSError) as error:
                    if not ui.confirm("Review another location?",review="  ! "+status.error(error)[1]):
                        break
        options = [("save","Save and exit"), ("behavior","Backup settings" if self.stack else "Backup defaults"),
                   ("destination","Destinations")]
        if self.stack:
            options.extend([("resource","Storage inclusion"),("estimate","Estimate size")])
        options.extend([("settings","Staging and compression"),("retention","Retention"),("monitor","Monitoring")])
        if not self.stack:
            options.append(("cron","Cron scheduling"))
        options.append(("exit","Exit without saving"))
        while True:
            title = "Review backup settings"
            if self.changes:
                title += " · proposed"
            try:
                policy.targets(self.prefs)
            except ValueError:
                title += " · no valid targets"
            choice = ui.menu(title,options,cancel="exit",review=self.show)
            try:
                if choice == "save":
                    self.save()
                    return
                if choice == "exit":
                    if not (self.changes or self.pending) or ui.confirm("Discard pending changes?"):
                        return
                if choice == "behavior":
                    self.behavior()
                if choice == "resource":
                    self.resources()
                if choice == "destination":
                    self.destination()
                if choice == "estimate":
                    if not self.estimate:
                        self.calculate()
                    while ui.menu("Size estimate",[(None,"Back"),("again","Recalculate")],
                                  review=self.estimate_screen):
                        self.calculate()
                if choice == "settings":
                    key = ui.menu("Customize",[(s,s.capitalize()) for s in ("staging","compression")])
                    if key:
                        self.preferences(key)
                if choice in ("retention","monitor"):
                    self.preferences(choice)
                if choice == "cron":
                    cron()
            except ui.Finished:
                continue
            except (OSError,ValueError,subprocess.TimeoutExpired) as error:
                if choice == "save":
                    raise
                ui.menu("Review settings",[(None,"Back")],review="  ! "+status.error(error)[1])


def safe_location(spec, stack):
    path = Path(spec["path"])
    require(policy.literal(str(path)) and len(path.parts) >= 3 and path.parts[1] not in
            ("etc","proc","root","run","dev","usr","bin","sbin","sys","lib","lib64","boot")
            and (path.parts[1] != "var" or path.parts[2] in ("tmp","backups"))
            and not any(p.startswith(".") for p in path.parts[1:]),
            "Use a dedicated storage directory outside protected paths.")
    if not spec.get("ssh"):
        root = Path(config.load()["stack_root"])
        require(not path.is_relative_to(root) and not root.is_relative_to(path),
                "Use a destination separate from the stack root.")
        if stack:
            require(not (path.is_relative_to(stack.base) or stack.base.is_relative_to(path)),
                    "Choose a destination outside the stack.")


def main(root, args):
    global ui
    if args.stack and (args.host or args.cron):
        raise ValueError("Specify a stack, --host or --cron.")
    require(sys.stdin.isatty() and sys.stdout.isatty(),"Use an interactive terminal for setup.")
    try:
        import terminal as ui
    except ImportError:
        raise ValueError("Install Debian python3-prompt-toolkit or repair the installation.") from None
    try:
        if args.cron:
            cron()
            return 0
        base = None
        if args.stack or not args.host:
            candidate = run.select(root,args.stack)
            if (args.stack or run.incomplete(candidate) or os.path.lexists(candidate/".docker-kit")
                    or candidate.parent == root or run.native.conventional(candidate,run.native.BASES)):
                base = candidate
        Wizard(run.Stack(base) if base else None).run()
        return 0
    except ui.Finished:
        return 0
    except KeyboardInterrupt:
        return 130
