# File:        lib/maintenance.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Sequential retention, reachability and checksum verification.
# SPDX-License-Identifier: 0BSD
"""Use current stack policy to remove points and all retained manifests to protect images."""
from datetime import datetime, timezone
import time

import backup_policy as policy
import backup_run as run
import backup_status as status
import manifests as meta
import receiver as fs
from receiver import require
import repository as repo
from backup_status import size, table
from storage import Layout


def expired(pairs, rules, now, zone=None, *, reasons=None):
    """Newest first. A later rule starts before the last covered calendar period."""
    if reasons is None:
        reasons = {}
    if not any(rules.values()):
        for pair in pairs:
            reasons[pair.name] = "retention disabled" + (" · protected" if pair.data.get("protected") else "")
        return []
    keep = set()
    dates = {}
    confirmed = False
    for pair in pairs:
        require(pair.usable, "Cannot prune a damaged series.")
        data = pair.data
        stamp = meta.parse(data["started"])
        reasons[pair.name] = ["protected"] if data.get("protected") else []
        if stamp > now:
            reasons[pair.name].append("future timestamp")
            continue
        if not confirmed and meta.confirmed(data):
            keep.add(pair.name)
            reasons[pair.name].append("latest confirmed deployment")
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
                reasons[name].append(f"{key}={count}")
            # Consume duplicates through the end of a week, even across month/year boundaries.
            consumed.add(name)
    keep.update(chosen)
    if dates:
        latest = next(iter(dates))
        keep.add(latest)
        if latest not in chosen:
            reasons[latest].append("newest unprotected point")
    for name, rules_used in reasons.items():
        reasons[name] = " · ".join(rules_used) or "outside all retention periods"
    return [p for p in reversed(pairs) if p.name in dates and p.name not in keep]


class Selection:
    """Names are layer-local. Deduplicate physical addresses, not destination names."""
    def __init__(self, root, args):
        self.root = root
        self.only = run.select(root, args.stack).name if getattr(args, "stack", None) else None
        self.stacks = {}
        self.errors = {}
        self.ignored = set()
        self.verbose = getattr(args, "verbose", False)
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
                self.ignored.add(base.name)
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
            if run.candidate(self.root/name):
                self.stacks[name] = run.Stack(self.root/name)
        stack = self.stacks.get(name)
        if name in self.errors:
            raise fs.Refusal(self.errors[name][1])
        if name in self.ignored or stack and (stack.state.ignored or stack.state.values["ignore"]):
            return None, "ignored"
        if not stack:
            return None, "stack not discovered"
        if not stack.policy["enabled"]:
            return None, "enrollment disabled"
        if any(pair.data["stack_path"] != str(stack.base) for pair in pairs):
            return None, "original stack path differs"
        if not any(repo.location(spec) == repo.location(dest.spec)
                   for spec in policy.targets(stack.policy).values()):
            return None, "destination no longer selected"
        if name not in self.validated:
            full, _ = stack.models()
            require(full["name"] == name and full["services"], "Check project identity and services.")
            self.validated[name] = Layout(stack.base, full, stack.state)
        stack.check()
        self.validated[name].check()
        return stack, None


def selected(catalog, only):
    return {name: pairs for name, pairs in catalog.stacks.items() if not only or name == only}


def orphans(catalog, scope, dest, result, *, whole=False):
    active = {}
    frozen, errors = {}, []
    only = None if whole else scope.only
    for name, pairs in selected(catalog, only).items():
        try:
            stack, reason = scope.eligible(name, dest, pairs)
        except Exception as exc:
            stack = None
            reason = status.error(exc)[1] or "invalid stack configuration"
            errors.append(name)
            if not whole or name not in getattr(scope, "reported", set()):
                result.warn(f"{name} · cannot establish retention eligibility. {reason}")
        if stack:
            active[name] = stack
        else:
            count = sum(p.stamp[-1] for p in pairs if p.stamp)
            frozen[name] = dict(points=len(pairs), size=count, reason=reason)
            if not whole or name not in getattr(scope, "reported", set()):
                label = "suspended" if name in errors else "unmanaged"
                points = "point" if len(pairs)==1 else "points"
                print(f"  {name} · retained {len(pairs)} {points} · {size(count)} · {label} · {reason}")
    scope.reported = set(frozen)
    result.data["policy_errors"] = errors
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
    codes = [5] if catalog.errors or result.data["policy_errors"] else []
    removed, rows, details = set(), [], []
    total = 0
    for name, pairs in selected(catalog, scope.only).items():
        if name in catalog.affected:
            result.warn(f"{name} · pruning suspended. Resolve integrity failures and reverify.")
            codes.append(5)
        if name in catalog.affected or name not in active:
            if scope.verbose:
                reason = ("integrity suspension" if name in catalog.affected else
                          result.data["orphans"][name]["reason"])
                for pair in pairs:
                    note = " · protected" if pair.data["protected"] else ""
                    details.append(f"    Keep   {pair.name} · {reason} · {catalog.integrity(pair)['integrity']}{note}")
            continue
        stack = active[name]
        try:
            reasons = {}
            expired_pairs = expired(pairs, stack.policy["retention"], now, reasons=reasons)
            # A later point can preserve every file but lack an image. Keep
            # the last complete deployment, including its verification evidence.
            covered = [p for p in pairs if meta.coverage(p.data) == "complete"
                       and meta.parse(p.data["started"]) <= now]
            safeguards = [next(iter(covered), None),
                          next((p for p in covered if catalog.integrity(p)["integrity"] == "verified"), None),
                          next((p for p in covered if (v := catalog.integrity(p))["integrity"] == "verified"
                                and not v["limitations"]), None)]
            for survivor in safeguards:
                if survivor and survivor in expired_pairs:
                    expired_pairs.remove(survivor)
                    reasons[survivor.name] = "preserve last complete image coverage"
            # A historical-only capture cannot clear an incomplete observation.
            latest = next((p for p in pairs if meta.confirmed(p.data) or meta.unidentified(p.data)), None)
            if latest in expired_pairs:
                expired_pairs.remove(latest)
                reasons[latest.name] = "latest deployed image evidence"
                safeguards.append(latest)
            rows.append((name, len(pairs)-len(expired_pairs), len(expired_pairs),
                         size(sum(p.stamp[-1] for p in expired_pairs))))
            if scope.verbose:
                expired_names = {p.name for p in expired_pairs}
                for pair in pairs:
                    verb = "Expire" if pair.name in expired_names else "Keep"
                    details.append(f"    {verb:<6} {pair.name} · {reasons[pair.name]}")
            # The receiver checks survivors and their images immediately before unlink.
            proofs = {}
            if expired_pairs:
                expiring = {p.name for p in expired_pairs}
                keep = [p for p in pairs if p.name not in expiring]
                for survivor in (keep[0], next((p for p in keep if meta.confirmed(p.data)), None), *safeguards):
                    if survivor:
                        proofs[survivor.name] = survivor.proof()
                        for ident, image in survivor.data["images"].items():
                            if image["archived"]:
                                library = catalog.images[ident]
                                proofs[library.name] = library.proof()
            for pair in expired_pairs:
                stack.check()
                scope.validated[name].check()
                if not result.dry:
                    pair.remove(dest, proofs=proofs)
                removed.add(pair.name)
                total += pair.stamp[-1]
            codes.append(0)
        except Exception as error:
            codes.append(status.failure(name, error))
    if rows:
        print(table(["Stack", "Keep", "Expire", "Reclaimable"], rows, right=(1,2,3)))
    for line in details:
        print(line)
    result.data.update(pruned=len(removed), archive_bytes=total)
    print(f"  {status.count(len(removed),'recovery point')} {'eligible' if result.dry else 'removed'} · {size(total)}")
    if removed:
        codes.append(0)
    return status.combine(codes), removed


def gc(dest, catalog, scope, result, projected):
    orphans(catalog, scope, dest, result, whole=True)
    report_errors(catalog, result)
    require(not catalog.errors, "GC blocked. Review incomplete or unrecognized inventory.")
    references = catalog.references(projected)
    codes = [5] if result.data["policy_errors"] else []
    for stack in sorted(catalog.affected):
        result.warn(f"{stack} · recovery integrity failure. References retained. Review verification.")
        codes.append(5)
    count = total = 0
    for ident, pair in sorted(catalog.images.items()):
        if not pair.usable:
            result.warn(f"{ident} · damaged image. Kept. Resolve and reverify.")
            codes.append(5)
        elif ident not in references:
            if scope.verbose:
                print(f"    Unreferenced · {ident} · {size(pair.stamp[-1])}")
            if not result.dry:
                try:
                    pair.remove(dest, version=catalog.version)
                except Exception as error:
                    codes.append(status.failure(pair.name, error))
                    break  # Any inventory change invalidates remaining reachability decisions.
            codes.append(0)
            count += 1
            total += pair.stamp[-1]
            result.data.update(collected=count, archive_bytes=total)
        elif scope.verbose:
            print(f"    Keep · {ident} · {status.count(len(references[ident]),'reference')}")
    result.data.update(collected=count, archive_bytes=total)
    print(f"  {status.count(count,'unreferenced image pair')} {'eligible' if result.dry else 'removed'} · {size(total)}")
    return status.combine(codes)


def eligibility(pair, age, now):
    if not pair.usable:
        return True, "failed or incomplete"
    if pair.integrity != "verified":
        return True, "no current verification"
    if not age:
        return True, "full verification requested"
    at = meta.parse(pair.verification["last_success"])
    if at > now:
        return True, "future verification timestamp"
    if (now - at).total_seconds() >= age:
        return True, "verification age reached"
    return False, "recent verification at "+meta.local(pair.verification["last_success"])


def due(pair, age, now):
    return eligibility(pair, age, now)[0]


def verify_one(dest, pair, dry, evidence=None):
    """Never conflate interrupted reads with a known checksum or length mismatch."""
    if dry:
        return
    require(not pair.access_error, "Archive not inspectable. Check ownership, access and storage before retrying.")
    if evidence is None:
        evidence = {}
    reason = None
    interrupted = False
    try:
        if not pair.complete:
            reason = "Missing archive or size mismatch."
        else:
            digest = dest.verify(pair.name+".tar.gz", pair.stamp)
            evidence.update(digest)
            if any(pair.data["archive"][key] != digest[key] for key in ("sha256", "size")):
                reason = "SHA-256 or length mismatch."
    except BaseException:
        interrupted = True
        raise
    finally:
        evidence["failure"] = reason
        changed = dict(pair.data, verification=meta.verification(
            meta.utc(), pair.verification, reason, interrupted))
        meta.validate(changed, pair.name)
        try:
            if dest.checked(pair, changed["verification"])["changed"]:
                reason = evidence["failure"] = "Archive changed during verification."
        except Exception:
            if not interrupted:
                raise
            status.warn("Could not record interrupted verification. Check ownership and storage.")
    if reason:
        raise fs.Refusal(reason + " Review this recovery pair before reuse.")


def impacted(ident, references, verbose):
    points = references.get(ident, [])
    names = sorted({p.data["stack"] for p in points})
    if points:
        status.warn(f"Image {ident[7:19]} · {status.count(len(points),'affected recovery point')} across "
                    f"{status.count(len(names),'stack')} · {', '.join(names)}")
        if verbose:
            for point in points:
                print(f"    Affected · {point.name}.json")


def verify(dest, catalog, scope, result, age, now, *, selected_pair=None):
    references = catalog.references()
    if selected_pair:
        pairs = [selected_pair]
    else:
        pairs = [pair for group in selected(catalog, scope.only).values() for pair in group]
    refs = {ident for pair in pairs if pair.data["schema"] == meta.STACK for ident in pair.data["images"]}
    limited = [pair for pair in pairs if pair.data["schema"] == meta.STACK
               and meta.coverage(pair.data) == "incomplete"]
    if limited:
        result.data["image_incomplete"] = len(limited)
        result.warn(f"{status.count(len(limited),'recovery point')} with incomplete image coverage. Checking available archives.")
        if scope.verbose or selected_pair:
            for point in limited:
                for issue in meta.coverage_limits(point.data):
                    print(f"    {point.name} · {issue}")
    if not selected_pair or selected_pair.data["schema"] == meta.STACK:
        pairs.extend(pair for ident, pair in sorted(catalog.images.items())
                     if ident in refs or not (scope.only or selected_pair))
    # A missing manifest cannot be checked or updated. Report separately from failed reads.
    names = {pair.name for pair in pairs} | {meta.library(i) for i in refs}
    relevant = {name+suffix for name in names for suffix in (".json",".tar.gz")}
    problems = {path:reason for path,reason in catalog.errors.items()
                if not selected_pair or path in relevant}
    for path, reason in problems.items():
        result.warn(f"{path} · {reason}")
    result.data["inventory_errors"] = len(problems)
    codes = [5] if problems else []
    for ident in sorted(refs - catalog.images.keys()):
        if any(p.data["images"][ident]["archived"] for p in references[ident] if p.name+".json" in relevant):
            impacted(ident, references, scope.verbose)
    check = []
    for pair in pairs:
        eligible, why = eligibility(pair, age, now)
        if scope.verbose:
            print(f"    {'Check' if eligible else 'Skip ':5} {pair.name}.tar.gz · "
                  f"{size(pair.data['archive']['size'])} · {why}")
        if eligible:
            check.append(pair)
    skipped = len(pairs)-len(check)
    volume = sum(p.stamp[-1] for p in check if p.complete)
    print(f"  {len(check)} eligible · {size(volume)} to read · {skipped} skipped", flush=True)
    if result.dry:
        print("  Preview only. No payload reads or verification updates.")
        return status.combine(codes)
    verified = failed = interrupted = total = 0
    prior = result.data.get("unchecked",{})
    retry = set(prior.get("pairs",[])) if skipped else set()
    try:
        for pair in check:
            evidence = {}
            try:
                verify_one(dest, pair, False, evidence)
                retry.discard(pair.name)
                verified += 1
                codes.append(0)
            except BaseException as error:
                retry.add(pair.name)
                if evidence.get("failure"):
                    failed += 1
                    if pair.data["schema"] == meta.IMAGE:
                        impacted(pair.data["image_id"], references, scope.verbose)
                else:
                    interrupted += 1
                if not isinstance(error, Exception):
                    raise
                codes.append(status.failure(pair.name, error))
            finally:
                total += evidence.get("size", 0)
                if scope.verbose:
                    archive = pair.data["archive"]
                    observed = evidence.get("sha256", "not read")
                    length = evidence.get("size", pair.stamp[-1] if pair.stamp else None)
                    print(f"    {pair.name}.tar.gz\n      Expected   {archive['sha256']} · {archive['size']} B"
                          f"\n      Observed   {observed} · " + (f"{length} B" if length is not None else "unavailable"))
    finally:
        duration = time.monotonic()-result.elapsed
        remaining = len(check)-verified-failed-interrupted
        result.data.update(verified=verified, failed=failed, interrupted=interrupted, skipped=skipped,
                           not_started=remaining, artifacts=len(pairs), bytes_read=total)
        print(f"  {verified} verified · {failed} failed · {interrupted} interrupted · {skipped} skipped"
              + (f" · {remaining} not started" if remaining else ""))
        print(f"  {duration:.2f} s · {size(total)} read" + (" (completed reads)" if interrupted else ""))
    # Unrelated recent archives need not be rehashed to prove a known repair.
    # Unknown scope or extensive damage still needs a complete pass.
    if not problems and (not skipped or not prior or prior.get("pairs")):
        if not retry:
            result.data.pop("unchecked",None)
        elif not selected_pair and len(retry) <= 512:
            result.data["retry_pairs"] = sorted(retry)
    return status.combine(codes)


def main(root, args):
    scope = Selection(root, args)
    codes = []
    for name, (code, why) in scope.errors.items():
        status.warn(f"{name} · {why}")
        codes.append(code)
    actions = [args.action] + (["gc"] if getattr(args, "gc", False) else [])
    title = "Verification" if args.action == "verify" else "Maintenance"
    print("Docker Kit · " + title + (" Preview" if args.dry_run else ""))
    now = datetime.now(timezone.utc)
    for index,(dest, names) in enumerate(scope):
        projected = set()
        total = 0
        scope.reported = set()
        print(f"\n  Destination         {', '.join(names)} · {dest.label}", flush=True)
        if args.action == "prune":
            print(f"  Pruning scope       {scope.only or 'All enrolled stacks'}")
        if "gc" in actions:
            print("  Garbage collection  Entire destination")
        print()
        for action in actions:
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
                total += result.data.get("archive_bytes", 0)
                codes.append(result.finish(code, "Review affected artifacts and storage." if code else None))
            except BaseException as error:
                code, reason = status.error(error)
                result.finish(code, reason)
                if not isinstance(error, Exception):
                    # An unstarted remainder still needs a batch-level alert.
                    args.failure_recorded = index+1 == len(scope.destinations) and action == actions[-1]
                    raise
                codes.append(status.failure(dest.label, error))
        if args.action != "verify":
            summary = "Estimated reclaimable space" if args.dry_run else "Removed archive bytes"
            print(f"\n  {summary}    {size(total)} · filesystem space recovered may differ.")
    return status.combine(codes)
