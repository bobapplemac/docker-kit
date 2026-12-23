# File:        lib/backup_setup.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Review backup enrollment, repository ownership and operator-managed cron jobs.
# SPDX-License-Identifier: 0BSD
"""Interactive only. Propose sparse settings, confirm storage separately and recheck before saving."""
import copy
import difflib
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import subprocess
import sys

import backup_policy as policy
import backup_run as run
import backup_status as status
import config
import localfiles
import receiver as fs
from receiver import require
import repository as repo
import settings
import storage
from stack_archive import Inventory, iec

CRON = Path("/etc/cron.d/docker-kit-backup")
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


def question(title, default="", description=""):
    action, text = ui.question(title, "", [], description, str(default), selection=True)
    if action != "accept":
        raise ui.Finished
    value = text or str(default)
    require(value.isprintable() and len(value) <= 4096, "Use one printable value.")
    return value


def form(fields):
    """Retain edited defaults across Tab and Shift+Tab. Escape abandons this group."""
    answers = {}
    i = 0
    while i < len(fields):
        key, default, hint = fields[i]
        current = answers.get(key, default)
        action, value = ui.question(key, f"{i+1}/{len(fields)}", [], hint, str(current))
        if action == "previous":
            i = max(0, i-1)
        elif action == "options":
            raise ui.Finished
        else:
            value = value or str(current)
            require(value.isprintable(), "Use a printable value.")
            answers[key] = value
            i += 1
    return answers


def yes(title, default=False):
    value = ui.menu(title, [(True,"Yes"),(False,"No")], default=int(not default))
    if value is None:
        raise ui.Finished
    return value


def system_header(path):
    print(f"\n  SYSTEM/{status.safe(repo.SYSTEM)} · {path}")


def cron_text(times):
    lines = ["SHELL=/bin/bash", "PATH=/usr/local/bin:/usr/local/sbin:/usr/bin:/usr/sbin:/bin",""]
    for (job, default, day, cmd), choice in zip(JOBS, times, strict=True):
        match = re.fullmatch(r"([01]?[0-9]|2[0-3]):([0-5][0-9])", choice or default)
        if not match:
            raise ValueError("Use local 24-hour times such as 02:30.")
        lines.append(("" if choice else "# ")+f"{int(match[2])} {int(match[1])} * * {day} root {cmd}")
    lines.extend(["", "# Alternative selections", "# 0 */6 * * * root docker-backup --tag critical",
                  "# 0 3 * * 0 root docker-backup --tag weekly",""])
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
    system_header(CRON)
    before = localfiles.read(CRON)
    identity = CRON.lstat() if before is not None else None
    if not shutil.which("cron"):
        print("  Debian cron is unavailable.")
        if yes("Install Debian cron via APT? This may start the service."):
            subprocess.run(["/usr/bin/apt-get","install","--no-remove","-y","cron"],timeout=600,
                           check=True,stdin=subprocess.DEVNULL)
        else:
            status.warn("Jobs will not run without a compatible cron service.")
    while True:
        options = ([("keep","Keep existing file"),("view","View existing file"),("generate","Generate replacement"),
                    ("examples","Restore commented examples")] if identity else
                   [("generate","Select jobs and times"),("examples","Commented examples only"),("keep","Skip")])
        choice = ui.menu("Backup scheduling · host local time",options)
        if choice in (None,"keep"):
            return
        if choice == "view":
            for line in before.decode().splitlines():
                print(status.safe(line))
            continue
        times = []
        for name, default, _, _ in JOBS:
            enabled = choice == "generate" and yes("Enable "+name+"?",True)
            times.append(question(name,default,"Local time · HH:MM") if enabled else None)
        new = cron_text(times)
        if new == before:
            print("  No changes.")
            return
        for line in difflib.unified_diff((before or b"").decode().splitlines(),new.decode().splitlines(),
                                         fromfile=str(CRON),tofile="proposed",lineterm=""):
            print(status.safe(line))
        if yes("Write this cron file?"):
            if before is not None:
                preserve(before)
            localfiles.system(CRON,new,before,identity)
            print(f"  Saved {CRON}")
        return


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
        if stack:
            require(self.before == self.state.inputs[self.path], "Stack settings changed. Review again.")
            if self.state.winner(BACKUP+("enabled",))["source"] != "local" and not self.prefs["enabled"]:
                self.edit({BACKUP+("enabled",):True})
            self.model, _ = stack.models()
            self.scan()

    @property
    def prefs(self):
        return self.state.values["backup"]

    def edit(self, fields, explicit=False):
        changes = self.changes.copy()
        for key, value in fields.items():
            if not explicit and value_at(self.original.values,key) == value:
                changes.pop(key,None)
            else:
                changes[key] = value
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
        self.state, self.raw, self.changes = proposed, raw, changes

    def scan(self):
        layout = storage.Layout(self.stack.base,self.model,self.state)
        for path in sorted(layout.review):
            item = layout.records[path]
            if item.get("type") == "symlink" and not path.exists():
                status.warn(f"Broken external link {path} will remain a link. Review it independently.")
                continue
            if item.get("type") == "symlink" and path.resolve().is_relative_to(self.stack.base):
                continue
            try:
                updates = self.resource(layout, path, item["backup"])
                self.edit(updates,explicit=True)
            except (ValueError, OSError):
                status.warn(f"Cannot safely adopt {path}. Review it in the stack settings.")
        self.layout = storage.Layout(self.stack.base,self.model,self.state)

    def resource(self, layout, path, choice):
        item = layout.records[path]
        declared = layout.declared.get(path)
        group = "directories" if path.is_dir() else "files"
        key = (group,declared.key if declared else storage.relative(path,layout.base))
        spec = value_at(self.state.values,key) or {}
        fields = {(*key,"backup"):choice}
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

    def show(self):
        if self.stack:
            print(f"\n  STACK/{self.stack.base.name} · {self.path}")
            print("  Enrollment does not schedule a job.")
        else:
            system_header(self.path)
        def label(key):
            source = self.state.winner(BACKUP+(key,))["source"]
            return "explicit" if source == ("local" if self.stack else "host") else "from "+source
        prefs = self.prefs
        for key in ("enabled","mode","targets","tags","max_size"):
            value = prefs[key]
            if isinstance(value,list):
                value = ", ".join(value) or "none"
            if isinstance(value,bool):
                value = "yes" if value else "no"
            print(f"  {key:<13} {value} · {label(key)}")
        try:
            selected = policy.targets(prefs)
        except ValueError:
            selected = {}
            status.warn("No valid target selection. Review destinations before backup.")
        for name, spec in prefs["destinations"].items():
            source = self.state.winner((*DEST,name,"path"))["source"]
            print(f"  {'✓' if name in selected else '-'} {name} · {repo.label(spec)} · {source}"
                  + (" · default" if spec.get("default") else ""))
        print("  Retention    "+" · ".join(f"{k[5:]} {v}" for k,v in prefs["retention"].items()))
        if self.layout:
            for path, record in sorted(self.layout.records.items()):
                if record["type"] == "contents":
                    continue
                where = record.get("target", record.get("source"))
                services = ", ".join(record.get("services",[]))
                print(f"  {storage.relative(path,self.stack.base)} → {where} · {record['backup']} {services}")
                if record["backup"] == "contents":
                    print("    Includes the entire target. Nested links and mounts use independent policies.")
            for source in sorted(self.layout.excluded):
                print(f"  External bind · {source} · excluded")
            previous = repo.local(status.path("backup",self.stack.base.name,None)) or {}
            size = previous.get("last_size")
            if size is not None:
                print(f"  Prior data   {iec(size)} · {previous['last_success']}")
                if size > policy.size(prefs["max_size"]):
                    status.warn("Previous uncompressed size exceeds this limit.")
        if self.changes:
            print("\n  Proposed changes")
            for key,value in self.changes.items():
                old = value_at(self.original.values,key)
                before = settings.describe(old) if old is not None else "unset"
                label = " → ".join(key) if key[0] in policy.SCOPE else ".".join(key)
                print(f"    {label} · {before} → {settings.describe(value)}")
        for name, (dest, facts) in sorted(self.pending.items()):
            print(f"  Check {name} · {dest.label} · {facts['contents']}")

    def destination(self):
        existing = list(self.prefs["destinations"])
        name = ui.menu("Destination",[(key, key) for key in existing]+[("+","Add destination")]) if existing else "+"
        if name is None:
            return
        if name == "+":
            name = question("Destination name", "primary" if not existing else "archive")
            if (not policy.NAME.fullmatch(name) or len(name)>128 or name in ("all","default") or name in existing):
                raise ValueError("Use a new lowercase kebab-case name other than all or default.")
        current = self.prefs["destinations"].get(name,{})
        spec = dict(current)
        if not current:
            kind = ui.menu("Storage type", [("fs","Filesystem or mounted share"),("ssh","SSH")])
            if not kind:
                return
            if kind == "ssh":
                spec["ssh"] = question("SSH alias","","Use a trusted, noninteractive OpenSSH host.")
        elif spec.get("ssh"):
            spec["ssh"] = question("SSH alias",spec["ssh"])
        spec["path"] = question("Literal destination",current.get("path","/srv/backups/"+repo.SYSTEM),
                                "Use a dedicated host directory. No name will be appended.")
        safe_location(spec, self.stack)
        incoming = repo.Repository(spec)
        before = incoming.describe()
        if self.layout and not incoming.host:
            self.layout.separate(incoming.info)
        print(f"  {incoming.label} · {before['contents']} · {before['fs']} on {before['mount']}")
        print(f"  {iec(before['available'])} free · {iec(before['total'])} total")
        require(before["writable"], "Check write permissions and mount availability before setup.")
        if before["marker"]:
            incoming.owned(before)
            print("  Matching ownership marker.")
        mount = before["mount"]
        if mount != "/" and not spec.get("require_mount"):
            if before["fs"] in ("cifs","smb3","nfs","nfs4") or "fuse" in before["fs"]:
                status.warn("Network storage. Strongly recommend requiring its exact mount.")
            if yes("Require the containing mount "+mount+"?", True):
                spec["require_mount"] = mount
        elif spec.get("require_mount"):
            print("  Keep required mount ·",spec["require_mount"])
        reserve = question("Minimum free space",current.get("min_free_space",policy.RESERVE),"Examples · 2G, 5%, 0")
        policy.reserve(reserve,100)
        if "min_free_space" in spec or reserve != policy.RESERVE:
            spec["min_free_space"] = reserve
        participate = yes("Include by default?",current.get("default",not current))
        if participate or current.get("default"):
            spec["default"] = participate
        self.edit({(*DEST,name,k):v for k,v in spec.items()})
        self.pending[name] = repo.Repository(spec), before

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
                   "Duration such as 48h, 45d or 0.")) for name,val in values.items() if name != "require_mount"]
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
            enabled = yes("Enroll in automatic backup selection?",prefs["enabled"])
        else:
            enabled = yes("Enable by default for every stack? Per-stack enrollment is safer.",prefs["enabled"])
        mode = ui.menu("Capture mode", [("cold","Cold · stop and safely recover"),("hot","Hot · no application consistency")],
                       default=int(prefs["mode"]=="hot"))
        if not mode:
            return
        answers = form([("max_size",prefs["max_size"],"Uncompressed file data per stack · e.g. 5G"),
                        ("targets",", ".join(prefs["targets"]),"Comma-separated names, default or all"),
                        ("tags",", ".join(prefs["tags"]) or "-","Comma-separated tags or - for none")])
        for key in ("tags","targets"):
            answers[key] = [] if answers[key]=="-" else [v.strip() for v in answers[key].split(",")]
        self.edit({(*BACKUP,k):v for k,v in dict(answers, enabled=enabled, mode=mode).items()})

    def resources(self):
        paths = [(p,storage.relative(p,self.stack.base)+" · "+v["backup"]) for p,v in self.layout.records.items()
                 if v["type"] != "contents"]
        if not paths:
            print("  No significant links or nested mounts.")
            return
        path = ui.menu("External resource",paths)
        if not path:
            return
        item = self.layout.records[path]
        choice = ui.menu("Archive scope",[(item["type"],"Preserve "+item["type"]+" only"),
                         ("contents","Include the entire target")],default=int(item["backup"]=="contents"))
        if not choice:
            return
        if choice == "contents" and not yes("Archive the entire target including unrequested descendants?"):
            return
        prior = self.state, self.raw, self.changes, self.layout
        try:
            self.edit(self.resource(self.layout,path,choice),explicit=True)
            self.scan()
        except Exception:
            self.state, self.raw, self.changes, self.layout = prior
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
        for dest, before in self.pending.values():
            current = dest.describe()
            require(all(current[k] == before[k] for k in ("identity","marker","contents","directory")),
                    "Destination changed. Inspect again.")
            if before["marker"]:
                dest.preflight(True)
                continue
            adopt = before["contents"] not in ("missing","empty")
            if adopt:
                status.warn("Use dedicated storage and ensure there is no other writer. Historical data will remain.")
            title = {"repository":"Adopt this markerless repository", "other":"Adopt this nonempty directory"}.get(
                    before["contents"],"Initialize this destination")
            if not yes(title+" · "+dest.label+"?", not adopt):
                status.warn("Destination left unchanged. Backup needs a matching marker before use.")
                continue
            recheck()
            dest.initialize(before,adopt=adopt)
            print("  Initialized and verified ·",dest.label)
        recheck()
        if self.changes:
            if self.stack:
                localfiles.write(self.path,self.raw,self.before,inputs=self.stack.inputs,identity=self.identity)
            else:
                localfiles.system(self.path,self.raw,self.before,self.identity)
            print("  Saved",self.path)
        if self.stack:
            cmd = shlex.join(["docker-backup",str(self.stack.base)])
            print(f"  Test     {cmd} --dry-run\n  Capture  {cmd}")
            bulk = ["--all", *("--tag "+t for t in self.prefs["tags"])] if self.prefs["enabled"] else []
            print("  Bulk selection · "+(", ".join(bulk) or "none"))
        else:
            print("  Next · docker-backup setup STACK · docker-backup setup --cron")

    def run(self):
        if not self.stack and not self.prefs["destinations"]:
            system_header(self.path)
            while True:
                try:
                    self.destination()
                    if not self.pending or not yes("Add another destination?"):
                        break
                except ui.Finished:
                    break
                except (ValueError,OSError) as error:
                    status.failure("Destination",error)
                    if not ui.confirm("Review another location?"):
                        break
        while True:
            self.show()
            options = [("save","Save and exit"),("behavior","Enrollment, mode, size, tags and targets"),
                       ("destination","Configure or initialize destination")]
            if self.stack:
                options.extend([("resource","Review storage inclusion"),("estimate","Calculate size")])
            options.extend([("settings","Staging, compression, retention and monitoring"),
                            ("switch","System defaults" if self.stack else "Stack settings")])
            if not self.stack:
                options.append(("cron","Cron scheduling"))
            choice = ui.menu("Review backup settings",options+[("exit","Exit without saving")],cancel="exit")
            try:
                if choice == "save":
                    self.save()
                    return
                if choice in ("switch","exit"):
                    if not (self.changes or self.pending) or ui.confirm("Discard pending changes?"):
                        return choice
                if choice == "behavior":
                    self.behavior()
                if choice == "resource":
                    self.resources()
                if choice == "destination":
                    self.destination()
                if choice == "estimate":
                    self.stack.check()
                    self.layout.check()
                    inventory = Inventory(self.layout,collect=False)
                    print("  Estimated uncompressed data ·",iec(inventory.size))
                    inventory.authorize(policy.size(self.prefs["max_size"]))
                if choice == "settings":
                    key = ui.menu("Customize",[(s,s.capitalize()) for s in ("staging","compression","retention","monitor")])
                    if key:
                        self.preferences(key)
                if choice == "cron":
                    cron()
            except ui.Finished:
                continue
            except (OSError,ValueError) as error:
                if choice == "save":
                    raise
                status.failure("Review",error)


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
        while True:
            if base:
                stack = run.Stack(base)
                if not os.path.lexists(config.HOST) and not stack.policy["destinations"]:
                    print(f"  STACK/{base.name} · {base/localfiles.LOCAL}")
                    status.warn("Host settings absent. Self-contained stack settings are supported.")
                    if yes("Configure system destinations first?"):
                        Wizard().run()
                        stack = run.Stack(base)
                action = Wizard(stack).run()
                if action != "switch":
                    break
                Wizard().run()
            else:
                action = Wizard().run()
                if action != "switch":
                    break
                base = run.select(root,question("Stack name or path"))
        return 0
    except ui.Finished:
        return 0
    except KeyboardInterrupt:
        return 130
