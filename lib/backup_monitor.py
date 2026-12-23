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

import backup_policy as policy
import backup_status as status
import images
import maintenance
import manifests as meta
import repository as repo

CACHE_SECONDS = 600
OPERATIONS = ("prune","gc","verify")
FAILED = {"failure","partial","interrupted"}


def snapshot(destination):
    """Smallest evidence needed for freshness. Do not retain operator notes or paths."""
    destination.preflight()
    catalog = meta.Catalog(destination, concurrent=True)
    stacks = {}
    for stack, pairs in catalog.stacks.items():
        refs = {ident for p in pairs for ident,i in p.data["images"].items() if i["archived"]}
        required = pairs + [catalog.images[i] for i in refs if i in catalog.images]
        oldest = min((pair.verification.get("last_success") or "" for pair in required),default="")
        stacks[stack] = dict(verified=oldest, damaged=stack in catalog.affected,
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
    data.update(generation=generation,checked=meta.utc())
    if save:
        repo.save(path,data)
    return data


def stale(last, maximum, now):
    age = policy.seconds(maximum)
    if age and not last:
        return "no evidence"
    if age and not 0 <= (now - meta.parse(last)).total_seconds() <= age:
        return "overdue or time inconsistent"


def recent(operation, stack=None, dest=None):
    result = status.latest(operation,stack,dest) or {}
    if result.get("state") == "running" and result.get("prior_failure"):
        return dict(result,state=result["prior_failure"])
    return result


def evaluate(scope, now, save):
    messages = {(name,"backup policy unavailable") for name in scope.errors}
    if scope.errors:
        last = repo.local(repo.STATE/"monitor"/"alerts.json") or {}
        messages.update((name, reason) for name,reason in last.get("active",[]) if name in scope.errors)
    labels = defaultdict(list)
    for dest, names in scope:
        labels[", ".join(names)].append(dest.key)

    def label_for(dest, names):
        label = ", ".join(names)
        return label if len(labels[label]) == 1 else label+" ("+dest.label+")"

    # Include targeted maintenance of absent, ignored and disabled stacks. Only
    # an observation of that stack at that destination can supersede its status.
    observations = defaultdict(set)
    history = status.results(None, operations=("prune","gc"))
    for row in sorted(history, key=lambda r:r.get("observed_ns",0)):
        known = observations[row["destination"]]
        if row.get("full_inventory"):
            known.clear()
        known.difference_update(row.get("inspected", ()))
        known.update(row.get("orphans", {}))
    specific = {}
    active = defaultdict(dict)
    changes = defaultdict(list)
    for name, stack in scope.stacks.items():
        if not stack.policy["enabled"]:
            continue
        try:
            selected = {repo.location(spec) for spec in policy.targets(stack.policy).values()}
        except ValueError:
            messages.add((name,"backup target selection invalid"))
            continue
        latest = recent("backup",name)
        failures = False
        for dest, names in scope:
            key = repo.location(dest.spec)
            if not any(repo.location(s) == key for s in stack.policy["destinations"].values()):
                continue
            label = label_for(dest, names)
            result = recent("backup",name,dest.label)
            if result.get("state") in FAILED:
                messages.add((name,f"backup {label} {result['state']}"))
                failures = True
            if key not in selected:
                continue
            active[key][name] = thresholds = stack.state.values["monitor"]["backup"]
            local = {op: recent(op,name,dest.label) for op in ("prune","verify")}
            specific[key,name] = local
            changes[key].append(repo.key(name,result,local))
            if why := stale(result.get("last_success"),thresholds["max_age"],now):
                messages.add((name,f"backup {label} · {why}"))
        if latest and latest["state"] in FAILED and not failures:
            messages.add((name,"backup "+latest["state"]))
    for dest,names in scope:
        key = repo.location(dest.spec)
        label = label_for(dest, names)
        outcomes = {}
        for op in OPERATIONS:
            result = recent(op,None,dest.label)
            outcomes[op] = result
            if result.get("state") in FAILED:
                messages.add(("",f"{op} {label} {result['state']}"))
        for name in observations[dest.label]:
            messages.add((name,f"orphaned or inactive recovery points at {label}"))
        if not active[key] and not any(outcomes.values()):
            continue
        revision = repo.key(changes[key],outcomes,
                            dest.spec.get("require_mount"))
        data = evidence(dest,revision,now,save)
        if data.get("issues"):
            messages.add(("",f"backup {label} · incomplete or unrecognized inventory"))
        if data.get("bad_images"):
            messages.add(("",f"backup {label} · image integrity failure"))
        for name, facts in data.get("stacks",{}).items():
            if facts["damaged"]:
                messages.add((name,f"backup {label} · integrity failure"))
            if facts["interrupted"]:
                messages.add((name,f"backup {label} · verification interrupted"))
        if data.get("unavailable") and not active[key]:
            messages.add(("",f"backup {label} · destination unavailable"))
        for name, thresholds in active[key].items():
            if data.get("unavailable"):
                messages.add((name,f"backup {label} · destination unavailable"))
            else:
                latest = data["stacks"].get(name,{}).get("verified")
                if why := stale(latest,thresholds["max_verification_age"],now):
                    messages.add((name,f"verification {label} · {why}"))
            scoped = specific[key,name]
            for op, result in scoped.items():
                if (result.get("state") in FAILED
                        and (result.get("last_attempt") or "") >= (outcomes[op].get("last_success") or "")):
                    messages.add((name,f"{op} {label} {result['state']}"))
            for op in ("prune","gc"):
                newest = max(outcomes[op].get("last_success") or "",scoped.get(op,{}).get("last_success") or "")
                if why := stale(newest,thresholds["max_"+op+"_age"],now):
                    messages.add((name,f"{op} {label} · {why}"))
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
            print(status.safe(f"{label}  {stack or 'host'} · {message}"),file=sys.stderr)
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
