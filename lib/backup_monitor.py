# File:        lib/backup_monitor.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Read backup outcomes, cache manifest evidence and report independent health transitions.
# SPDX-License-Identifier: 0BSD
"""Called only by docker-monitor. This state never authorizes backup, deletion or restore."""
from collections import defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from types import SimpleNamespace

if __name__ == "__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parent))

import backup_status as status
import images
import maintenance
import manifests as meta
import repository as repo

CACHE_SECONDS = 600


def snapshot(destination):
    """Inspect integrity separately from schedules. Never cache operator notes."""
    destination.preflight()
    catalog = meta.Catalog(destination, concurrent=True)
    stacks = {}
    for stack in catalog.stacks.keys() | catalog.affected:
        pairs = catalog.stacks.get(stack,[])
        refs = {ident for p in pairs for ident,i in p.data["images"].items() if i["archived"]}
        required = pairs + [catalog.images[i] for i in refs if i in catalog.images]
        latest = next((p for p in pairs if meta.confirmed(p.data) or meta.unidentified(p.data)), None)
        stacks[stack] = dict(damaged=stack in catalog.affected,
                             image_incomplete=bool(latest and meta.coverage(latest.data) == "incomplete"),
                             interrupted=any(p.verification.get("result") == "interrupted" for p in required))
    return dict(stacks=stacks, issues=bool(catalog.errors), bad_images=any(not i.usable for i in catalog.images.values()))


def evidence(destination, generation, now, save):
    path = repo.STATE/"monitor"/(destination.key+".json")
    try:
        previous = repo.local(path) or {}
        if (generation == previous.get("generation") and
                0 <= (now - meta.parse(previous["checked"])).total_seconds() < CACHE_SECONDS):
            return previous
    except (ValueError,OSError,KeyError,TypeError):
        previous = {}
    try:
        data = snapshot(destination)
        data["unavailable"] = False
    except Exception:
        # An outage is not evidence of recovery. Preserve previously observed damage.
        data = dict(previous, unavailable=True)
    data.update(generation=generation,checked=now.strftime("%Y-%m-%dT%H:%M:%SZ"))
    if save:
        repo.save(path,data)
    return data


def evaluate(scope, now, save):
    report = status.summary(scope,now,save)
    messages = set(report["alerts"])
    for notice in report["notices"]:
        print("INFO  "+status.safe(notice),file=sys.stderr)
    if scope.errors:
        last = repo.local(repo.STATE/"monitor"/"alerts.json") or {}
        messages.update((name, reason) for name,reason in last.get("active",[]) if name in scope.errors
                        and not reason.startswith("missed start · "))
    active = defaultdict(set)
    changes = defaultdict(list)
    for row in report["results"]:
        if row["destination"]:
            changes[row["destination"]].append(repo.key(row))
    for item in report["stacks"]:
        if item["enrolled"]:
            for dest in item["destinations"]:
                active[dest].add(item["stack"])
    for dest,names in scope:
        targets = active[dest.label]
        if not targets and not changes[dest.label]:
            continue
        label = ", ".join(names)
        if sum(others == names for _,others in scope) > 1:
            label += " ("+dest.label+")"
        revision = repo.key("image-coverage",changes[dest.label],dest.spec.get("require_mount"))
        data = evidence(dest,revision,now,save)
        if data.get("issues"):
            messages.add(("",f"backup {label} · incomplete or unrecognized inventory"))
        if data.get("bad_images"):
            messages.add(("",f"backup {label} · image integrity failure"))
        for name, facts in data.get("stacks",{}).items():
            if facts["damaged"]:
                messages.add((name,f"backup {label} · integrity failure"))
            if facts.get("image_incomplete"):
                messages.add((name,f"backup {label} · latest deployment backup has incomplete image coverage"))
            if facts["interrupted"]:
                messages.add((name,f"backup {label} · verification interrupted"))
        if data.get("unavailable"):
            for name in targets or {""}:
                messages.add((name,f"backup {label} · destination unavailable"))
    return sorted(messages)


def observe(scope, work):
    """Reuse this health cycle's container and model selection. Never erase on absence."""
    rows = json.loads((work/"containers.json").read_bytes())
    if not rows:
        return
    for line in (work/"models").read_text().splitlines():
        record = json.loads(line)
        stack = scope.stacks.get(record["stack"])
        if not stack or not stack.policy["enabled"] or stack.state.private_fields & {"*", "image", "name"}:
            continue
        deployed = []
        for item in rows:
            if (item["stack"], item["dir"], item["files"]) != (record["stack"], record["dir"], record["files"]):
                continue
            labels = {images.PREFIX+"service":item["service"],images.PREFIX+"container-number":item["number"]}
            deployed.append(dict(Name=item["container"],Image=item["image_id"],
                                 Config=dict(Labels=labels, Image=item["requested"]),
                                 State=dict(Status=item["state"], ExitCode=item["exit"])))
        if not deployed:
            continue
        try:
            observed = images.observe({"services":record["definitions"]},deployed)
            stack.check()
            repo.save(images.last_path(stack.base),dict(observed,path=str(stack.base)))
        except Exception:
            status.warn(f"{stack.base.name} · last observed backup image evidence unavailable.")


def transitions(messages):
    path = repo.STATE/"monitor"/"alerts.json"
    prior = repo.local(path) or {"active":[]}
    old = {tuple(m) for m in prior["active"]}
    for label, changes in [("ALERT",set(messages)-old),("CLEARED",old-set(messages))]:
        for stack, message in sorted(changes):
            print(status.safe(f"{label}  {stack or 'host'} · {status.diagnostic(message)}"),file=sys.stderr)
    if set(messages) != old:
        repo.save(path,dict(active=messages))


def main(mode, root, work):
    args = SimpleNamespace(action="status",target=None)
    scope = maintenance.Selection(root,args)
    if mode=="health":
        observe(scope,work)
    messages = evaluate(scope,datetime.now(timezone.utc),mode=="health")
    if mode=="health":
        transitions(messages)
    for stack, reason in messages:
        print(json.dumps(dict(stack=stack,service=None,container=None,status="DOWN",reason=reason,scope="backup")))


if __name__ == "__main__":
    try:
        main(sys.argv[1],Path(sys.argv[2]),Path(sys.argv[3]))
    except Exception:
        sys.exit("docker-monitor: Cannot establish backup status. Review local state and backup settings.")
