# File:        lib/backup_inventory.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Read recovery points and apply one validated operator action.
# SPDX-License-Identifier: 0BSD

from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import os
import shlex
import sys
from types import SimpleNamespace

import backup_status as status
from backup_status import size, table
import maintenance
import manifests as meta
import receiver as fs
from receiver import require
import repository as repo


def inventory(dest, names, only, images, *, catalog=None):
    catalog = catalog or meta.Catalog(dest, concurrent=True)
    problems = dict(catalog.errors)
    records = []
    references = catalog.references()
    archive_bytes = image_bytes = reclaimable = 0
    for stack, series in sorted(catalog.stacks.items()):
        for pair in series:
            if pair.failure:
                problems[pair.name+".json"] = "Integrity check failed. Reverify after manual recovery."
            if only and stack != only:
                continue
            if pair.stamp:
                archive_bytes += pair.stamp[-1]
            if not images:
                data = pair.data
                location = dest.label+"/"+pair.name+".json"
                archive = data["archive"]
                records.append(dict(stack=stack, manifest=location, started=data["started"], mode=data["mode"],
                    protected=data["protected"], note=data.get("note",""), tags=data.get("tags",[]),
                    size=pair.stamp[-1] if pair.stamp else None, recorded_size=archive["size"],
                    uncompressed_size=archive["uncompressed_size"],
                    image_ids=sorted(data["images"]), restore=shlex.join(["docker-restore",location]),
                    provenance={k:data[k] for k in ("hostname","timezone","stack_path","started_local",
                        "completed","completed_local","duration_seconds","docker_kit_revision","compose",
                        "services","storage","images","excluded_binds") if k in data}, **catalog.integrity(pair)))
    for ident in sorted(references.keys() | catalog.images.keys()):
        pair = catalog.images.get(ident)
        if pair and pair.failure:
            problems[pair.name+".json"] = "Integrity check failed. Reverify after manual recovery."
        refs = references.get(ident, [])
        if only and not any(p.data["stack"] == only for p in refs):
            continue
        if pair and pair.stamp:
            image_bytes += pair.stamp[-1]
            if not refs and pair.usable and not catalog.errors:
                reclaimable += pair.stamp[-1]
        if images:
            tags = {row["image"] for p in refs for svc in p.data["services"].values()
                    for row in svc["replicas"] if row["image_id"] == ident and row.get("image")}
            required = any(p.data["images"][ident]["archived"] for p in refs)
            records.append(dict(image_id=ident, reference_count=len(refs),
                references=[p.name+".json" for p in refs], tags=sorted(tags),
                manifest=dest.label+"/"+meta.library(ident)+".json" if pair else None,
                size=pair.stamp[-1] if pair and pair.stamp else None,
                recorded_size=pair.data["archive"]["size"] if pair else None,
                platform=pair.data["platform"] if pair else None,
                last_verified=pair.verification.get("last_success") if pair else None,
                integrity=pair.integrity if pair else "incomplete" if required or not catalog.vacant(meta.library(ident))
                else "unavailable",
                components=[pair.component()] if pair else []))
    return dict(destination=dest.label, names=names, records=records, issues=problems,
                totals=dict(archives=archive_bytes, images=image_bytes, total=archive_bytes+image_bytes,
                            reclaimable_images=None if only or catalog.errors else reclaimable))


def lookup(catalog, name):
    parts = name.split("/")
    if fs.location([*parts[:-1],parts[-1]+".json"]):
        if parts[0] == "images":
            return catalog.images.get("sha256:"+parts[-1])
        return next((p for p in catalog.stacks[parts[1]] if p.name == name), None)


def witness(dest, owner, pair):
    return dest.identity, owner, pair.previous, pair.stamp


def resolve(root, manifest, args):
    """Only current trusted policy can select an endpoint. Never contact an address supplied by a point."""
    host, path = repo.manifest_address(manifest)
    scope = maintenance.Selection(root, SimpleNamespace(stack=None, action="manage",
        target=getattr(args,"target",None), verbose=getattr(args,"verbose",False)))
    require(not scope.errors, "Cannot establish destination policy. Check invalid stack definitions.")
    for dest, names in scope:
        if host != dest.host or not path.is_relative_to(dest.path):
            continue
        relative = path.relative_to(dest.path)
        if not fs.location(relative.parts):
            continue
        dest.preflight()
        catalog = meta.Catalog(dest, concurrent=True)
        pair = lookup(catalog, str(relative)[:-5])
        require(pair, "Manifest unavailable or invalid. Refresh the repository inventory.")
        return scope, dest, names, catalog, pair
    raise fs.Refusal("Select one manifest from docker-backup list in a configured destination.")


def deletion(catalog, pair, manifest, yes):
    data = pair.data
    name = data["stack"]
    require(not data["protected"], "Protected recovery point. Use docker-backup unprotect first.")
    require(not catalog.errors and pair.usable, "Incomplete or damaged inventory. Resolve before deletion.")
    print(f"Delete one recovery point · {manifest}\n  Stack archive only · {size(pair.stamp[-1])}")
    series = catalog.stacks[name]
    if len(series) == 1:
        status.warn("LAST RECOVERY POINT for this stack at this destination.")
    verified = {p.name:info for p in series if (info := catalog.integrity(p))["integrity"] == "verified"}
    full = [name for name,info in verified.items() if not info["limitations"]]
    if list(verified) == [pair.name] or full == [pair.name]:
        status.warn("LAST KNOWN-GOOD recovery point by artifact verification. This does not prove recovery.")
    elif pair.name in verified and meta.coverage(data) == "complete" and not any(
            p.name != pair.name and p.name in verified and meta.coverage(p.data) == "complete" for p in series):
        status.warn("LAST KNOWN-GOOD point with confirmed deployment evidence. Only limited evidence remains.")
    if sys.stdin.isatty():
        try:
            return input(f"Type the exact stack name ({name}) to delete: ") == name
        except EOFError:
            return False
    require(yes, "Unattended deletion requires --yes.")
    return True


def manage(root, manifest, action, *, note="", yes=False, verify_args=None, seen=None):
    """Both browser and CLI reselect after locking. No locks while choosing a point or typing."""
    if action == "note":
        require(note == "" or meta.text(note), "Choose a single printable note of at most 4096 characters.")
    if action != "verify":
        _, dest, _, catalog, pair = resolve(root, manifest, None)
        require(pair.data["schema"] == meta.STACK and pair.complete, "Choose one complete stack archive pair.")
        current = witness(dest, dest.owner, pair)
        require(seen is None or seen == current, "Selection changed. Refresh before editing.")
        seen = current
        if action == "delete":
            if not deletion(catalog, pair, manifest, yes):
                print("Deletion cancelled. No changes.")
                return 5
            # A change in any retained pair could alter the last-known-good warning.
            before = catalog.reviewed
    with repo.lock(action):
        scope, dest, names, catalog, pair = resolve(root, manifest, verify_args)
        require(seen is None or seen == witness(dest, dest.owner, pair), "Selection changed. Refresh and retry.")
        if action == "verify":
            result = status.Attempt("artifact", getattr(verify_args,"dry_run",False),
                                    pair.data["stack"] if pair.data["schema"] == meta.STACK else None,
                                    dest, names=names, artifact=pair.name)
            try:
                print(f"Verification · {manifest}")
                code = maintenance.verify(dest, catalog, scope, result, getattr(verify_args,"older_than",None),
                                          datetime.now(timezone.utc), selected_pair=pair)
                return result.finish(code, "Inspect the selected recovery artifacts." if code else None)
            except BaseException as error:
                result.finish(*status.error(error))
                if verify_args is not None:
                    verify_args.failure_recorded = True
                raise
        if action == "delete":
            require(not catalog.errors and not pair.data["protected"] and
                    before and before == catalog.reviewed,
                    "Inventory changed since confirmation. Review again before deletion.")
            pair.remove(dest, reviewed=catalog.reviewed)
            print("Deleted selected archive and manifest. Shared images retained.")
        else:
            require(action in ("protect", "unprotect", "note"), "Unknown management action.")
            changed = (dict(pair.data, note=note) if action == "note"
                       else dict(pair.data, protected=action=="protect"))
            meta.validate(changed, pair.name)
            if changed != pair.data:
                dest.edit(pair.name+".json", changed, pair.previous, stamp=pair.stamp)
            print({"protect":"Protected", "unprotect":"Unprotected", "note":"Note updated"}[action]+" · "+manifest)
    return 0


def age(stamp):
    if not stamp:
        return "No successful check"
    return f"{stamp} · {status.ago(stamp, datetime.now(timezone.utc))}"


def integrity(rows):
    if len(rows) == 1:
        state = rows[0]["integrity"]
        limited = " · Limited coverage" if rows[0].get("limitations") else ""
        mark = "✗" if state in ("incomplete","failed") else "✓" if state == "verified" and not limited else "!"
        return f"{mark} {state.capitalize()}{limited}"
    counts = Counter(row["integrity"] for row in rows)
    issues = [f"{counts[key]} {key}" for key in ("incomplete","failed","unverified","unavailable") if counts[key]]
    limited = sum(bool(r.get("limitations")) for r in rows)
    if limited:
        issues.append(f"{limited} limited")
    if not issues:
        return "✓ Verified"
    mark = "✗" if counts["incomplete"] or counts["failed"] else "!"
    return mark + " " + " · ".join(issues)


def created(row):
    # Individual choices must distinguish same-minute points and repeated DST hours.
    return row["provenance"]["started_local"].replace("T"," ")


def summary(name, rows):
    return (name, len(rows), sum(row["protected"] for row in rows), created(rows[0])[:16],
            size(sum(row["size"] or 0 for row in rows)), integrity(rows))


def totals(location):
    data = location["totals"]
    lines = [f"  Stack archives   {size(data['archives'])}    Shared images   {size(data['images'])}",
             f"  Total            {size(data['total'])}"]
    if data["reclaimable_images"] is not None:
        lines[-1] += f"    Reclaimable     {size(data['reclaimable_images'])} in images"
    if location["issues"]:
        lines.append(f"  ! {status.count(len(location['issues']),'inventory issue')} · inspect before recovery")
    return "\n".join(lines)


def details(row, verbose):
    lines = []

    def field(name, value):
        lines.append(f"    {name:<19}  {value}")

    if "image_id" in row:
        lines.append("  Image · "+row["image_id"])
        field("Historical names", ", ".join(row["tags"]) or "Unknown")
        field("Platform", row["platform"] or "Unknown")
        field("Recovery points", row["reference_count"])
    else:
        data = row["provenance"]
        lines.append(f"  {row['stack']} · {row['mode'].capitalize()} backup")
        field("Created", created(row))
        field("Source", f"{data['hostname']}:{data['stack_path']}")
        field("Protected", "Yes" if row["protected"] else "No")
        field("Tags", ", ".join(row["tags"]) or "None")
        field("Note", row["note"] or "None")
        field("File data", size(row["uncompressed_size"]))
    field("Archive", size(row["size"]))
    field("Integrity", integrity([row]))
    if "image_id" in row:
        field("Last success", age(row["last_verified"]))
    else:
        field("Oldest verification", age(row["last_verified"]) if row["last_verified"] else "Not established")
        if "image_coverage" in row:
            field("Deployed images", row["image_coverage"].replace("_", " ").capitalize())
    lines.extend("    ! "+item for item in row.get("limitations",[]))
    if row["recorded_size"] != row["size"]:
        field("Recorded", size(row["recorded_size"])+" expected")
    if row.get("manifest"):
        field("Manifest", row["manifest"])
    if "restore" in row:
        if verbose:
            model = data["compose"]
            field("Capture", f"{row['started']} to {data['completed']} · {data['duration_seconds']}s")
            field("Origin", f"{data['timezone']} · Docker Kit r{data['docker_kit_revision']}")
            field("Compose", f"{model['project']} · {', '.join(model['files'])}")
            field("Profiles", ", ".join(model["profiles"]) or "Default")
            field("Drift", {True:"Yes",False:"No",None:"Unknown"}[model["drift"]])
            for path, rule in data["storage"].items():
                lines.append(f"    {path} · {rule['backup']} · {size(rule['size'])}" +
                             (" · "+rule["target"] if rule.get("target") else ""))
            for path in data.get("excluded_binds", []):
                lines.append("    Excluded · "+path)
        lines += ["", "  "+row["restore"]]
        for service, facts in row["provenance"]["services"].items():
            for replica in facts["replicas"]:
                member = f" · {replica['name']}" if verbose or len(facts["replicas"]) > 1 else ""
                lines.append(f"    {service} · {replica.get('image') or 'untagged'} · {replica['image_id'][7:19]}"
                             + member + (f" · {replica['state']} · {replica['source']}" if verbose else ""))
    if verbose:
        for item in row["components"]:
            check = item["verification"]
            lines += ["", "    "+item["archive"], f"    {item['integrity'].capitalize()} · {size(item.get('size'))}"]
            if item.get("sha256"):
                lines.append("    SHA-256       "+item["sha256"])
            if check:
                lines.append(f"    Last attempt  {check['last_attempt']} · {check['result']}")
                lines.append("    Last success  "+age(check.get("last_success")))
            if issue := item.get("problem") or check.get("reason"):
                lines.append("    ! "+issue)
        for name in row.get("references",[]):
            lines.append("    Referenced by "+name)
    return "\n".join(lines)


def groups(location):
    stacks = defaultdict(list)
    for row in location["records"]:
        stacks[row["stack"]].append(row)
    return stacks


def heading(location):
    return ", ".join(location["names"])+" · "+location["destination"]


def display(location, args):
    print("\n  "+heading(location)+"\n")
    rows = location["records"]
    if not rows:
        print("  No matching recovery records.")
    elif args.images:
        lines = [(row["image_id"][7:19], ", ".join(row["tags"]) or "–",size(row["size"]),
                  row["reference_count"],integrity([row])) for row in rows]
        print(table(("Image ID","Historical names","Archive","Refs","Integrity"),lines,right=(2,3)))
    else:
        print(table(("Stack","Points","Protected","Latest","Archives","Integrity"),
                    [summary(name,group) for name,group in groups(location).items()], right=(1,2,4)))
    print("\n"+totals(location))
    if args.verbose or not args.images and (args.stack or args.all):
        for row in rows:
            print("\n"+details(row, args.verbose))


def choose(rows, title, intro, args, related=None):
    import terminal as ui

    def label(row):
        if "image_id" in row:
            start = f"{row['image_id'][7:19]} · {row['reference_count']} refs · {', '.join(row['tags']) or '–'}"
        else:
            start = f"{row['stack']} · {created(row)} · {row['mode']}"
            if row["protected"]:
                start += " · protected"
        return f"{start} · {size(row['size'])} · {integrity([row])}"

    index = 0
    options = [(i, label(row)) for i,row in enumerate(rows)]
    while rows:
        index = ui.menu(title, options, index, review=intro)
        if index is None:
            return
        row = rows[index]
        actions, shortcuts = [], []
        if "image_id" in row:
            if row["reference_count"]:
                actions.append(("related","Related recovery points"))
        else:
            actions.append(("print","Print restore command and exit"))
            shortcuts.append(("P","Print","print"))
            actions.append(("unprotect","Unprotect") if row["protected"] else ("protect","Protect"))
            actions.append(("note","Edit public note"))
        if row["manifest"]:
            actions.append(("verify","Verify"))
        if "stack" in row and not row["protected"]:
            actions.append(("delete","Delete this recovery point"))
        action = ui.menu("Image" if "image_id" in row else "Recovery point", [("back","Back"),*actions],
                         review=lambda v: details(row,v), verbose=args.verbose, actions=shortcuts)
        if action == "related":
            points = related(row)
            if result := choose(points, "Related recovery points", intro, args):
                return result
        elif action and action != "back":
            return action, row


def browse(locations, snapshots, args):
    import terminal as ui
    title = "Docker Kit · Backups"
    names = [(i,heading(loc)) for i,loc in enumerate(locations)]
    while locations:
        selected = ui.menu("Destination", names, cancel="exit", review=title) if len(names)>1 else 0
        if selected == "exit":
            break
        loc = locations[selected]
        dest, marker, catalog = snapshots[loc["destination"]]
        intro = title+"\n\n  "+heading(loc)+"\n\n"+totals(loc)

        def related(image):
            points = inventory(dest,loc["names"],None,False,catalog=catalog)
            return [p for p in points["records"] if image["image_id"] in p["image_ids"]]

        if not loc["records"]:
            ui.menu("No matching recovery records", [(None,"Back")], review=intro)
            result = None
        elif args.images or args.stack or args.all:
            result = choose(loc["records"],"Images" if args.images else "Recovery points",intro,args,related)
        else:
            stacks = groups(loc)
            options = []
            for name, group in stacks.items():
                _,count,protected,latest,total,state = summary(name,group)
                options.append(((name,),f"{name} · {count} point{'s' if count!=1 else ''} · {protected} protected"
                                      f" · {latest} · {total} · {state}"))
            result = None
            while not result:
                stack = ui.menu("Stacks",options,cancel="exit" if len(names)==1 else None,review=intro)
                if stack == "exit" or stack is None:
                    break
                result = choose(stacks[stack[0]],"Recovery points · "+stack[0],intro,args)
        if result:
            action, row = result
            pair = lookup(catalog,row["manifest"][len(dest.label)+1:-5])
            return action, row, witness(dest,marker,pair)
        if len(names)==1:
            break


def main(root, args):
    if args.all and args.stack:
        raise ValueError("Choose a stack or --all.")
    interactive = (not (args.plain or args.json) and sys.stdin.isatty() and sys.stdout.isatty()
                   and os.environ.get("TERM","dumb") not in ("","dumb"))
    if interactive:
        try:
            import terminal as ui
        except ImportError:
            status.warn("Using a static list. Restore python3-prompt-toolkit with docker-kit doctor --repair.")
            interactive = False
    while True:
        scope = maintenance.Selection(root,args)
        issues, codes, snapshots = {}, [], {}
        data = dict(schema="docker-kit.list/2",issues=issues,images=args.images,destinations=[])
        for name, (code,reason) in scope.errors.items():
            issues[name] = reason
            codes.append(code)
        for dest,names in scope:
            try:
                marker = None
                if interactive:
                    try:
                        marker = dest.describe()["marker"]
                    except (OSError,ValueError):
                        status.warn(f"{dest.label} · check repository ownership. Browsing only.")
                catalog = meta.Catalog(dest, concurrent=True)
                result = inventory(dest,names,scope.only,args.images,catalog=catalog)
                data["destinations"].append(result)
                snapshots[dest.label] = dest, marker, catalog
                codes.append(5 if result["issues"] else 0)
            except Exception as exc:
                code, reason = status.error(exc)
                issues[dest.label] = reason
                codes.append(code)
        data["exit_code"] = status.combine(codes)
        if args.json:
            print(json.dumps(data,sort_keys=True,indent=2))
            return data["exit_code"]
        for name,reason in issues.items():
            status.warn(f"{name} · {reason}")
        for loc in data["destinations"]:
            for name,reason in loc["issues"].items():
                status.warn(f"{name} · {reason}")
        if not data["destinations"]:
            if not issues:
                print("No configured destinations.")
            return data["exit_code"]
        if not interactive:
            print("Docker Kit · Backups")
            for loc in data["destinations"]:
                display(loc,args)
            return data["exit_code"]
        try:
            selected = browse(data["destinations"],snapshots,args)
            if not selected:
                return data["exit_code"]
            action, row, seen = selected
            if action == "print":
                print(row["restore"])
                return data["exit_code"]
            note = ""
            if action == "note":
                answer, note = ui.question("Public note","",[],"No secrets. Empty clears the note.",
                                           "",selection=True)
                if answer != "accept":
                    continue
            if action == "verify":
                selected = SimpleNamespace(action=action,stack=row["manifest"],target=args.target,verbose=args.verbose)
                code = status.invoke(selected, lambda root,opts: manage(root,opts.stack,"verify",
                                                                     seen=seen,verify_args=opts))
            else:
                code = manage(root,row["manifest"],action,note=note,seen=seen)
            if code:
                return code
        except KeyboardInterrupt:
            return 130
