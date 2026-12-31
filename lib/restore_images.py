# File:        lib/restore_images.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Plan exact image recovery and isolate conflicting deployment tags.
# SPDX-License-Identifier: 0BSD
"""All identities come from the selected manifest. No mutable tag pulls."""
from collections import defaultdict
from contextlib import ExitStack
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile

from backup_status import table, warn
from image_identity import tag_name
import image_identity
import images
import manifests as meta
import native
import receiver as fs
from receiver import Refusal, require
import repository as repo
from restore_tree import check_digest


def inspect(ref):
    require(meta.REFERENCE.fullmatch(ref), "Invalid image reference.")
    raw, errors = native.run(["image", "inspect", ref], network=True)
    if errors and b"No such image" in errors and raw.strip() in (b"", b"[]"):
        return None
    require(not errors and raw, "Cannot inspect image identity. Check Docker or use --no-images.")
    rows = fs.decode(raw)
    require(isinstance(rows, list) and len(rows) == 1 and meta.IMAGE_ID.fullmatch(rows[0]["Id"]),
            "Ambiguous local image identity.")
    return rows[0]


def identity(tag):
    row = inspect(tag)
    return row["Id"] if row else None


def engine(args, source=subprocess.DEVNULL):
    native.require_runtime()
    with tempfile.TemporaryDirectory(dir="/tmp") as home:
        proc = subprocess.run([*images.DOCKER, "image", *args], cwd="/", stdin=source, timeout=7200,
                              env=dict(PATH="/usr/bin:/bin", HOME=home, DOCKER_CONFIG=home, LC_ALL="C"),
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    require(not proc.returncode, f"Docker image {args[0]} failed. Check available space and image support.")


class Recovery:
    def __init__(self, data, host, library, args):
        self.data, self.host, self.library, self.args = data, host, library, args
        self.chosen = {}
        self.tags = {}
        self.before = {}
        self.pins = {}
        self.paths = {}
        self.local = set()
        self.changed = []
        self.network = {}
        self.manual = args.no_images or not data["services"]
        self.blockers = []
        self.verified = set()
        self.verbose = getattr(args, "verbose", False)
        for detail in meta.coverage_limits(data):
            warn(detail)
        if args.no_images:
            return
        require(not meta.unidentified(data),
                "Unidentified deployed image. Choose --no-images and reconcile the deployment manually.")
        require(not any(i.get("limitation") == "platform" for i in data["images"].values()),
                "Uncertain deployed platform. Choose --no-images and verify the intended platforms.")

        # Restore only unambiguous names observed on the original containers.
        # Never assign a historical name or infer a new name from a drifted recipe.
        observed = defaultdict(set)
        historical = set()
        for name, item in data["services"].items():
            replicas = item["replicas"]
            ids = {r["image_id"] for r in replicas}
            if len(ids) > 1:
                self.blockers.append(f"{name} · mixed replica images. Reconcile the recorded IDs manually.")
            elif not ids:
                warn(f"{name} · no observed image. Check optional profiles and build requirements.")
                self.manual = True
            elif any(r["source"] != "container" for r in replicas):
                warn(f"{name} · historical image evidence only. Review before deployment.")
                self.manual = True
                ref = self.reference(name)
                tag = tag_name(ref)
                if tag and tag not in self.before:
                    self.before[tag] = identity(tag)
                found = self.before[tag] if tag else ref and identity(ref)
                if item.get("historical_only") or found not in ids:
                    self.blockers.append(f"{name} · no matching active reference for the historical image. "
                                         "Select the intended image manually.")
                else:
                    historical.add(name)
                    self.chosen[name] = next(iter(ids))
            else:
                self.chosen[name] = next(iter(ids))
            for row in replicas:
                if tag := tag_name(row.get("image")):
                    observed[tag].add(row["image_id"])
        self.manual = self.manual or bool(self.blockers)
        for name, ident in self.chosen.items():
            if name in historical:
                continue
            ref = self.reference(name)
            if ref in (ident, ident[7:]):
                continue
            tag = tag_name(ref)
            if tag:
                if tag not in self.before:
                    self.before[tag] = identity(tag)
                if self.before[tag] == ident:
                    continue
                if self.before[tag] is None and observed[tag] == {ident} and not self.blockers:
                    self.tags[tag] = ident
                    continue
            elif ref and "@" in ref and identity(ref) == ident:
                continue
            self.pins[name] = ident

        for ident, item in data["images"].items():
            self.plan(ident, item)

    def reference(self, name):
        service = self.data["services"][name]
        implicit = self.data["compose"]["project"]+"-"+name if service["build"] else None
        return service.get("image") or implicit

    def display(self):
        print("\n  Image recovery")
        if self.args.no_images:
            print("    Files only · no Docker calls or tag changes")
            return
        rows = []
        for ident in sorted(self.data["images"]):
            names = sorted({row.get("image") or service for service, item in self.data["services"].items()
                            for row in item["replicas"] if row["image_id"] == ident})
            action = ("Available locally" if ident in self.local else
                      "Load from backup" if ident in self.paths else "Pull by digest")
            rows.append((", ".join(names), ident if self.verbose else ident[7:19],action))
        if rows:
            print(table(["Image","ID","Action"],rows))
        else:
            print("    No captured images")
        for tag in sorted(self.tags):
            print(f"    Restore missing tag · {tag}")
        for name, ident in sorted(self.pins.items()):
            if not self.blockers:
                print(f"    {name} · pin {ident[7:19]} in Compose. Leave existing tags untouched.")
        for ident, digests in self.network.items():
            for digest in digests:
                print(f"    Registry {'fallback' if ident in self.paths else 'pull'} · {digest} · "
                      f"{self.data['images'][ident]['platform']}")

    def library_pair(self, ident):
        base = self.library / ident[7:]
        row = repo.call(self.host, dict(op="read", path=str(base)+".json"))["data"]
        meta.validate(row, meta.library(ident))
        item = self.data["images"][ident]
        require(meta.agrees(item, row) and ("platform" in item or row.get("selected_manifest", ident) == ident),
                "Unproven library platform or manifest.")
        path = Path(str(base)+".tar.gz")
        stamp = repo.call(self.host, dict(op="stat",path=str(path)))["stamp"]
        pair = meta.Pair(meta.library(ident), row, "", stamp)
        require(pair.usable, "Library archive incomplete or previously failed verification.")
        return path, pair

    def plan(self, ident, item):
        system = item.get("platform")
        here = inspect(ident)
        if here:
            require(self.matches(ident, here),
                    "Local image identity or platform mismatch.")
            self.local.add(ident)
        # A later backup can supply a missing historical image at this destination.
        if item["archived"] or ident not in self.local:
            try:
                self.paths[ident] = self.library_pair(ident)
            except (OSError, ValueError, tarfile.TarError, EOFError):
                require(not (getattr(self.args,"verify",False) and item["archived"]),
                        "Required image archive unavailable for advance verification. Review the repository.")
                if item["archived"]:
                    warn(f"{ident[7:19]} · library archive unavailable, inconsistent or damaged.")
                else:
                    warn(f"{ident[7:19]} · no usable optional library copy. Check for missing or damaged files.")
            if ident in self.paths and (not system or getattr(self.args,"verify",False)):
                self.archive(ident, load=False)
                self.verified.add(ident)
        if not self.args.offline and system and ident not in self.local:
            require(meta.image_details(item), "Only recorded immutable registry digests may be pulled.")
            self.network[ident] = item["repository_digests"]
        require(ident in self.local or ident in self.paths or self.network.get(ident),
                "Exact image unavailable. Supply the library or choose --no-images.")

    def space(self):
        """Estimate simultaneous work without assuming that the Engine deduplicates layers."""
        missing = self.data["images"].keys() - self.local
        if self.args.no_images or not missing:
            return []
        extra = []
        size = max((self.paths[i][1].stamp[-1] for i in missing if i in self.paths), default=0)
        if size:
            extra.append((Path("/var/tmp"), size, "temporary image archive"))
        root = Path(native.run(["info", "--format", "{{.DockerRootDir}}"], network=True)[0].decode().strip())
        require(root.is_absolute(), "Cannot establish Docker storage. Review Docker or choose --no-images.")
        amount = sum(max(self.data["images"][i].get("image_size", 0),
                         self.paths[i][1].data["image_size"] if i in self.paths else 0) for i in missing)
        extra.append((root.resolve(strict=True), amount, "Docker image estimate"))
        warn("Check separate containerd storage and layer expansion. Actual Docker space can differ.")
        return extra

    def archive(self, ident, load):
        path, pair = self.paths[ident]
        with ExitStack() as stack:
            source = stack.enter_context(repo.stream(self.host, path, pair.stamp))
            if load:
                # Docker load cannot be allowed to see tags before our entire check completes.
                staged = stack.enter_context(tempfile.TemporaryFile(dir="/var/tmp"))
                digest = fs.digest(source, staged, pair.stamp[-1])
                check_digest(digest, pair.data["archive"])
                staged.seek(0)
                source = staged
            item = self.data["images"][ident]
            require(meta.agrees(item, pair.data), "Image selection mismatch.")
            selected = item.get("selected_manifest") or pair.data.get("selected_manifest")
            digest = images.inspect_archive(source, ident, pair.data["platform"], selected,
                                            require_single="platform" not in item)
            check_digest(digest, pair.data["archive"])
            if load:
                staged.seek(0)
                self.changed.append("image "+ident)
                engine(["load", "--quiet"], staged)

    def unchanged(self):
        for tag, before in self.before.items():
            require(identity(tag) == before, "A tag changed since preflight. Reinspect before continuing.")

    def matches(self, ident, info):
        item = self.data["images"][ident]
        if not info or info["Id"] != ident or not image_identity.consistent_descriptor(info):
            return False
        if "platform" in item:
            if images.platform(info) != item["platform"]:
                return False
        elif image_identity.media(info) in image_identity.INDEXES:
            # A parent ID without the deployed platform cannot choose a child.
            return False
        digest = item.get("selected_manifest")
        if not digest or digest == ident:
            return True
        actual = image_identity.Lookup().read(ident, item["platform"])
        return (actual.get("Id") == digest and
                image_identity.child(actual.get("Descriptor")) == (digest, item["platform"]))

    def exact(self, ident):
        return self.matches(ident, inspect(ident))

    def apply(self):
        if self.args.no_images:
            return
        self.unchanged()
        for ident in self.data["images"]:
            if ident in self.paths and ident not in self.local:
                try:
                    self.archive(ident, load=True)
                except (OSError, ValueError, tarfile.TarError, EOFError):
                    require(ident not in self.verified, "Verified image changed or failed to load. Check storage.")
                    warn(f"{ident[7:19]} · archive failed validation or load. Verify library integrity.")
            if ident not in self.local and not self.exact(ident):
                for digest in self.network.get(ident, []):
                    system = self.data["images"][ident]["platform"]
                    self.changed.append("pull "+digest)
                    try:
                        engine(["pull", "--platform", system, digest])
                    except Refusal:
                        continue
                    if self.exact(ident):
                        break
            require(self.exact(ident), "Exact image recovery failed. Review storage or use --no-images at a new path.")
        self.unchanged()
        for ref, ident in self.tags.items():
            require(identity(ref) is None, "Tag appeared during recovery. Reconcile manually.")
            self.changed.append("tag "+ref)
            engine(["tag", ident, ref])
        self.check_refs()

    def check_refs(self):
        for ref, before in self.before.items():
            require(identity(ref) == self.tags.get(ref,before),
                    "Unexpected tag after image recovery. Reconcile local images before use.")
        for service, ident in self.chosen.items():
            ref = self.pins.get(service) or self.reference(service)
            require(ref and identity(tag_name(ref) or ref) == ident,
                    f"{service} · local image selection differs from the recovered identity.")
