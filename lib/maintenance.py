# File:        lib/maintenance.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Sequential retention, reachability and checksum verification.
# SPDX-License-Identifier: 0BSD
"""Use current stack policy to remove points and all retained manifests to protect images."""
from datetime import datetime, timezone
from pathlib import Path
import time

import backup_policy as policy
import backup_run as run
import backup_status as status
import manifests as meta
import receiver as fs
from receiver import require
import repository as repo
from stack_archive import iec
from storage import Layout


def expired(pairs, rules, now, zone=None):
    """Newest first. A later rule starts before the last covered calendar period."""
    if not any(rules.values()):
        return []
    keep = set()
    dates = {}
    confirmed = False
    for pair in pairs:
        require(pair.usable, "Cannot prune a damaged series.")
        data = pair.data
        stamp = meta.parse(data["started"])
        if stamp > now:
            continue
        if not confirmed and meta.confirmed(data):
            keep.add(pair.name)
            confirmed = True
        if not data.get("protected"):
            dates[pair.name] = stamp.astimezone(zone)
    periods = {
        "keep_last": lambda d: d.timestamp(),
        "keep_hourly": lambda d: (d.date(), d.hour),
        "keep_daily": lambda d: d.date(),
        "keep_weekly": lambda d: d.isocalendar()[:2],
        "keep_monthly": lambda d: (d.year, d.month),
        "keep_yearly": lambda d: d.year,
    }
    chosen, consumed = set(), set()
    for key, period in periods.items():
        count = rules[key]
        if not count:
            continue
        covered = {period(dates[name]) for name in chosen}
        buckets = set()
        for name, stamp in dates.items():
            if name in consumed or period(stamp) in covered:
                continue
            if period(stamp) not in buckets:
                if len(buckets) == count:
                    break
                buckets.add(period(stamp))
                chosen.add(name)
            # Consume duplicates through the end of a week, even across month/year boundaries.
            consumed.add(name)
    keep.update(chosen)
    if dates:
        keep.add(next(iter(dates)))
    return [p for p in reversed(pairs) if p.name in dates and p.name not in keep]


class Selection:
    """Names are layer-local. Deduplicate physical addresses, not destination names."""
    def __init__(self, root, args):
        self.root = root
        self.only = run.select(root, args.stack).name if getattr(args, "stack", None) else None
        self.stacks = {}
        self.errors = {}
        self.destinations = {}
        self.names = {}
        sources = [] if self.only else [run.host().values["backup"]]
        paths = [run.select(root, args.stack)] if self.only else run.discover(root)
        for base in paths:
            try:
                stack = run.Stack(base)
            except Exception as exc:
                if self.only and (base.exists() or "/" in args.stack or args.stack == "."):
                    raise
                if self.only:
                    # Allow named orphan inventory, but never assign a missing policy.
                    sources.append(run.host().values["backup"])
                else:
                    self.errors[base.name] = status.error(exc)
                continue
            if stack.state.ignored and not self.only:
                continue
            self.stacks[base.name] = stack
            sources.append(stack.policy)
        wanted = set(args.target or ["all"])
        if "all" in wanted and len(wanted) > 1:
            raise ValueError("Specify all by itself.")
        matched = set()
        guards = {}
        for source in sources:
            for name, spec in policy.targets(source, inventory=True).items():
                key = repo.location(spec)
                guards.setdefault(key, set()).add(spec.get("require_mount"))
                if "all" not in wanted and name not in wanted and not ("default" in wanted and spec.get("default")):
                    continue
                matched.add(name)
                self.destinations[key] = repo.Repository(spec)
                self.names.setdefault(key, set()).add(name)
        if any(len(guards[key]) > 1 for key in self.destinations):
            raise ValueError("Conflicting mount safeguards for the same destination. Review stack overrides.")
        if wanted - {"all", "default"} - matched:
            raise ValueError("Unknown destination. Check the selected policy.")
        if not self.destinations and (args.target or args.action not in ("status", "list")):
            raise ValueError("No destinations selected. Check docker-backup setup --host.")
        self.validated = {}

    def __iter__(self):
        for key in sorted(self.destinations):
            yield self.destinations[key], sorted(self.names[key])

    def eligible(self, name, dest, pairs):
        if self.only and name != self.only and name not in self.stacks:
            # Combined scoped prune + GC still observes the entire repository.
            try:
                self.stacks[name] = run.Stack(self.root/name)
            except Exception:
                return None
        stack = self.stacks.get(name)
        if not stack or stack.state.values["ignore"] or not stack.policy["enabled"]:
            return None
        if any(pair.data["stack_path"] != str(stack.base) for pair in pairs):
            return None
        try:
            if not any(repo.location(spec) == repo.location(dest.spec)
                       for spec in policy.targets(stack.policy).values()):
                return None
            if name not in self.validated:
                self.validated[name] = False
                full, _ = stack.models()
                if full["name"] == name and full["services"]:
                    self.validated[name] = Layout(stack.base, full, stack.state)
            stack.check()
            if self.validated[name]:
                self.validated[name].check()
                return stack
        except Exception:
            return None


def selected(catalog, only):
    return {name: pairs for name, pairs in catalog.stacks.items() if not only or name == only}


def orphans(catalog, scope, dest, result, *, whole=False):
    active = {}
    frozen = {}
    only = None if whole else scope.only
    for name, pairs in selected(catalog, only).items():
        stack = scope.eligible(name, dest, pairs)
        if stack:
            active[name] = stack
        else:
            size = sum(p.stamp[-1] for p in pairs if p.stamp)
            frozen[name] = dict(points=len(pairs), size=size)
            result.warn(f"{name} · retained {len(pairs)} orphaned or inactive point(s), {iec(size)}. "
                        "Check enrollment, configuration, path and target selection.")
    inspected = active.keys() | frozen.keys()
    if only and not catalog.errors:
        inspected.add(only)
    if catalog.errors:
        for name, previous in result.data.get("orphans", {}).items():
            if name not in inspected:
                frozen[name] = previous
                inspected.add(name)
    result.data.update(orphans=frozen, inspected=sorted(inspected), observed_ns=time.time_ns(),
                       full_inventory=not only and not catalog.errors)
    return active


def report_errors(catalog, result):
    for path, reason in catalog.errors.items():
        result.warn(f"{path} · {reason}")
    result.data["inventory_errors"] = len(catalog.errors)


def prune(dest, catalog, scope, result, now):
    active = orphans(catalog, scope, dest, result)
    report_errors(catalog, result)
    codes = [5] if catalog.errors else []
    removed = set()
    for name, pairs in selected(catalog, scope.only).items():
        if name in catalog.affected:
            result.warn(f"{name} · pruning suspended. Resolve integrity failures and reverify.")
            codes.append(5)
            continue
        if name not in active:
            continue
        stack = active[name]
        try:
            expired_pairs = expired(pairs, stack.policy["retention"], now)
            print(f"  {name} · keep {len(pairs)-len(expired_pairs)} · expire {len(expired_pairs)}")
            # Pin a surviving successful point and the last confirmed deployment.
            # The receiver checks both plus their archived images immediately before unlink.
            proofs = {}
            if expired_pairs:
                expiring = {p.name for p in expired_pairs}
                keep = [p for p in pairs if p.name not in expiring]
                for survivor in (keep[0], next((p for p in keep if meta.confirmed(p.data)), None)):
                    if survivor:
                        proofs[survivor.name] = survivor.proof()
                        for ident, image in survivor.data["images"].items():
                            if image["archived"]:
                                library = catalog.images[ident]
                                proofs[library.name] = library.proof()
            for pair in expired_pairs:
                stack.check()
                scope.validated[name].check()
                print(f"    {pair.name} · {iec(pair.stamp[-1])}")
                if not result.dry:
                    pair.remove(dest, proofs=proofs)
                removed.add(pair.name)
            codes.append(0)
        except Exception as error:
            codes.append(status.failure(name, error))
    result.data["pruned"] = len(removed)
    if removed:
        codes.append(0)
    return status.combine(codes), removed


def gc(dest, catalog, scope, result, projected):
    orphans(catalog, scope, dest, result, whole=True)
    report_errors(catalog, result)
    require(not catalog.errors, "GC blocked. Review incomplete or unrecognized inventory.")
    references = {ident for pairs in catalog.stacks.values() for pair in pairs if pair.name not in projected
                  for ident in pair.data["images"]}
    codes = []
    count = 0
    for ident, pair in sorted(catalog.images.items()):
        if not pair.usable:
            result.warn(f"{ident} · damaged image. Kept. Resolve and reverify.")
            codes.append(5)
        elif ident not in references:
            print(f"  Unreferenced · {ident} · {iec(pair.stamp[-1])}")
            if not result.dry:
                try:
                    pair.remove(dest, version=catalog.version)
                except Exception as error:
                    codes.append(status.failure(pair.name, error))
                    break  # Any inventory change invalidates remaining reachability decisions.
            codes.append(0)
            count += 1
            result.data["collected"] = count
    result.data["collected"] = count
    print(f"  {count} unreferenced image pair(s) " + ("eligible" if result.dry else "removed"))
    return status.combine(codes)


def due(pair, age, now):
    result = pair.verification
    return (not age or not pair.usable or result.get("result") != "passed"
            or (now - meta.parse(result["last_success"])).total_seconds() >= age
            or meta.parse(result["last_success"]) > now)


def verify_one(dest, pair, dry):
    """Never conflate interrupted reads with a known checksum or length mismatch."""
    reason = None
    interrupted = False
    try:
        if not pair.complete:
            reason = "Missing archive or size mismatch."
        else:
            digest = dest.verify(pair.name+".tar.gz", pair.stamp)
            if any(pair.data["archive"][key] != digest[key] for key in ("sha256", "size")):
                reason = "SHA-256 or length mismatch."
    except BaseException:
        interrupted = True
        raise
    finally:
        if not dry:
            changed = dict(pair.data, verification=meta.verification(
                meta.utc(), pair.verification, reason, interrupted))
            meta.validate(changed, pair.name)
            try:
                dest.checked(pair, changed["verification"])
            except Exception:
                if not interrupted:
                    raise
                status.warn("Could not record interrupted verification. Check ownership and storage.")
    if reason:
        raise fs.Refusal(reason + " Review this recovery pair before reuse.")


def verify(dest, catalog, scope, result, age, now):
    report_errors(catalog, result)
    codes = [5] if catalog.errors else []
    pairs = [pair for group in selected(catalog, scope.only).values() for pair in group]
    refs = {ident for pair in pairs for ident in pair.data["images"]}
    pairs.extend(pair for ident, pair in sorted(catalog.images.items()) if not scope.only or ident in refs)
    count = 0
    for pair in pairs:
        if not due(pair, age, now):
            continue
        print(f"  Checking {pair.name} · {iec(pair.data['archive']['size'])}", flush=True)
        try:
            verify_one(dest, pair, result.dry)
            count += 1
            codes.append(0)
        except Exception as error:
            codes.append(status.failure(pair.name, error))
    result.data.update(verified=count, artifacts=len(pairs))
    print(f"  {count} verified · {len(pairs)} selected")
    return status.combine(codes)


def main(root, args):
    scope = Selection(root, args)
    codes = []
    for name, (code, why) in scope.errors.items():
        status.warn(f"{name} · {why}")
        codes.append(code)
    actions = [args.action] + (["gc"] if getattr(args, "gc", False) else [])
    if args.dry_run:
        print("Dry run · no deletion, writes or timestamp updates.")
    now = datetime.now(timezone.utc)
    for dest, names in scope:
        projected = set()
        for action in actions:
            print(f"\n{action.capitalize()} · {', '.join(names)} · {dest.label}", flush=True)
            result = status.Attempt(action, args.dry_run, stack=scope.only if action != "gc" else None,
                                    destination=dest, names=names)
            try:
                dest.preflight()
                catalog = meta.Catalog(dest, concurrent=action=="verify")
                if action == "prune":
                    code, projected = prune(dest, catalog, scope, result, now)
                elif action == "gc":
                    code = gc(dest, catalog, scope, result, projected if args.dry_run else set())
                else:
                    code = verify(dest, catalog, scope, result, args.older_than, now)
                codes.append(result.finish(code, "Review affected artifacts and storage." if code else None))
            except BaseException as error:
                code, reason = status.error(error)
                result.finish(code, reason)
                if not isinstance(error, Exception):
                    raise
                codes.append(status.failure(dest.label, error))
    return status.combine(codes)
