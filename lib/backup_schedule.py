# File:        lib/backup_schedule.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Recognize direct cron jobs and compare their schedules with actual invocation starts.
# SPDX-License-Identifier: 0BSD
"""Read cron as data. Never source it, execute it or maintain a second schedule."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
import shlex
from zoneinfo import ZoneInfo

import backup_policy as policy
import backup_run as run
import localfiles
import manifests as meta
import receiver as fs
import repository as repo

CRON = Path("/etc/cron.d/docker-kit-backup")
OPERATIONS = ("backup", "prune", "verify", "gc")
ALIASES = {"@yearly":"0 0 1 1 *", "@annually":"0 0 1 1 *", "@monthly":"0 0 1 * *",
           "@weekly":"0 0 * * 0", "@daily":"0 0 * * *", "@midnight":"0 0 * * *", "@hourly":"0 * * * *"}
WEEKDAYS = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")
DAYS = {"*":"Daily", "1-5":"Monday–Friday", "7":"Sunday",
        **{str(i): name for i,name in enumerate(WEEKDAYS)},
        **{name[:3].lower(): name for name in WEEKDAYS}}
TITLES = {"backup":"Backup", "prune":"Pruning", "gc":"Garbage collection", "verify":"Verification"}
MINUTE = timedelta(minutes=1)
UTC = timezone.utc


def selection(args, root):
    """Canonical execution scope, independent of flag order, verbosity and public note text."""
    fields = dict(operation=args.action)
    target = getattr(args,"target",None)
    if target and (args.action == "backup" or set(target) != {"all"}):
        fields["targets"] = sorted(set(target))
    if getattr(args,"all",False):
        fields["all"] = True
    elif getattr(args,"tag",None):
        fields["tags"] = sorted(set(args.tag))
    elif value := getattr(args,"stack",None):
        if args.action == "verify" and value.endswith(".json"):
            fields["manifest"] = repo.key(value)
            fields["file"] = Path(value).name
            try:
                host, path = repo.manifest_address(value)
            except ValueError:
                return fields
            if fs.location(path.parts[-3:]):
                fields["stack"] = path.parent.name
                destination = path.parents[2]
            elif fs.location(path.parts[-2:]):
                destination = path.parents[1]
            else:
                return fields
            fields["destination"] = (host+":" if host else "") + str(destination)
            fields["manifest"] = repo.key(host,str(path))
        else:
            path = run.select(root,value)
            fields["stack"] = path.name if path.parent == root else str(path)
    elif args.action == "backup":
        path = Path.cwd()
        fields["stack"] = path.name if path.parent == root else str(path)
    for key in ("cold","protect","max_size","gc","older_than"):
        if value := getattr(args,key,None):
            fields[key] = value
    return fields


def timing(value):
    """Describe only simple host-clock patterns. A step restarts at the next hour or day."""
    parts = ALIASES.get(value, value).lower().split()
    if len(parts) != 5 or parts[2:4] != ["*", "*"]:
        return value
    minute, hour, _, _, day = parts
    if day == "*" and (hour == "*" or minute == "0"):
        field, period, unit = (hour,24,"hour") if minute == "0" else (minute,60,"minute")
        if field in ("*", "*/1"):
            return "Every " + unit
        step = re.fullmatch(r"\*/([1-9][0-9]?)", field)
        if step and int(step[1]) < period and period % int(step[1]) == 0:
            return f"Every {step[1]} {unit}s"
    if day in DAYS and re.fullmatch(r"[0-5]?[0-9]", minute) and re.fullmatch(r"[01]?[0-9]|2[0-3]", hour):
        return f"{DAYS[day]} at {int(hour):02}:{int(minute):02}"
    return value


def caption(job, verbose=False):
    raw = job.get("original", job["expression"])
    text = timing(raw)
    return text+" · "+raw if verbose and text != raw else text


def describe(fields, *, human=False):
    # The default spelling is part of the stored alert identity.
    label = TITLES[fields["operation"]] if human else fields["operation"]
    if human and "manifest" in fields and "destination" in fields:
        label = "Recovery point verification" if "stack" in fields else "Image verification"
    if fields.get("gc"):
        label += " + garbage collection" if human else " + gc"
    if "stack" in fields:
        label += " "+fields["stack"]
    if fields.get("all"):
        label += " --all"
    if "tags" in fields:
        label += " --tag "+", ".join(fields["tags"])
    if "targets" in fields:
        label += " --target "+", ".join(fields["targets"])
    if "manifest" in fields:
        label += " · "+fields["file"]
        if human and "destination" in fields:
            label += " · "+fields["destination"]
    for key in ("cold", "protect"):
        if fields.get(key):
            label += " --"+key
    if "older_than" in fields:
        seconds = fields["older_than"]
        duration = f"{seconds}s"
        if human and seconds:
            for period, unit in ((86400,"d"),(3600,"h"),(60,"m")):
                if seconds % period == 0:
                    duration = f"{seconds//period}{unit}"
                    break
        label += " --older-than "+duration
    if "max_size" in fields:
        limit = fields["max_size"]
        suffix = ""
        if human:
            for unit in "KMGTPE":
                if limit % 1024:
                    break
                limit //= 1024
                suffix = unit+"iB"
        label += " --max-size "+str(limit)+suffix
    return label


def direct(text, root):
    """Parse ordinary direct arguments using the actual CLI. No shell expansion, pipes or wrappers."""
    from backup import arguments
    text = re.sub(r"(?:(?:\s+[12]?|\b)(?:>>?\s*(?:/[\w./-]+|&[12])|<\s*/dev/null))+$","",text).rstrip()
    if not re.fullmatch(r"""[a-zA-Z0-9_./:='"+@ \t-]+""",text):
        raise ValueError
    exe,*argv = shlex.split(text)
    if exe not in ("docker-backup","/usr/local/bin/docker-backup"):
        raise ValueError
    args = arguments(argv, quiet=True)
    if args.action not in OPERATIONS or args.dry_run:
        raise ValueError
    stack = getattr(args,"stack",None)
    artifact = args.action == "verify" and stack and stack.endswith(".json")
    if artifact:
        if not (stack.startswith("/") or ":/" in stack):
            raise ValueError
        repo.manifest_address(stack)
    elif stack and (stack == "." or "/" in stack and not policy.literal(stack)):
        raise ValueError
    if args.action == "backup":
        if bool(stack) == bool(args.all or args.tag) or any(not policy.NAME.fullmatch(t) or len(t)>128 for t in args.tag):
            raise ValueError
    if args.target and "all" in args.target and set(args.target) != {"all"}:
        raise ValueError
    return selection(args,root)


def expression(fields):
    """Restrict croniter's larger language to the five ordinary Debian cron fields."""
    for i,(field,low,high) in enumerate(zip(fields,(0,0,1,1,0),(59,23,31,12,7),strict=True)):
        if i == 3 and field in "jan feb mar apr may jun jul aug sep oct nov dec".split():
            continue
        if i == 4 and field in "sun mon tue wed thu fri sat".split():
            continue
        for item in field.split(","):
            m = re.fullmatch(r"(?:\*|([0-9]{1,2})(?:-([0-9]{1,2}))?)(?:/([0-9]{1,2}))?",item)
            if not m or (m[1] and not low <= int(m[1]) <= int(m[2] or m[1]) <= high):
                raise ValueError
            if m[3] and (int(m[3]) < 1 or m[1] and not m[2]):
                raise ValueError
    return " ".join(fields)


def parse(raw, root, *, original=False):
    jobs, notices = {}, []
    for n,line in enumerate(raw.decode().split("\n"),1):
        line = line.strip(" \t")
        if not line or line.startswith("#") or re.match(r"^[a-zA-Z_]\w*\s*=",line):
            continue
        try:
            if len(line) > 998 or "\r" in line or not raw.endswith(b"\n") and n == raw.count(b"\n")+1:
                raise ValueError
            if line.startswith("@"):
                alias,user,text = line.split(None,2)
                timing = ALIASES[alias]
            else:
                *fields,user,text = line.split(None,6)
                timing = expression([f.lower() for f in fields])
            if user != "root":
                raise ValueError
            spec = direct(text,root)
            key = repo.key(timing,spec)
            if key in jobs:
                notices.append(f"Line {n} · duplicate of line {jobs[key]['line']}. Check concurrent starts.")
                continue
            jobs[key] = dict(line=n,expression=timing,selection=spec)
            if original:
                # Preserve aliases and name spelling only for the human view.
                jobs[key]["original"] = alias if line.startswith("@") else " ".join(fields)
        except (KeyError,ValueError):
            notices.append(f"Line {n} · unsupported or ambiguous job. Start time not monitored.")
    return jobs,notices


def read(root, *, original=False):
    raw = localfiles.read(CRON)
    if raw is None:
        return {}, [], False
    if len(raw) > 262144 or CRON.stat().st_mode & 0o111:
        raise ValueError("Review cron file size or execute permissions.")
    jobs,notices = parse(raw,root,original=original)
    return jobs,notices,True


def selects(spec,stack):
    if "stack" in spec:
        return spec["stack"] in (stack.base.name,str(stack.base))
    if spec["operation"] != "backup":
        return True
    return not stack.state.ignored and stack.policy["enabled"] and (
        spec.get("all") or bool(set(spec.get("tags",[])).intersection(stack.policy["tags"])))


def destinations(spec,stack):
    places = policy.targets(stack.policy,spec.get("targets"),inventory=spec["operation"] != "backup")
    return {repo.label(place) for place in places.values()}


def matches(job, stack):
    spec = job["selection"]
    try:
        return spec["operation"] == "backup" and selects(spec,stack) and bool(destinations(spec,stack))
    except ValueError:
        return False


def relevant(spec, scope, targets):
    """Filter by effective endpoint, not by a layer-local name or the word 'default'."""
    if not scope.only and not targets:
        return True
    if scope.only and spec.get("stack") and spec["stack"] != scope.only:
        return False
    visible = {dest.label for dest,_ in scope}
    if spec.get("destination") and spec["destination"] not in visible:
        return False
    for stack in scope.stacks.values():
        if not selects(spec, stack):
            continue
        if not targets:
            return True
        try:
            if destinations(spec,stack) & visible:
                return True
        except ValueError:
            continue
    if spec["operation"] != "backup" and not scope.only:
        return not spec.get("targets") or any(set(names).intersection(spec["targets"]) for _,names in scope)
    return spec.get("stack") == scope.only and scope.only is not None and not targets


def local_zone():
    with open("/etc/localtime","rb") as src:
        return ZoneInfo.from_file(src)


def calendar(fields, before):
    """Return the preceding naive wall minute. Debian ORs two restricted day fields."""
    from croniter import croniter, CroniterBadDateError
    parts = [fields]
    if not fields[2].startswith("*") and not fields[4].startswith("*"):
        # croniter 2 may reject the whole OR if one branch is impossible (e.g. February 31).
        parts = [fields[:4]+["*"], [*fields[:2],"*",*fields[3:]]]
    times = []
    for part in parts:
        try:
            times.append(croniter(" ".join(part),before,day_or=False,
                                   max_years_between_matches=10).get_prev(datetime))
        except CroniterBadDateError:
            pass
    if not times:
        raise ValueError("No matching calendar date.")
    return max(times)


def previous(expression, cutoff, zone):
    """Latest due UTC instant, including the cutoff. See Debian cron(8) on clock changes."""
    fields = expression.split()
    fixed = not any(s.startswith("*") for s in fields[:2])
    local = cutoff.astimezone(zone)
    wall = local.replace(tzinfo=None,second=0,microsecond=0,fold=0)
    # During a fall-back the last fixed-time job can lie later on the wall
    # clock, in the first occurrence of the repeated hour.
    end = wall
    if local.fold:
        while end-wall < timedelta(hours=3):
            if end.replace(tzinfo=zone).utcoffset() == end.replace(tzinfo=zone,fold=1).utcoffset():
                break
            end += MINUTE
    instants = []
    for limit in {wall+MINUTE,end} if end > wall else [wall+MINUTE]:
        candidate = calendar(fields,limit)
        first = candidate.replace(tzinfo=zone).astimezone(UTC)
        other = candidate.replace(tzinfo=zone,fold=1).astimezone(UTC)
        if first > other:  # spring gap
            # Walk just the gap, never the interval between scheduled jobs.
            after = first
            while (after-MINUTE).astimezone(zone).replace(tzinfo=None) > candidate:
                after -= MINUTE
            if fixed:
                instants.append(after)
            else:
                last = (after-MINUTE).astimezone(zone).replace(tzinfo=None)
                instants.append(calendar(fields,last+MINUTE).replace(tzinfo=zone).astimezone(UTC))
        else:
            instants.append(first)
            if not fixed:
                instants.append(other)
    return max(stamp for stamp in instants if stamp <= cutoff)



def assess(scope, starts, now, save=False, targets=None, *, original=False):
    """Only currently active expectations. Status is a read-only view of the monitor's baseline."""
    path = repo.STATE/"monitor"/"schedule.json"
    before = repo.local(path) or {}
    alerts = set()

    def prior():
        saved = repo.local(repo.STATE/"monitor"/"alerts.json") or {}
        return {(who,why) for who,why in saved.get("active",[]) if why.startswith("missed start · ")}

    try:
        jobs,notices,exists = read(scope.root,original=original)
    except (OSError,ValueError):
        return [],[],prior() | {("","backup cron file unreadable or unsafe")}
    after = dict(observed=exists or before.get("observed",False),since={})
    if not exists and after["observed"]:
        alerts.add(("","backup cron file disappeared"))
    zone = None
    default = run.host().values["monitor"]["backup"]["grace_period"] if jobs else None
    selected = []
    for key,job in jobs.items():
        spec = job["selection"]
        stack = scope.stacks.get(spec.get("stack"))
        grace = stack.state.values["monitor"]["backup"]["grace_period"] if stack else default
        since = before.get("since",{}).get(key)
        if not since or meta.parse(since) > now:
            since = now.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        after["since"][key] = since
        if not relevant(spec,scope,targets):
            continue
        last = starts.get(repo.key(spec),{}).get("started")
        job.update(since=since,last_start=last,grace_period=grace,missing=False)
        name = spec.get("stack","")
        owner = name if name in scope.stacks or name in scope.errors else ""
        missed = (owner, f"missed start · {describe(spec)} · {job['expression']}")
        try:
            if not zone:
                zone = local_zone()
            cutoff = now - timedelta(seconds=policy.seconds(grace))
            due = previous(job["expression"],cutoff,zone)
        except (ImportError,OSError) as error:
            if missed in prior():
                job["missing"] = True
                alerts.add(missed)
            selected.append(job)
            action = "install python3-croniter" if isinstance(error,ImportError) else "check /etc/localtime"
            alerts.add(("","backup schedule calculation unavailable · "+action))
            continue
        except (ValueError,OverflowError,KeyError):
            notices.append(f"Line {job['line']} · cannot establish a matching calendar date.")
            continue
        selected.append(job)
        if due > meta.parse(since):
            job["due"] = due.strftime("%Y-%m-%dT%H:%M:%SZ")
            if not last or not due <= meta.parse(last) <= now:
                job["missing"] = True
                alerts.add(missed)
    if save and after["observed"] and before != after:
        repo.save(path,after)
    return selected,notices,alerts
