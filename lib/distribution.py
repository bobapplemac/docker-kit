# File:        lib/distribution.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Per-destination preflight, capacity and manifest-last publication.
# SPDX-License-Identifier: 0BSD
"""One capture, independent outcomes. Missing live images eliminate a target before downtime."""
from dataclasses import dataclass, field
from pathlib import Path
import time

import backup_policy as policy
import backup_status as status
import images
import manifests as meta
import native
import receiver as fs
import repository as repo
import stack_archive as archive
from receiver import Refusal, require
from stack_archive import iec


@dataclass
class Target:
    name: str
    dest: repo.Repository
    result: status.Attempt
    catalog: meta.Catalog | None = None
    images: dict = field(default_factory=dict)
    needed: dict = field(default_factory=dict)
    proofs: dict = field(default_factory=dict)

    def fail(self, exc):
        self.result.finish(status.failure(self.name, exc), status.error(exc)[1])

    def check(self, needed, minimum=0):
        info = self.dest.request("preflight", probe=False, proofs=self.proofs,
                                 stack=self.result.data["stack"])
        require(needed+minimum <= info["available"] and
                repo.space(info, needed, self.dest.spec.get("min_free_space", policy.RESERVE)),
                f"Insufficient capacity at {self.name}. Need {iec(needed)} plus reserve, "
                f"{iec(info['available'])} available.")
        self.dest.info = info
        return info


def group(destinations):
    selected = {}
    for name, spec in destinations.items():
        location = repo.location(spec)
        if location in selected:
            label, saved = selected[location]
            if (spec.get("min_free_space", policy.RESERVE) != saved.get("min_free_space", policy.RESERVE)
                    or spec.get("require_mount") != saved.get("require_mount")):
                raise ValueError("Aliases of one destination must use the same safeguards.")
            name = label+", "+name
        selected[location] = name, spec
    return list(selected.values())


class Distribution:
    def __init__(self, stack, args, attempt):
        self.stack = stack
        self.args = args
        self.attempt = attempt
        self.name = meta.point(stack.base.name, attempt.data["started"])
        self.targets = []
        selected = policy.targets(stack.policy, args.target)
        locations = {repo.location(spec) for spec in selected.values()}
        group({name:spec for name,spec in stack.policy["destinations"].items() if repo.location(spec) in locations})
        for name, spec in group(selected):
            dest = repo.Repository(spec)
            print(f"  {name} · {dest.label}")
            self.targets.append(Target(name, dest, status.Attempt("backup", args.dry_run, stack.base.name,
                                                                dest, names=name.split(", "))))
        attempt.data["destinations"] = [target.dest.label for target in self.targets]

    @property
    def viable(self):
        return [item for item in self.targets if item.result.result is None]

    def close(self, error=None):
        for item in self.viable:
            code, reason = status.error(error) if error else (1, "Backup did not complete.")
            item.result.finish(code, reason)
        return status.combine([item.result.result for item in self.targets])

    def preflight(self, layout):
        # Staging is common to all selected targets. Record its failures on each
        # attempt, including when a previous run to that target succeeded.
        self.stage = repo.Stage(self.stack.policy["staging"])
        info = self.stage.before
        layout.separate(info)
        # Staging never grants authority to create or write a destination, including an
        # unselected one. Compare the projected backing path before any probes.
        for spec in self.stack.policy["destinations"].values():
            if spec.get("ssh"):
                continue
            path = Path(spec["path"])
            if path == self.stage.root:
                shared = repo.Repository(spec)
                shared.preflight()
                self.stage.shared = shared
            else:
                require(not path.is_relative_to(self.stage.root) and not self.stage.root.is_relative_to(path),
                        "Review staging overlap with a repository.")
                try:
                    with fs.folder(path, nearest=True) as (fd, current):
                        other = repo.projected(path, fs.facts(fd, current))
                except (OSError, ValueError):
                    # An inaccessible unrelated target may still be dropped independently.
                    continue
                require(not repo.overlap(info, other), "Staging aliases a configured repository.")
        used = []
        for item in self.viable:
            dest = item.dest
            try:
                details = dest.preflight()
                if not dest.host:
                    layout.separate(details)
                    if repo.overlap(info, details):
                        require(dest.path == str(self.stage.root), "Review staging overlap with a repository.")
                        require(self.stage.shared is not None, "Shared destination not confirmed.")
                    require(not any(repo.overlap(details, other) for other in used),
                            "Overlapping or aliased repositories. Select one name.")
                    used.append(details)
                dest.request("preflight", probe=not self.args.dry_run, stack=self.stack.base.name)
                item.catalog = meta.Catalog(dest)
                require(item.catalog.vacant(self.name), "Recovery point already exists. Review the UTC timestamp.")
                if item.catalog.errors:
                    item.result.warn(f"{item.name} has existing inventory errors. Run docker-backup verify.")
            except (OSError, ValueError) as error:
                item.fail(error)
        require(self.viable, "No eligible destination. No containers stopped.")

    def plan_images(self, deployment):
        self.services, self.evidence, self.current = images.collect(
            self.stack.base, deployment.full, deployment.rows, [i.catalog for i in self.viable], self.attempt.warn)
        self.local = self.evidence
        self.copies = {}
        if not self.current:
            try:
                self.local = images.inspect(self.evidence)
            except (OSError, native.Failure, Refusal):
                self.local = {}
        for ident, fact in self.evidence.items():
            for item in self.viable:
                data = item.images[ident] = dict(fact, archived=False)
                pair = item.catalog.images.get(ident)
                if pair and pair.usable and fact.get("platform") == pair.data["platform"]:
                    self.copies.setdefault(ident, (item.dest, pair))
                    item.proofs[pair.name] = pair.proof()
                    data["archived"] = True
                elif not item.catalog.vacant(meta.library(ident)):
                    if self.current:
                        item.fail(Refusal("Existing image pair incomplete, damaged or inconsistent. Review manually."))
                    else:
                        item.result.warn(f"Historical image {ident} cannot be verified. Existing artifacts left intact.")
                else:
                    item.needed[ident] = archive.estimate(fact.get("image_size", 0), 256)
            if not self.current and ident not in self.local:
                for item in self.viable:
                    if ident not in item.needed:
                        continue
                    if ident in self.copies:
                        item.needed[ident] = self.copies[ident][1].data["archive"]["size"]
                    else:
                        del item.needed[ident]
                        self.attempt.warn(f"Historical image unavailable: {ident}. Filesystem backup only for this image.")
        require(self.viable, "Cannot safely archive deployed images at any destination.")

    def capacity(self, inventory, before_images=False, *, report=print):
        # Charge every destination on a filesystem, the largest simultaneous stage
        # artifact and the strictest reserve. A failed target does not consume space.
        staged = self.stage.inspect() if before_images else self.stage.check()
        reserve = policy.reserve(self.stage.spec["min_free_space"], staged["total"])
        stage_key = ("", staged["identity"][1])
        need = inventory.estimate
        require(need + reserve <= staged["available"],
                f"Insufficient staging space. Need {status.size(need)} plus {status.size(reserve)} reserve,"
                f" {status.size(staged['available'])} available.")
        ledger = {stage_key:(0, reserve)}
        # Add a target's missing-image cost only if accepting that target. Otherwise
        # one oversized image could disqualify an independent, complete library.
        for item in self.viable:
            try:
                total = inventory.estimate + sum(item.needed.values())
                info = item.dest.info if before_images else item.check(total)
                key = item.dest.host, info["identity"][1]
                used, limit = ledger.get(key, (0, 0))
                limit = max(limit, policy.reserve(item.dest.spec.get("min_free_space", policy.RESERVE), info["total"]))

                def fits(estimate, peak):
                    if key == stage_key:
                        return used + estimate + peak + limit <= min(staged["available"], info["available"])
                    return (used + estimate + limit <= info["available"]
                            and sum(ledger[stage_key]) + peak <= staged["available"])

                peak = max(need, max(item.needed.values(), default=0))
                if not self.current and item.needed and not fits(total, peak):
                    item.result.warn("Historical images do not fit within reserve. Keeping filesystem coverage.")
                    item.needed.clear()
                    total, peak = inventory.estimate, need
                if before_images:
                    count = len(item.needed)
                    report(f"  {item.name} · {status.size(total)} estimated · {status.size(info['available'])} available"
                           f" · {status.size(limit)} reserve · {count} image{'s' if count != 1 else ''} to add"
                           f" ({status.size(sum(item.needed.values()))})")
                require(fits(total, peak), "Insufficient combined space including reserves.")
                ledger[key] = used+total, limit
                need = peak
            except (OSError, ValueError) as error:
                item.fail(error)
        if before_images:
            report(f"  Staging · {status.size(need)} estimated · {status.size(staged['available'])} available"
                   f" · {status.size(ledger[stage_key][1])} reserve")
        require(self.viable, "No destination has sufficient verified space.")

    def minimum(self, host, info):
        # Defend the strictest reserve on a shared device even when free space changes.
        device = info["identity"][1]
        reserves = [policy.reserve(t.dest.spec.get("min_free_space", policy.RESERVE), info["total"])
                    for t in self.viable if t.dest.host == host and t.dest.info["identity"][1] == device]
        if not host and self.stage.before["identity"][1] == device:
            reserves.append(policy.reserve(self.stage.spec["min_free_space"], info["total"]))
        return max(reserves, default=0)

    def writing(self, item, size, work):
        staged = work.check()
        require(staged["available"] >= self.minimum("", staged), "Staging reserve exhausted.")
        item.check(size + fs.MAX_JSON, self.minimum(item.dest.host, item.dest.info))

    def stage_image(self, work, ident):
        if ident in self.local:
            return images.export(work, ident, self.local[ident], self.stack.policy["compression"])
        source, pair = self.copies[ident]
        path = work.path/"image.tar.gz"
        with repo.stream(source.host, Path(source.path)/(pair.name+".tar.gz"), pair.stamp) as stream, (
                path.open("xb")) as out:
            fs.digest(stream, out, pair.stamp[-1])
        with path.open("rb") as src:
            digest = images.inspect_archive(src, ident, pair.data["platform"])
        require(all(pair.data["archive"][k] == v for k,v in digest.items()), "Historical image checksum failed.")
        return path, meta.image_record(ident, digest, {k:pair.data[k] for k in
                                                      ("created", "image_size", "repository_digests", "platform")})

    def deliver_images(self, work):
        for ident in sorted(self.evidence):
            pending = [item for item in self.viable if ident in item.needed]
            if not pending:
                continue
            print(f"  Saving {ident}", flush=True)
            try:
                needed = max(item.needed[ident] for item in pending)
                staged = work.check()
                require(needed + self.minimum("", staged) <= staged["available"],
                        "Staging space changed before image export.")
                path, record = self.stage_image(work, ident)
                name = meta.validate(record)
                for item in pending:
                    try:
                        self.writing(item, record["archive"]["size"], work)
                        with repo.publishing(item.dest, name):
                            stamp = item.dest.publish(name+".tar.gz", path, record["archive"])
                            item.dest.commit_pair(name, record, stamp)
                        item.proofs[name] = stamp, fs.fingerprint(record)
                        item.images[ident]["archived"] = True
                        print(f"  {item.name} · image verified")
                    except (OSError, ValueError) as error:
                        if self.current:
                            item.fail(error)
                        else:
                            item.result.warn("Historical image could not be published or verified.")
            except Exception as error:
                work.check()
                if self.current:
                    for item in pending:
                        item.fail(error)
                else:
                    self.attempt.warn("Historical image unavailable. " + status.error(error)[1])
            finally:
                work.check()
                (work.path/"image.tar.gz").unlink(missing_ok=True)
                for item in pending:
                    item.needed.pop(ident)
            require(self.viable, "No target has all mandatory current images.")
        for item in self.viable:
            require(not self.current or all(v["archived"] for v in item.images.values()),
                    "Missing a required current image. Refusing downtime.")

    def publish(self, work, stats, inventory, deployment, mode):
        for item in self.viable:
            try:
                self.writing(item, stats["size"], work)
                data = meta.stack_record(self.stack.base, self.attempt.data["started"],
                    time.monotonic()-self.attempt.elapsed, stats, deployment.compose, inventory.storage,
                    deployment.layout.excluded, self.services, item.images, mode=mode,
                    protected=self.args.protect, note=self.args.note)
                data["tags"] = self.stack.policy["tags"]
                meta.validate(data, self.name)
                with repo.publishing(item.dest, self.name):
                    stamp = item.dest.publish(self.name+".tar.gz", work.path/"stack.tar.gz", stats)
                    data.update(completed=meta.utc())
                    data.update(completed_local=meta.local(data["completed"]), verification=meta.verification(data["completed"]),
                                duration_seconds=int(time.monotonic()-self.attempt.elapsed))
                    item.dest.commit_pair(self.name, data, stamp, item.proofs)
                item.result.finish(0, size=stats["size"], uncompressed_size=stats["uncompressed_size"],
                                   manifest=self.name+".json")
                print(f"  {item.name} · verified · {item.dest.label}/{self.name}.json")
            except (OSError, ValueError) as error:
                item.fail(error)
