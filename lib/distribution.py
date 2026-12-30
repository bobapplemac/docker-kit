# File:        lib/distribution.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Per-destination preflight, capacity and manifest-last publication.
# SPDX-License-Identifier: 0BSD
"""One capture, independent outcomes. Reserve mandatory stack data before supplementary images."""
from dataclasses import dataclass, field
from pathlib import Path
import time
import subprocess
import tarfile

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

    def omit(self, ident, reason):
        self.needed.pop(ident, None)
        self.proofs.pop(meta.library(ident), None)
        self.images[ident].update(archived=False, limitation=reason)
        self.result.warn(f"{self.name} · image {ident[7:19]} · {meta.IMAGE_LIMITS[reason]}.")

    def fail(self, exc):
        self.result.finish(status.failure(self.name, exc), status.error(exc)[1])

    def check(self, needed, minimum=0):
        def preflight(proofs):
            return self.dest.request("preflight", probe=False, proofs=proofs, stack=self.result.data["stack"])

        try:
            info = preflight(self.proofs)
        except (OSError, ValueError):
            if not self.proofs:
                raise
            preflight({})  # A repository or stack failure stays mandatory.
            catalog = meta.Catalog(self.dest)
            before = len(self.proofs)
            for ident, data in self.images.items():
                if not data["archived"]:
                    continue
                pair = catalog.images.get(ident)
                if not pair or not pair.usable:
                    self.omit(ident, "damaged")
                elif pair.integrity != "verified" or pair.proof() != self.proofs[pair.name]:
                    self.omit(ident, "unverified")
            if before == len(self.proofs):
                raise
            info = preflight(self.proofs)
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
        self.local = {k:v for k,v in self.evidence.items() if "image_size" in v and "created" in v}
        if not self.current:
            try:
                self.local = images.inspect(self.evidence)
            except (OSError, native.Failure, Refusal):
                self.local = {}
            # A historical ID may resolve to a different child of the same index.
            for ident, previous in self.evidence.items():
                if ident in self.local:
                    if (not meta.agrees(previous, self.local[ident])
                            or "platform" not in previous and self.local[ident].get("index")):
                        del self.local[ident]
                    elif "selected_manifest" in previous:
                        self.local[ident]["selected_manifest"] = previous["selected_manifest"]
        self.copies = {}
        for name, service in self.services.items():
            if service.get("unidentified"):
                self.attempt.warn(f"{name} · deployed image ID unidentified. Exact offline recovery incomplete.")
        for ident, fact in self.evidence.items():
            copies = self.copies[ident] = []
            # Without deployed child evidence, an index alone cannot choose
            # between conflicting libraries or establish its selected child.
            choices = [p.data for t in self.viable if (p := t.catalog.images.get(ident)) and p.usable]
            ambiguous = (fact.get("platform_uncertain") or fact.get("limitation") == "platform"
                         or "platform" not in fact and len({p["platform"] for p in choices}) > 1
                         or "selected_manifest" not in fact and any(
                             p.get("selected_manifest", ident) != ident for p in choices))
            for item in self.viable:
                data = item.images[ident] = dict(images.image_fields(fact), archived=False)
                pair = item.catalog.images.get(ident)
                if ambiguous:
                    item.omit(ident, "platform")
                elif pair and pair.usable:
                    if not meta.agrees(data, pair.data):
                        item.omit(ident, "platform")
                        continue
                    if pair.integrity != "verified":
                        item.omit(ident, "unverified")
                        continue
                    copies.append((item, pair))
                    item.proofs[pair.name] = pair.proof()
                    data.update(images.image_fields(pair.data), archived=True)
                    print(f"  {item.name} · {ident[7:19]} already archived")
                elif not item.catalog.vacant(meta.library(ident)):
                    item.omit(ident, "damaged")
                else:
                    item.needed[ident] = 0
            copies.sort(key=lambda entry:entry[1].stamp[-1])
            for item in self.viable:
                if ident not in item.needed:
                    continue
                if copies:
                    item.needed[ident] = copies[0][1].data["archive"]["size"]
                elif ident in self.local:
                    item.needed[ident] = archive.estimate(self.local[ident]["image_size"], 256)
                else:
                    item.omit(ident, "unavailable")

    def capacity(self, inventory, before_images=False, *, report=print):
        # The stack is mandatory on every eligible target. Image publication
        # waits until the verified stack is already on staging at its real size.
        staged = self.stage.inspect() if before_images else self.stage.check()
        reserve = policy.reserve(self.stage.spec["min_free_space"], staged["total"])
        stage_key = ("", staged["identity"][1])
        need = inventory.estimate
        require(need + reserve <= staged["available"],
                f"Insufficient staging space. Need {status.size(need)} plus {status.size(reserve)} reserve,"
                f" {status.size(staged['available'])} available.")
        ledger = {stage_key:(need, reserve, staged["available"])}
        for item in self.viable:
            try:
                info = item.dest.info if before_images else item.check(need)
                key = item.dest.host, info["identity"][1]
                used, limit, free = ledger.get(key, (0, 0, info["available"]))
                limit = max(limit, policy.reserve(item.dest.spec.get("min_free_space", policy.RESERVE), info["total"]))
                free = min(free, info["available"])
                require(used + need + limit <= free, "Insufficient combined space including reserves.")
                ledger[key] = used + need, limit, free
                if before_images:
                    count = len(item.needed)
                    report(f"  {item.name} · {status.size(need)} estimated · {status.size(info['available'])} available"
                           f" · {status.size(limit)} reserve · {count} image{'s' if count != 1 else ''} to add"
                           f" ({status.size(sum(item.needed.values()))}, best effort)")
            except (OSError, ValueError) as error:
                item.fail(error)
        if before_images:
            report(f"  Staging · {status.size(need)} estimated · {status.size(staged['available'])} available"
                   f" · {status.size(ledger[stage_key][1])} reserve")
            # Forecast only. Recompute from live free space before every write.
            for item in self.viable:
                key = item.dest.host, item.dest.info["identity"][1]
                for device in {key, stage_key}:
                    used, limit, free = ledger[device]
                    cost = sum(n + fs.MAX_JSON for n in item.needed.values()) if device == key else 0
                    peak = max(item.needed.values(), default=0) if device == stage_key else 0
                    if used + limit + cost + peak > free:
                        item.result.warn(f"{item.name} · images may not fit after reserving stack space.")
                        break
        require(self.viable, "No destination has sufficient verified space.")

    def minimum(self, host, info, *, for_images=False):
        device = info["identity"][1]
        targets = [t for t in self.targets if (t.result.result is None or t.result.data.get("data_preserved"))
                   and t.dest.host == host and t.dest.info and t.dest.info["identity"][1] == device]
        reserves = [policy.reserve(t.dest.spec.get("min_free_space", policy.RESERVE), info["total"]) for t in targets]
        if not host and self.stage.before["identity"][1] == device:
            reserves.append(policy.reserve(self.stage.spec["min_free_space"], info["total"]))
        pending = sum(t.result.result is None for t in targets)
        return max(reserves, default=0) + (self.stack_cost * pending if for_images else 0)

    def writing(self, item, size, work, *, image=False):
        staged = work.check()
        require(staged["available"] >= self.minimum("", staged, for_images=image), "Staging reserve exhausted.")
        item.check(size + fs.MAX_JSON, self.minimum(item.dest.host, item.dest.info, for_images=image))

    def check_legacy(self, ident):
        # A v1 library predating selected-manifest evidence can be used when
        # the bytes prove it contains this replica's actual platform child.
        selected = self.evidence[ident].get("selected_manifest")
        unqualified = "platform" not in self.evidence[ident]
        for source, pair in self.copies[ident]:
            if (not selected and not unqualified) or pair.data.get("selected_manifest") or pair.name not in source.proofs:
                continue
            try:
                with repo.stream(source.dest.host, Path(source.dest.path)/(pair.name+".tar.gz"), pair.stamp) as stream:
                    digest = images.inspect_archive(stream, ident, pair.data["platform"], selected,
                                                    require_single=unqualified)
                    require(all(pair.data["archive"][k] == v for k,v in digest.items()), "Image checksum failed.")
            except (OSError, ValueError):
                # Distinguish a valid archive for another child from damaged bytes.
                import maintenance
                evidence = {}
                try:
                    maintenance.verify_one(source.dest, pair, False, evidence)
                except (OSError, ValueError):
                    source.omit(ident, "damaged" if evidence.get("failure") else "unverified")
                else:
                    source.omit(ident, "platform")

    def stage_image(self, work, ident, budget):
        for source, pair in self.copies[ident]:
            if pair.stamp[-1] > budget or pair.name not in source.proofs:
                continue
            path = work.path/"image.tar.gz"
            damage = None
            try:
                source.check(0)
                if pair.name not in source.proofs:
                    continue
                with path.open("xb") as out, repo.stream(
                        source.dest.host, Path(source.dest.path)/(pair.name+".tar.gz"), pair.stamp) as stream:
                    digest = fs.digest(stream, out, pair.stamp[-1])
                if not all(pair.data["archive"][k] == v for k,v in digest.items()):
                    damage = "SHA-256 or length mismatch during image reuse."
                    raise Refusal(damage)
                with path.open("rb") as src:
                    selected = source.images[ident].get("selected_manifest")
                    try:
                        require(images.inspect_archive(src, ident, pair.data["platform"], selected) == digest,
                                "Staged image changed.")
                    except ValueError:
                        source.omit(ident, "unverified")
                        raise
                return path, meta.image_record(ident, digest, images.image_fields(source.images[ident]))
            except (OSError, ValueError, EOFError, tarfile.TarError):
                # An independent staging/transport outage does not invalidate
                # a verified source. Its proof is rechecked before publication.
                work.check()
                path.unlink(missing_ok=True)
                if damage:
                    source.omit(ident, "damaged")
                    try:
                        source.dest.checked(pair, meta.verification(meta.utc(), pair.verification, reason=damage))
                    except (OSError, ValueError):
                        source.result.warn("Could not record image corruption. Suspend pruning and verify the library.")
        if ident not in self.local:
            raise Refusal("Cannot verify a source for the shared image.")
        return images.export(work, ident, self.local[ident], self.stack.policy["compression"], budget)

    def deliver_images(self, work, size):
        self.stack_cost = size + fs.MAX_JSON
        for ident in sorted(self.evidence):
            self.check_legacy(ident)
            pending = [item for item in self.viable if ident in item.needed]
            if not pending:
                continue
            staged = work.check()
            budget = staged["available"] - self.minimum("", staged, for_images=True)
            if budget < min(item.needed[ident] for item in pending):
                for item in pending:
                    item.omit(ident, "capacity")
                continue
            print(f"  Saving {ident}", flush=True)
            try:
                path, record = self.stage_image(work, ident, budget)
                name = meta.validate(record, meta.library(ident))
                if len(fs.encode(record)) > fs.MAX_JSON - 1024:
                    record["repository_digests"] = []
                    self.attempt.warn("Large image manifest. Omitting optional registry digest fallbacks.")
                require(len(fs.encode(record)) <= fs.MAX_JSON - 1024, "Image metadata exceeds the manifest limit.")
                for item in pending:
                    try:
                        self.writing(item, record["archive"]["size"], work, image=True)
                    except (OSError, ValueError):
                        item.omit(ident, "capacity")
                        continue
                    try:
                        with repo.publishing(item.dest, name):
                            stamp = item.dest.publish(name+".tar.gz", path, record["archive"])
                            item.dest.commit_pair(name, record, stamp)
                        item.proofs[name] = stamp, fs.fingerprint(record)
                        item.images[ident].update(images.image_fields(record), archived=True)
                        print(f"  {item.name} · {ident[7:19]} archived and verified")
                    except (OSError, ValueError):
                        item.omit(ident, "transfer")
            except (OSError, ValueError, EOFError, tarfile.TarError, subprocess.TimeoutExpired, native.Failure):
                for item in pending:
                    item.omit(ident, "export" if ident in self.local else "transfer")
            finally:
                work.check()
                (work.path/"image.tar.gz").unlink(missing_ok=True)
                for item in pending:
                    item.needed.pop(ident, None)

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
                if len(fs.encode(data)) > fs.MAX_JSON - 1024:
                    for image in data["images"].values():
                        if "repository_digests" in image:
                            image["repository_digests"] = []
                    item.result.warn("Large manifest. Omitting optional registry digest fallbacks.")
                require(len(fs.encode(data)) <= fs.MAX_JSON - 1024, "Stack metadata exceeds the manifest limit.")
                with repo.publishing(item.dest, self.name):
                    stamp = item.dest.publish(self.name+".tar.gz", work.path/"stack.tar.gz", stats)
                    # A verification can finish during the transfer. Recheck
                    # image claims before the final guarded, manifest-last write.
                    if item.proofs:
                        item.check(fs.MAX_JSON, self.minimum(item.dest.host, item.dest.info))
                    data.update(completed=meta.utc())
                    data.update(completed_local=meta.local(data["completed"]), verification=meta.verification(data["completed"]),
                                duration_seconds=int(time.monotonic()-self.attempt.elapsed))
                    try:
                        item.dest.commit_pair(self.name, data, stamp, item.proofs)
                    except (OSError, ValueError):
                        # Retry only a proven image-proof race. The receiver
                        # requires the same stack stamp and an absent manifest.
                        previous = len(item.proofs)
                        item.check(fs.MAX_JSON, self.minimum(item.dest.host, item.dest.info))
                        if previous == len(item.proofs):
                            raise
                        meta.validate(data, self.name)
                        item.dest.commit_pair(self.name, data, stamp, item.proofs)
                coverage = meta.coverage(data)
                reason = ("Stack archive verified. Exact offline image recovery incomplete."
                          if coverage == "incomplete" else None)
                item.result.finish(3 if reason else 0, reason, size=stats["size"],
                                   uncompressed_size=stats["uncompressed_size"], data_preserved=True,
                                   image_coverage=coverage, manifest=self.name+".json")
                print(f"  {item.name} · stack archive verified · {item.dest.label}/{self.name}.json")
                if reason:
                    status.warn(f"{item.name} · {reason}")
            except (OSError, ValueError) as error:
                item.fail(error)
