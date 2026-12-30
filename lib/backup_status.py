# File:        lib/backup_status.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Operation results and local backup status. Never a source of authorization.
# SPDX-License-Identifier: 0BSD
from collections import defaultdict
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import textwrap
import time

import backup_run as run
import backup_policy as policy
import backup_schedule as schedule
import config
import manifests as meta
import native
import receiver as fs
import repository as repo
import show
from stack_archive import iec


def combine(codes):
    values = set(codes)
    if not values or values == {0}:
        return 0
    for code in (130, 143, 129, 4):
        if code in values:
            return code
    if 0 in values or 3 in values:
        return 3
    return next((code for code in (5, 2) if code in values), 1)


def safe(value):
    return "".join(c if c.isprintable() else "?" for c in str(value))[:4096]


def size(value):
    """Short IEC labels. Leave the underlying count and exact CLI bounds alone."""
    return "–" if value is None else iec(value, spaced=True)


def count(value, noun):
    return f"{value} {noun}" + ("" if value == 1 else "s")


def table(headings, rows, *, right=(), indent=2):
    """Align ordinary columns. Fall back to labelled records on a narrow terminal."""
    body = [list(map(safe, row)) for row in rows]
    if headings:
        body.insert(0, list(map(safe, headings)))
    widths = [max(map(len, column)) for column in zip(*body, strict=True)]
    pad = " "*indent
    if sys.stdout.isatty() and indent+sum(widths)+2*(len(widths)-1) > shutil.get_terminal_size().columns:
        if not headings:
            return "\n".join(wrap(pad+" · ".join(v.rstrip() for v in row)) for row in body)
        width = max(map(len,body[0]))
        return "\n\n".join("\n".join(wrap(f"{pad}{key:<{width}}  {value}") for key,value in zip(body[0],row))
                           for row in body[1:])
    return "\n".join(pad+"  ".join((v.rjust if i in right else v.ljust)(widths[i])
                                    for i,v in enumerate(row)).rstrip() for row in body)


def wrap(line):
    if not sys.stdout.isatty():
        return line
    return textwrap.fill(line, width=max(20,shutil.get_terminal_size().columns),
                         subsequent_indent="      ", break_on_hyphens=False)


def heading(enrolled, destinations):
    """Wrap at group boundaries so a count stays with its label."""
    line = wrap("  " + safe(repo.SYSTEM))
    width = max(20, shutil.get_terminal_size().columns) if sys.stdout.isatty() else None
    for group in (count(enrolled, "enrolled stack"), count(destinations, "destination")):
        if width and len(line.rsplit("\n", 1)[-1]) + 3 + len(group) > width:
            line += "\n" + ("      " if len(group) + 6 <= width else "  ") + group
        else:
            line += " · " + group
    return line


def error(exc):
    """Map known failures without dumping external programs, raw YAML or exceptions."""
    if isinstance(exc, repo.Busy):
        return 4, str(exc)
    if isinstance(exc, run.Interrupted):
        return exc.code, "Interrupted. Check operation status and any affected containers."
    if isinstance(exc, fs.Refusal):
        return 5, safe(exc)
    if isinstance(exc, native.Failure):
        return (2 if exc.result == "invalid" else 5), safe(exc)
    if isinstance(exc, (json.JSONDecodeError, UnicodeError, show.Invalid)):
        return 2, "Invalid input. Inspect trusted files with docker-kit lint."
    if type(exc) is ValueError:
        return 2, safe(exc)
    if isinstance(exc, (tarfile.TarError, EOFError)):
        return 5, "Invalid or incomplete archive."
    if isinstance(exc, (TimeoutError, subprocess.TimeoutExpired)):
        return 1, "Operation timed out."
    if isinstance(exc, (FileNotFoundError, NotADirectoryError)):
        return 5, "Required file, mount or executable missing. Check paths and docker-kit doctor."
    if isinstance(exc, FileExistsError):
        return 5, "A destination already exists. Review before retrying."
    if isinstance(exc, OSError):
        return 1, "I/O failure. " + (os.strerror(exc.errno) if exc.errno else
                                    safe(exc) if type(exc) is OSError else "Check storage and tools.")
    return 1, "Could not complete inspection. Verify installed components and deployment inputs."


def warn(text):
    print("WARN  "+safe(text), file=sys.stderr)


def failure(label, exc):
    code, why = error(exc)
    print(f"FAIL  {safe(label)} · {why}", file=sys.stderr)
    return code


def confirm(question):
    if not sys.stdin.isatty():
        return False
    try:
        return input(question+" [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def path(operation, stack, destination):
    return repo.STATE/"results"/operation/(repo.key(stack, destination)+".json")


def process():
    return [Path("/proc/sys/kernel/random/boot_id").read_text().strip(), os.getpid(),
            Path("/proc/self/stat").read_text().rsplit(")", 1)[1].split()[19]]


def interrupted(row):
    if row.get("state") != "running":
        return False
    boot, pid, start = row["process"]
    if boot != process()[0]:
        return True
    try:
        stat = Path(f"/proc/{int(pid)}/stat").read_text().rsplit(")", 1)[1].split()
        return stat[19] != start or stat[0] == "Z"
    except FileNotFoundError:
        return True


def read_result(file):
    """A simultaneous atomic status update may invalidate a pinned read. Retry only local reports."""
    for _ in range(2):
        try:
            return repo.local(file)
        except fs.Refusal:
            pass
    return repo.local(file)


class Attempt:
    def __init__(self, operation, dry, stack=None, destination=None, *, record=None, **fields):
        self.dry = dry
        self.elapsed = time.monotonic()
        self.result = None
        dest = destination.label if destination else None
        self.path = record or path(operation, stack, dest)
        self.data = dict(operation=operation, stack=stack, destination=dest,
                         started=meta.utc(), start_ns=time.time_ns(), state="running", warnings=[], process=process(), **fields)
        self.data["last_attempt"] = self.data["started"]
        if not dry:
            try:
                old = read_result(self.path) or {}
                if old and interrupted(old):
                    self.data["prior_failure"] = "interrupted"
                elif old.get("state") in ("interrupted", "failure", "partial"):
                    self.data["prior_failure"] = old["state"]
                elif old.get("prior_failure"):
                    self.data["prior_failure"] = old["prior_failure"]
                if record and (old.get("early") or old.get("prior_early") or interrupted(old)):
                    self.data["prior_early"] = True
                    self.data["prior_lock"] = old.get("code") == 4 or old.get("prior_lock",False)
                for field in ("orphans","inspected","observed_ns","full_inventory","last_full_success_ns","last_success_ns",
                              "last_data_success"):
                    if field in old:
                        self.data[field] = old[field]
                if operation == "artifact":
                    pending = self.data["pending_checks"] = old.get("pending_checks",{})
                    if interrupted(old) and old.get("artifact"):
                        pending[old["artifact"]] = dict(start_ns=old.get("start_ns",0),state="interrupted")
                if operation == "verify" and not record:
                    if old.get("unchecked"):
                        self.data["unchecked"] = old["unchecked"]
                    if interrupted(old) or old.get("state") in FAILED and not old.get("unchecked"):
                        self.data["unchecked"] = dict(start_ns=old.get("start_ns",0),
                            state="interrupted" if interrupted(old) else old["state"])
                self.data["last_success"] = old.get("last_success")
                self.data["last_size"] = old.get("last_size")
                self.persist()
            except (OSError, ValueError, AttributeError):
                warn("Cannot inspect local operation status. Check /var/lib/docker-kit/backup.")

    def persist(self):
        if not self.dry:
            try:
                repo.save(self.path, self.data)
            except (OSError, ValueError):
                warn("Cannot save local operation status. Check /var/lib/docker-kit/backup.")

    def warn(self, text, *context):
        warn(text)
        for line in context:
            print("      " + safe(line), file=sys.stderr)
        if len(self.data["warnings"]) < 128:
            self.data["warnings"].append(safe(" ".join([text, *context])))

    def finish(self, code, reason=None, **fields):
        if self.result is not None:
            return self.result
        self.result = code
        self.data.pop("prior_failure", None)
        self.data.pop("prior_early", None)
        self.data.pop("prior_lock", None)
        state = {0:"success", 3:"partial", 129:"interrupted", 130:"interrupted", 143:"interrupted"}
        self.data.update(state=state.get(code, "failure"), code=code, completed=meta.utc(),
                         duration_seconds=int(time.monotonic()-self.elapsed), **fields)
        if self.data.get("data_preserved"):
            self.data["last_data_success"] = self.data["completed"]
        if code and self.data["operation"] == "verify" and self.data["destination"]:
            # A failed preflight or unfinished pass may leave unknown work. Only
            # a completed pass can narrow that uncertainty to named artifacts.
            retry = self.data.pop("retry_pairs",[])
            self.data["unchecked"] = dict(start_ns=self.data["start_ns"],state=self.data["state"],pairs=retry)
        if code == 0:
            self.data["last_success"] = self.data["completed"]
            self.data["last_success_ns"] = self.data["start_ns"]
            if "uncompressed_size" in self.data:
                self.data["last_size"] = self.data["uncompressed_size"]
            if self.data["operation"] in ("prune","verify") and not self.data.get("skipped"):
                self.data["last_full_success_ns"] = self.data["start_ns"]
                self.data.pop("unchecked",None)
        if artifact := self.data.get("artifact"):
            pending = self.data.setdefault("pending_checks",{})
            if code:
                pending[artifact] = dict(start_ns=self.data["start_ns"],state=self.data["state"])
            elif not self.data.get("skipped"):
                pending.pop(artifact,None)
        if reason:
            self.data["reason"] = safe(reason)
        self.persist()
        return code


class Invocation(Attempt):
    """One latest start per distinct selection. Never take the operation lock to report contention."""
    def __init__(self, spec):
        record = repo.STATE/"invocations"/(repo.key(spec)+".json")
        super().__init__(spec["operation"],False,spec.get("stack"),record=record,selection=spec)

    def persist(self):
        try:
            with fs.folder(self.path.parent,secure=True,create=True) as (fd,_):
                # Serialize just the state update. An older, slower batch finishing
                # must never overwrite the result of a newer blocked start.
                fcntl.flock(fd,fcntl.LOCK_EX)
                before = repo.local(self.path) or {}
                if before.get("start_ns",0) > self.data["start_ns"]:
                    return
                repo.save(self.path,self.data)
        except (ValueError,OSError,AttributeError):
            warn("Cannot record invocation. Check /var/lib/docker-kit/backup.")


def invoke(args, execute):
    args.failure_recorded = False
    try:
        root = Path(config.load()["stack_root"])
    except Exception as error_:
        Invocation(schedule.selection(args,Path(config.DEFAULT_ROOT))).finish(*error(error_),early=True)
        raise
    job = Invocation(schedule.selection(args,root))
    try:
        code = execute(root,args)
    except BaseException as error_:
        job.finish(*error(error_),early=not getattr(args,"failure_recorded",False))
        raise
    reason = getattr(args,"start_failure",None)
    return job.finish(code,reason,early=bool(reason))


def invocations():
    directory = repo.STATE/"invocations"
    try:
        with fs.folder(directory,secure=True) as (fd, _):
            names = sorted(os.listdir(fd))
    except FileNotFoundError:
        return {}
    records = {}
    for name in names:
        if not name.endswith(".json"):
            continue
        row = read_result(directory/name)
        if not isinstance(row,dict) or name != repo.key(row.get("selection"))+".json":
            raise ValueError("Inconsistent invocation state. Check /var/lib/docker-kit/backup.")
        if interrupted(row):
            row.update(state="interrupted",reason="Owner process no longer running.",early=True)
        row.pop("process",None)
        records[name[:-5]] = row
    return records


def latest(operation, stack=None, dest=None):
    """A boot change, dead process or PID reuse establishes a stale running report."""
    row = read_result(path(operation,stack,dest))
    if row:
        if not isinstance(row,dict) or (row.get("operation"),row.get("stack"),row.get("destination")) != (
                operation,stack,dest):
            raise ValueError("Unexpected local backup result. Inspect operation state.")
        if interrupted(row):
            row = dict(row,state="interrupted",reason="Owner process no longer running.")
        row.pop("process",None)
    return row


def results(only, selected=None, operations=("backup","verify","prune","gc","artifact")):
    saved = []
    for operation in operations:
        directory = repo.STATE/"results"/operation
        try:
            with fs.folder(directory,secure=True) as (fd, _):
                names = sorted(os.listdir(fd))
        except FileNotFoundError:
            continue
        for name in names:
            if not name.endswith(".json"):
                continue
            record = read_result(directory/name)
            if not isinstance(record,dict):
                raise ValueError("Invalid saved result. Review backup state.")
            stack, dest = record.get("stack"), record.get("destination")
            covered = record.get("destinations")
            if (only and stack and stack != only or selected is not None and dest not in selected
                    and not (covered and set(covered) <= selected)):
                continue
            if path(operation,stack,dest) != directory/name:
                raise ValueError("Inconsistent local operation state.")
            if row := latest(operation,stack,dest):
                saved.append(row)
    return sorted(saved,key=lambda r:(r["stack"] or "",r["destination"] or "",r["operation"]))


FAILED = {"failure","partial","interrupted"}


def problem(row):
    if row and row.get("pending_checks"):
        return next(iter(row["pending_checks"].values()))["state"]
    if row and row["state"] == "running" and row.get("prior_failure"):
        return row["prior_failure"]
    if row and row["state"] in FAILED:
        return row["state"]
    if row and row.get("unchecked"):
        return row["unchecked"]["state"]


def aggregate(rows):
    states = {problem(r) or r["state"] for r in rows if r}
    if states.intersection(FAILED):
        return "degraded" if states.intersection({"success","partial"}) else "failed"
    if "running" in states:
        return "running"
    return "success" if states else "unrecorded"


def destination_labels(locations):
    labels = {label:", ".join(names) for label,names in locations.items()}
    for label,names in locations.items():
        if list(locations.values()).count(names)>1:
            labels[label] += " ("+label+")"
    return labels


def result_alert(row, labels, reason):
    """Keep monitor identities stable when attaching human diagnostics to the same evidence."""
    if "selection" in row:
        detail = "lock unavailable" if row.get("code") == 4 or row.get("prior_lock") else reason
        return row.get("stack") or "",schedule.describe(row["selection"])+" · "+detail
    dest = row["destination"]
    if row["operation"] == "backup" and not dest:
        return row["stack"],"backup "+reason
    return row["stack"] or "",f"{row['operation']} {labels.get(dest,dest)} {reason}"


def summary(scope, now, save=False, targets=None, *, original=False):
    """Local operation evidence for both status and health. Never contact a repository here."""
    if targets and "all" in targets:
        targets = None
    locations = {d.label:names for d,names in scope}
    labels = destination_labels(locations)
    rows = results(scope.only,set(locations) if targets else None)
    if scope.only:
        known = {r["destination"] for r in rows if r["stack"]} | locations.keys()
        rows = [r for r in rows if r["destination"] in known]
    starts = invocations()
    jobs,notes,alerts = schedule.assess(scope,starts,now,save,targets,original=original)
    starts = [r for r in starts.values() if schedule.relevant(r["selection"],scope,targets)]
    successes = defaultdict(int)
    for row in starts:
        successes[row["operation"]] = max(successes[row["operation"]],row.get("last_success_ns",0))
    direct = {}
    aliases = {name for names in locations.values() for name in names} | {"all","default"}
    for row in starts:
        # A bad ad-hoc selector can become impossible to retry. Supersede only
        # its dispatch error, never a scheduled miss, stack or destination result.
        spec = row["selection"]
        if (row.get("early") and row.get("code")==2 and successes[row["operation"]] > row["start_ns"]
                and not any(job["selection"] == spec for job in jobs)
                and (set(spec.get("targets",[])) - aliases or "manifest" in spec and "destination" not in spec or
                     "manifest" not in spec and not any(schedule.selects(spec,s) for s in scope.stacks.values()))):
            row["superseded"] = True
            continue
        if row["operation"]=="backup" and row["stack"] and (row.get("early") or row["state"]=="running"):
            if row["start_ns"] > direct.get(row["stack"],{}).get("start_ns",0):
                direct[row["stack"]] = row
        if (reason := problem(row)) and (row.get("early") or row.get("prior_early")):
            alerts.add(result_alert(row,labels,reason))
    combined, by_stack, by_dest = {},defaultdict(dict),defaultdict(list)
    maintenance = []
    for row in rows:
        name,dest = row["stack"],row["destination"]
        if row["operation"] != "backup":
            maintenance.append(row)
        elif dest:
            by_stack[name][dest] = row
        else:
            combined[name] = row
        if dest:
            by_dest[dest].append(row)
    # Skipping recent checks does not establish that a narrower failure was retried.
    successes = {(r["operation"],r["destination"],r["stack"]):r["last_full_success_ns"]
                 for r in maintenance if r.get("last_full_success_ns")}
    for row in maintenance:
        name,dest,op = row["stack"],row["destination"],row["operation"]
        newer = successes.get(("verify" if op=="artifact" else op,dest,None),0)
        if row.get("unchecked") and row["unchecked"]["start_ns"] < newer:
            row.pop("unchecked")
        if op == "artifact":
            newer = max(newer,successes.get(("verify",dest,name),0))
            row["pending_checks"] = {key:item for key,item in row.get("pending_checks",{}).items()
                                     if item["start_ns"] >= newer}
        if reason := problem(row):
            if (name or op == "artifact") and row.get("start_ns",0) < newer:
                row["superseded"] = True
            else:
                alerts.add(result_alert(row,labels,reason))
    stacks = []
    enrolled = {name for name,s in scope.stacks.items() if s.policy["enabled"]}
    for name in sorted(enrolled | combined.keys() | by_stack.keys() | scope.errors.keys() | direct.keys()):
        stack = scope.stacks.get(name)
        attempt = combined.get(name,{})
        current = by_stack[name]
        schedules = [job for job in jobs if stack and schedule.matches(job,stack)
                     and (not targets or schedule.destinations(job["selection"],stack) & locations.keys())]
        if name in scope.errors:
            alerts.add((name,"backup policy unavailable"))
        if name in enrolled:
            destinations = set()
            for job in schedules:
                destinations.update(schedule.destinations(job["selection"],stack))
            try:
                destinations.update(repo.label(spec) for spec in policy.targets(stack.policy).values())
            except ValueError:
                if not destinations:
                    alerts.add((name,"backup target selection invalid"))
            for label in sorted(destinations & locations.keys()):
                current.setdefault(label,None)
        failed = False
        for dest,result in current.items():
            if reason := problem(result):
                alerts.add(result_alert(result,labels,reason))
                failed = True
        if (reason := problem(attempt)) and not failed:
            alerts.add(result_alert(attempt,labels,reason))
        records = [r for r in current.values() if r]
        latest_ = attempt or max(records,key=lambda r:(r["started"],r.get("start_ns",0)),default={})
        if name in direct and direct[name]["start_ns"] > latest_.get("start_ns",0):
            latest_ = direct[name]
        last = attempt
        if not last or targets and records:
            last = max(records,key=lambda r:(r.get("last_success") or "",r.get("last_success_ns",0)),default={})
        stacks.append(dict(stack=name,enrolled=name in enrolled, state=latest_.get("state","unrecorded"),
            last_attempt=latest_.get("started"),last_success=last.get("last_success"),last_size=last.get("last_size"),
            schedules=schedules,destination_health=aggregate(records),destinations=current))
    destinations = [dict(destination=d,names=locations.get(d,[]),health=aggregate(
        r for r in by_dest[d] if not r.get("superseded"))) for d in sorted(locations.keys() | by_dest.keys())]
    return dict(schema="docker-kit.status/3",stacks=stacks,destinations=destinations,schedules=jobs,notices=notes,
                results=rows,invocations=starts,issues={n:why for n,(_,why) in scope.errors.items()},
                alerts=sorted(alerts),exit_code=0)


def ago(stamp, now):
    if not stamp:
        return "–"
    seconds = (now-meta.parse(stamp)).total_seconds()
    if seconds < 0:
        return "Future time"
    for unit, length in (("d",86400),("h",3600),("m",60),("s",1)):
        if seconds >= length or unit == "s":
            return f"{int(seconds//length)}{unit} ago"


def when(stamp):
    return meta.local(stamp).replace("T"," ") if stamp else "Not recorded"


STATES = {"success":"✓ Success", "failure":"✗ Failed", "failed":"✗ Failed",
          "partial":"! Partial", "degraded":"! Degraded", "interrupted":"! Interrupted",
          "running":"… Running", "unrecorded":"– No record"}


def operation(row):
    if "selection" in row:
        return schedule.describe(row["selection"],human=True)
    if row["operation"] == "artifact":
        if row.get("stack"):
            return "Recovery point verification"
        if row.get("artifact","").startswith("images/"):
            return "Image verification"
        return "Individual verification"
    return schedule.TITLES[row["operation"]]


def diagnostic(message):
    """Format an existing alert for people without changing the recorded reason."""
    if message.startswith("missed start · "):
        job, _, expression = message.rpartition(" · ")
        message = job+" · "+schedule.timing(expression)
    if message.startswith("artifact "):
        message = "Individual verification · "+message.removeprefix("artifact ")
    return message[:1].upper()+message[1:]


def attention(data, labels):
    # A stack and its destinations can record the same error. Keep every affected
    # destination, but show identical advice only once, alongside the operation.
    alerts = set(map(tuple,data["alerts"]))
    groups = defaultdict(list)
    failed_targets = {r["stack"] for r in data["results"]
                      if r["operation"]=="backup" and r["destination"] and problem(r)}
    for row in [*data["results"],*data["invocations"]]:
        if row.get("superseded") or "selection" in row and not (row.get("early") or row.get("prior_early")):
            continue
        issue = problem(row)
        if issue:
            alerts.discard(result_alert(row,labels,issue))
        advice = list(row.get("warnings",[]))
        reason = row.get("reason")
        if reason:
            advice.insert(0,reason)
        if issue and row["state"] in ("success","running"):
            if row.get("unchecked") or row.get("pending_checks"):
                advice.insert(0,"Earlier checks outstanding. Recheck the affected archives or run a full verification.")
            else:
                advice.insert(0,"Earlier lock unavailable. Retry in progress." if row.get("prior_lock")
                              else "Retry in progress. Previous issue still outstanding.")
        elif row.get("code") == 4 and not reason:
            advice.insert(0,"Operation lock unavailable.")
        if not issue and not advice:
            continue
        stack = row.get("stack") if "selection" not in row else None
        if reason == "Check destination outcomes." and not row.get("warnings") and stack in failed_targets:
            continue
        # A retained earlier check can differ from this attempt's actual outcome.
        outcome = row["state"] if row["state"] in FAILED else issue
        state = STATES[outcome] if outcome else "! Warning"
        key = (stack,operation(row),state,tuple(advice))
        destinations = groups[key]
        if dest := row.get("destination"):
            destinations.append(labels.get(dest,dest))
    lines = []
    for (stack, action, state, advice),destinations in groups.items():
        title = " · ".join(filter(None,(state,stack,", ".join(destinations),action)))
        lines.append("    "+title)
        lines.extend("      "+message for message in advice)
    for name,reason in data["issues"].items():
        alerts.discard((name,"backup policy unavailable"))
        lines.append(f"    ! {name} · {reason}")
    for name,reason in sorted(alerts):
        lines.append(f"    ! {name or 'Host'} · {diagnostic(reason)}")
    if lines:
        print("\n  Attention required")
        for line in lines:
            print(wrap(safe(line)))


def schedules(data, verbose):
    if not verbose and not data["stacks"] and not data["notices"] and not data["schedules"]:
        return
    print("\n  Schedules · host-local time")
    rows = []
    unavailable = any(reason == "backup cron file unreadable or unsafe" for _,reason in data["alerts"])
    for stack in data["stacks"]:
        times = []
        for job in stack["schedules"]:
            text = schedule.caption(job)
            targets = job["selection"].get("targets",[])
            if targets:
                text += (" · target " if len(targets)==1 else " · targets ")+", ".join(targets)
            times.append(text)
        empty = "No matching schedule" if stack["enrolled"] else "Not enrolled"
        if unavailable:
            empty = "Schedule unavailable"
        elif stack["stack"] in data["issues"]:
            empty = "Policy unavailable"
        rows.extend((stack["stack"],text) for text in (times or [empty]))
    if rows:
        print(table(None,rows,indent=4))
    for message in data["notices"]:
        print(wrap("    ! "+safe(message)))
    if not rows and not verbose:
        for job in data["schedules"]:
            selection = schedule.describe(job["selection"],human=True)
            print(wrap("    "+safe(selection+" · "+schedule.caption(job))))
    if verbose:
        if not rows and not data["schedules"]:
            print("    Schedule unavailable" if unavailable else "    No recognized jobs.")
        for job in data["schedules"]:
            print()
            print(wrap(f"    Line {job['line']} · "+safe(schedule.describe(job["selection"],human=True))))
            print(wrap("      "+safe(schedule.caption(job,verbose=True))+f" · grace {job['grace_period']}"))
            print(wrap("      Last start  "+when(job["last_start"])))
            if job.get("due"):
                print(wrap("      Due         "+when(job["due"])+(" · Missed" if job["missing"] else "")))


def execution(row, labels):
    title = [row["mode"].capitalize()+" backup" if row.get("mode") else operation(row)]
    if "selection" not in row:
        if row["stack"]:
            title.append(row["stack"])
        if dest := row["destination"]:
            title.append(labels.get(dest,dest))
    title.append(STATES[row["state"]])
    if row.get("superseded"):
        title.append("Superseded")
    print(wrap("    "+safe(" · ".join(title))))
    evidence = ["Started       "+when(row["started"])]
    if row.get("completed"):
        outcome = f" · exit {row['code']}" if "code" in row else ""
        duration = f" · {row['duration_seconds']}s" if "duration_seconds" in row else ""
        evidence.append("Finished      "+when(row["completed"])+duration+outcome)
    if row.get("last_success") != row.get("completed"):
        evidence.append("Last success  "+when(row.get("last_success")))
        if row.get("last_size") is not None:
            evidence[-1] += " · "+size(row["last_size"])
    if "uncompressed_size" in row:
        evidence.append("File data     "+size(row["uncompressed_size"]))
    if "size" in row:
        evidence.append("Archive       "+size(row["size"]))
    if row.get("last_data_success"):
        evidence.append("Data verified "+when(row["last_data_success"]))
    if row.get("image_coverage"):
        evidence.append("Images        "+row["image_coverage"].replace("_", " ").capitalize())
    if row.get("manifest") or row.get("artifact"):
        evidence.append(row.get("manifest") or row["artifact"]+".json")
    if "verified" in row:
        counts = ("verified","failed","interrupted","skipped","not_started")
        stats = [f"{row[key]} {key.replace('_',' ')}" for key in counts if key == "verified" or row.get(key)]
        if "bytes_read" in row:
            stats.append(size(row["bytes_read"])+" read")
        evidence.append(" · ".join(stats))
    if "pruned" in row or "collected" in row:
        removed = count(row["pruned"],"recovery point") if "pruned" in row else count(row["collected"],"image pair")
        evidence.append("Removed       "+removed+(" · "+size(row["archive_bytes"]) if "archive_bytes" in row else ""))
    if row.get("unchecked"):
        evidence.append("Verification still outstanding.")
        evidence.extend(row["unchecked"].get("pairs",[]))
    if row.get("inventory_errors"):
        evidence.append(count(row["inventory_errors"],"inventory error"))
    for key,item in row.get("pending_checks",{}).items():
        evidence.append(f"Outstanding   {key} · {STATES[item['state']]}")
    if row.get("superseded") or "selection" in row and not (row.get("early") or row.get("prior_early")):
        if row.get("reason"):
            evidence.append(row["reason"])
        evidence.extend(row.get("warnings",[]))
    for line in evidence:
        print(wrap("      "+safe(line)))


def display(data,verbose=False):
    now = datetime.now(timezone.utc)
    stacks, destinations = data["stacks"], data["destinations"]
    labels = destination_labels({d["destination"]:d["names"] for d in destinations if d["names"]})
    enrolled = sum(s["enrolled"] for s in stacks)
    print("Docker Kit · Backup Status\n")
    print(heading(enrolled, len(destinations)))
    if stacks:
        print()
        rows = []
        show_targets = any(STATES[s["state"]] != STATES[s["destination_health"]] for s in stacks)
        headings = ["Stack","Last attempt","Last success","Size","Status"]
        if show_targets:
            headings.append("Targets")
        for stack in stacks:
            row = [stack["stack"],ago(stack["last_attempt"],now),ago(stack["last_success"],now),
                   size(stack["last_size"]),STATES[stack["state"]]]
            if show_targets:
                row.append(STATES[stack["destination_health"]])
            rows.append(row)
        print(table(headings,rows,right=(3,)))
    else:
        print("\n  No enrolled stacks or backup attempts.")
    attention(data,labels)
    if destinations:
        print("\n"+wrap("  Destination health · recorded results"))
        print(table(None,[(", ".join(d["names"]) or "Previous",
            STATES[d["health"]],d["destination"]) for d in destinations],indent=4))
        for stack in stacks:
            missing = [labels.get(dest,dest) for dest,result in stack["destinations"].items() if result is None]
            if missing and stack["destination_health"] != "unrecorded":
                print(wrap("    "+safe(stack["stack"]+" · No backup record for "+", ".join(missing))))
    upkeep = defaultdict(list)
    for row in data["results"]:
        if row["operation"] != "backup" and not row.get("superseded"):
            label = operation(row)+(" · "+row["stack"] if row["stack"] else "")
            state = STATES[row["state"]]
            if row.get("skipped"):
                state += f" · {row['skipped']} skipped"
            if row["state"] != "success" and row.get("last_success"):
                state += " · last success "+ago(row["last_success"],now)
            upkeep[row["destination"]].append((row["operation"],label,ago(row["started"],now),state))
    if upkeep:
        print("\n  Maintenance")
        order = ("prune","gc","verify","artifact")
        width = max(len(row[1]) for group in upkeep.values() for row in group)
        for dest,records in upkeep.items():
            print(wrap("    "+safe(labels.get(dest,dest))))
            rows = [(label.ljust(width),elapsed,state)
                    for _,label,elapsed,state in sorted(records,key=lambda r: order.index(r[0]))]
            print(table(None,rows,indent=6))
    schedules(data,verbose)
    if verbose:
        for title,records in (("Execution details",data["results"]),("Invocations · latest per selection",data["invocations"])):
            if records:
                print("\n"+wrap("  "+title))
                for row in records:
                    execution(row,labels)


def report(root, args):
    import maintenance
    scope = maintenance.Selection(root,args)
    data = summary(scope,datetime.now(timezone.utc),targets=args.target,original=not args.json)
    if args.json:
        print(json.dumps(data,sort_keys=True,indent=2))
    else:
        display(data,args.verbose)
    return data["exit_code"]
