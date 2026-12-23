# File:        lib/backup_status.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Operation results and local backup status. Never a source of authorization.
# SPDX-License-Identifier: 0BSD
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import time

import backup_run as run
import manifests as meta
import native
import receiver as fs
import repository as repo
import show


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


class Attempt:
    def __init__(self, operation, dry, stack=None, destination=None, **fields):
        self.dry = dry
        self.elapsed = time.monotonic()
        self.result = None
        dest = destination.label if destination else None
        self.path = path(operation, stack, dest)
        self.data = dict(operation=operation, stack=stack, destination=dest,
                         started=meta.utc(), state="running", warnings=[], process=process(), **fields)
        self.data["last_attempt"] = self.data["started"]
        if not dry:
            try:
                old = repo.local(self.path) or {}
                if old and interrupted(old):
                    self.data["prior_failure"] = "interrupted"
                elif old.get("state") in ("interrupted", "failure", "partial"):
                    self.data["prior_failure"] = old["state"]
                elif old.get("prior_failure"):
                    self.data["prior_failure"] = old["prior_failure"]
                for field in ("orphans","inspected","observed_ns","full_inventory"):
                    if field in old:
                        self.data[field] = old[field]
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

    def warn(self, text):
        warn(text)
        if len(self.data["warnings"]) < 128:
            self.data["warnings"].append(safe(text))

    def finish(self, code, reason=None, **fields):
        if self.result is not None:
            return self.result
        self.result = code
        self.data.pop("prior_failure", None)
        state = {0:"success", 3:"partial", 129:"interrupted", 130:"interrupted", 143:"interrupted"}
        self.data.update(state=state.get(code, "failure"), completed=meta.utc(),
                         duration_seconds=int(time.monotonic()-self.elapsed), **fields)
        if code == 0:
            self.data["last_success"] = self.data["completed"]
            if "uncompressed_size" in self.data:
                self.data["last_size"] = self.data["uncompressed_size"]
        if reason:
            self.data["reason"] = safe(reason)
        self.persist()
        return code


def latest(operation, stack=None, dest=None):
    """A boot change, dead process or PID reuse establishes a stale running report."""
    row = repo.local(path(operation,stack,dest))
    if row:
        if not isinstance(row,dict) or (row.get("operation"),row.get("stack"),row.get("destination")) != (
                operation,stack,dest):
            raise ValueError("Unexpected local backup result. Inspect operation state.")
        if interrupted(row):
            row = dict(row,state="interrupted",reason="Owner process no longer running.")
        row.pop("process",None)
    return row


def results(only, selected=None, operations=("backup","verify","prune","gc")):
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
            record = repo.local(directory/name)
            if not isinstance(record,dict):
                raise ValueError("Invalid saved result. Review backup state.")
            stack, dest = record.get("stack"), record.get("destination")
            if (only and stack and stack != only or selected is not None and dest not in selected):
                continue
            if path(operation,stack,dest) != directory/name:
                raise ValueError("Inconsistent local operation state.")
            if row := latest(operation,stack,dest):
                saved.append(row)
    return sorted(saved,key=lambda r:(r["stack"] or "",r["destination"] or "",r["operation"]))


def integrity(pair):
    if not pair.complete:
        return "incomplete"
    return "failed" if pair.failure else pair.verification.get("result","unverified")


def inventory(dest, names, only, images):
    import maintenance
    import shlex
    catalog = meta.Catalog(dest, concurrent=True)
    records = []
    problems = dict(catalog.errors)
    references = {}
    for stack, pairs in maintenance.selected(catalog, only).items():
        for pair in pairs:
            data = pair.data
            for ident in data["images"]:
                current = references.setdefault(ident,dict(points=[],tags=set()))
                current["points"].append(pair.name+".json")
                for item in data["services"].values():
                    for row in item["replicas"]:
                        if row["image_id"] == ident and row.get("image"):
                            current["tags"].add(row["image"])
            if images:
                continue
            location = dest.label+"/"+pair.name+".json"
            archive = data["archive"]
            records.append(dict(stack=stack,manifest=location,started=data["started"],mode=data["mode"],
                                protected=data["protected"],note=data.get("note",""),tags=data.get("tags",[]),
                                size=archive["size"],uncompressed_size=archive["uncompressed_size"],
                                integrity=integrity(pair),last_verified=pair.verification.get("last_success"),
                                image_ids=sorted(data["images"]),restore=shlex.join(["docker-restore",location])))
    if images:
        for ident in sorted(references if only else references.keys() | catalog.images.keys()):
            pair = catalog.images.get(ident)
            ref = references.get(ident, {"points":[],"tags":[]})
            records.append(dict(image_id=ident,reference_count=len(ref["points"]),references=ref["points"],
                                tags=sorted(ref["tags"]),size=pair.data["archive"]["size"] if pair else None,
                                platform=pair.data["platform"] if pair else None,
                                last_verified=pair.verification.get("last_success") if pair else None,
                                integrity=integrity(pair) if pair else "unavailable"))
    for pair in [*catalog.images.values(), *(p for series in catalog.stacks.values() for p in series)]:
        if pair.failure:
            problems[pair.name+".json"] = "Integrity check failed. Reverify after manual recovery."
    return dict(destination=dest.label,names=names,records=records,issues=problems)


def display(data):
    from stack_archive import iec
    for name, reason in data["issues"].items():
        warn(f"{name} · {reason}")
    for row in data.get("results",[]):
        name = row["stack"] or "system"
        target = row["destination"] or "combined"
        size = f" · {iec(row['size'])}" if "size" in row else ""
        print(safe(f"  {name} · {target} · {row['operation']} · {row['state']} · {meta.local(row['started'])}{size}"))
        if row.get("reason"):
            print("    "+safe(row["reason"]))
        if row.get("last_success"):
            print("    Last success ·",meta.local(row["last_success"]))
        for message in row.get("warnings",[]):
            print("    "+safe(message))
    for location in data.get("destinations",[]):
        print(f"\n  {', '.join(location['names'])} · {location['destination']}")
        for name, reason in location["issues"].items():
            warn(f"{name} · {reason}")
        for row in location["records"]:
            size = iec(row["size"]) if row["size"] is not None else "unknown size"
            if "image_id" in row:
                print(f"  {row['image_id']} · {size} · {row['integrity']} · {row['reference_count']} references")
                if row["tags"]:
                    print("    "+", ".join(row["tags"]))
            else:
                print(f"  {row['stack']} · {meta.local(row['started'])} · {row['mode']} · {size} · {row['integrity']}"
                      + (" · protected" if row["protected"] else ""))
                if row["tags"]:
                    print("    Tags ·",", ".join(row["tags"]))
                if row["note"]:
                    print("    "+safe(row["note"]))
                print("    "+row["restore"])
        if not location["records"]:
            print("  No matching recovery records.")
    if not (data.get("destinations") or data.get("results") or data["issues"]):
        print("No recorded operations." if "results" in data else "No configured destinations.")


def report(root, args):
    import maintenance
    codes = []
    issues = {}
    data = dict(schema="docker-kit."+args.action+"/1", issues=issues)
    if args.action == "status":
        only = run.select(root, args.stack).name if args.stack else None
        selected = {dest.label for dest,_ in maintenance.Selection(root,args)} if args.target else None
        data["results"] = results(only,selected)
        if only:
            locations = {row["destination"] for row in data["results"] if row["stack"] == only}
            data["results"] = [row for row in data["results"] if row["stack"] or row["destination"] in locations]
    else:
        scope = maintenance.Selection(root,args)
        data.update(images=args.images,destinations=[])
        for name, (code, reason) in scope.errors.items():
            issues[name] = reason
            codes.append(code)
        for dest, names in scope:
            try:
                result = inventory(dest,names,scope.only,args.images)
                data["destinations"].append(result)
                codes.append(5 if result["issues"] else 0)
            except Exception as exc:
                code, reason = error(exc)
                issues[dest.label] = reason
                codes.append(code)
    data["exit_code"] = combine(codes)
    if args.json:
        print(json.dumps(data,sort_keys=True,indent=2))
    else:
        display(data)
    return data["exit_code"]
