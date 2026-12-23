# File:        lib/restore_images.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Plan exact image recovery and isolate conflicting deployment tags.
# SPDX-License-Identifier: 0BSD
"""All identities come from the selected manifest. No mutable tag pulls."""
from collections import defaultdict
from contextlib import ExitStack
import json
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tarfile
import tempfile

import yaml

from backup_status import warn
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


def tag_name(ref):
    """Compare familiar names, implicit latest and Docker Hub aliases together."""
    if not ref or "@" in ref or meta.IMAGE_ID.fullmatch(ref) or re.fullmatch(r"[0-9a-f]{64}", ref):
        return None
    if ":" not in ref.rsplit("/", 1)[-1]:
        ref += ":latest"
    prefix, sep, _ = ref.partition("/")
    if not sep or "." not in prefix and ":" not in prefix and prefix != "localhost":
        ref = "docker.io/"+ref
    if ref.startswith("index.docker.io/"):
        ref = ref[6:]
    if ref.startswith("docker.io/") and ref.count("/") == 1:
        ref = "docker.io/library/"+ref[10:]
    return ref


def engine(args, source=subprocess.DEVNULL):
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
        self.conflicts = set()
        self.paths = {}
        self.local = set()
        self.changed = []
        self.network = {}
        self.manual = False
        references = defaultdict(set)
        for name, item in data["services"].items():
            replicas = item["replicas"]
            ids = {r["image_id"] for r in replicas}
            if not ids:
                warn(f"{name} · no observed image. Check optional profiles and build requirements.")
                self.manual = True
            elif len(ids) > 1:
                warn(f"{name} · mixed replica images. Reconcile every ID manually.")
                self.manual = True
            elif any(r["source"] != "container" for r in replicas):
                warn(f"{name} · historical image evidence only. Review before deployment.")
                self.manual = True
            else:
                self.chosen[name] = next(iter(ids))
            for row in replicas:
                if tag := tag_name(row.get("image")):
                    references[tag].add(row["image_id"])
        if args.no_images:
            self.manual = True
            print("  Filesystem only · no Docker calls or tag changes.")
            return
        for ref, ids in sorted(references.items()):
            if len(ids) > 1:
                warn(f"{ref} · conflicting recorded IDs. No tag will be assigned.")
                continue
            self.tags[ref] = next(iter(ids))
        self.check_tags()
        for ident, item in data["images"].items():
            self.plan(ident, item)

    def check_tags(self):
        for ref, want in self.tags.items():
            current = self.before[ref] = identity(ref)
            if current and current != want:
                self.conflicts.add(ref)
                warn(f"{ref} currently points to {current}. Replacement changes future deployments.")
            elif not current:
                print(f"  Restore missing tag {ref} · {want}")
        if self.conflicts:
            for row in native.inventory(defaults=False):
                for ref in sorted(self.conflicts):
                    if row["Image"] == self.before[ref] or tag_name(row["Config"]["Image"]) == ref:
                        print(f"    {ref} · known consumer {row['Name']!r} · {row['State']['Status']!r}")

    def library_pair(self, ident, system):
        base = self.library / ident[7:]
        row = repo.call(self.host, dict(op="read", path=str(base)+".json"))["data"]
        meta.validate(row, meta.library(ident))
        require(not system or row["platform"] == system, "Library platform mismatch.")
        path = Path(str(base)+".tar.gz")
        stamp = repo.call(self.host, dict(op="stat",path=str(path)))["stamp"]
        pair = meta.Pair(meta.library(ident), row, "", stamp)
        require(pair.usable, "Library archive incomplete or previously failed verification.")
        return path, pair

    def plan(self, ident, item):
        system = item.get("platform")
        here = inspect(ident)
        if here:
            require(here["Id"] == ident and (not system or images.platform(here) == system),
                    "Local image identity or platform mismatch.")
            self.local.add(ident)
        # A later backup can supply a missing historical image at this destination.
        if item["archived"] or ident not in self.local:
            try:
                self.paths[ident] = self.library_pair(ident, system)
                if self.args.dry_run and self.args.verify:
                    self.archive(ident, load=False)
            except (OSError, ValueError, tarfile.TarError, EOFError):
                self.paths.pop(ident, None)
                warn(f"{ident} · library archive unavailable, inconsistent or damaged. Check the repository.")
        if not self.args.offline and system and ident not in self.local:
            require(meta.image_details(item), "Only recorded immutable registry digests may be pulled.")
            self.network[ident] = item["repository_digests"]
        if ident in self.local:
            print(f"  {ident} · exact local image")
        elif ident in self.paths:
            print(f"  {ident} · verify and load tag-free library image")
        else:
            require(self.network.get(ident), "Exact image unavailable. Supply the library or choose --no-images.")
        for digest in self.network.get(ident, []):
            print(f"    Registry {'fallback' if ident in self.paths else 'pull'} · {digest} · {system}")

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
            check_digest(images.inspect_archive(source, ident, pair.data["platform"]), pair.data["archive"])
            if load:
                staged.seek(0)
                self.changed.append("image "+ident)
                engine(["load", "--quiet"], staged)

    def choose(self):
        replace = self.args.replace_tags
        if self.conflicts and not replace and not self.args.yes and not self.args.dry_run:
            require(sys.stdin.isatty(), "Noninteractive restore requires --yes.")
            choice = input("Conflicting tags · [I]solate, [r]eplace with rescue tags or [c]ancel? ").strip().lower()
            require(choice in ("", "i", "isolate", "r", "replace"), "Restoration cancelled.")
            replace = choice in ("r","replace")
        self.replace = replace
        self.isolate = set() if replace else self.conflicts
        if self.conflicts:
            print("  Preserve displaced images under unique rescue tags." if replace
                  else "  Isolate conflicts. Leave existing tags unchanged.")
        pins = {}
        for name, ident in self.chosen.items():
            item = self.data["services"][name]
            ref = item.get("image")
            tag = tag_name(ref)
            if ref != ident and (not tag or tag in self.isolate or self.tags.get(tag) != ident):
                pins[name] = dict(image=ident)
        if pins and not self.args.no_images:
            print("  Use .docker-kit/restore.yaml for exact images · "+", ".join(sorted(pins)))
            return yaml.safe_dump(dict(services=pins), sort_keys=True).encode()

    def unchanged(self):
        for tag in self.tags:
            require(identity(tag) == self.before[tag], "A tag changed since preflight. Reinspect before continuing.")

    def exact(self, ident):
        info = inspect(ident)
        expected = self.data["images"][ident].get("platform")
        return info and info["Id"] == ident and (not expected or images.platform(info) == expected)

    def apply(self):
        if self.args.no_images:
            return
        self.unchanged()
        for ident in self.data["images"]:
            if ident in self.paths and ident not in self.local:
                try:
                    self.archive(ident, load=True)
                except (OSError, ValueError, tarfile.TarError, EOFError):
                    warn(f"{ident} · archive failed validation or load. Verify library integrity.")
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
            old = self.before[ref]
            if ref in self.isolate or old == ident:
                continue
            if old:
                rescue = "docker-kit-recovery:"+secrets.token_hex(16)
                require(identity(rescue) is None, "Rescue tag in use.")
                self.changed.append("rescue "+rescue)
                engine(["tag", old, rescue])
                require(identity(rescue) == old, "Could not preserve displaced image.")
                print(f"  Preserved {old} as {rescue}", flush=True)
            require(identity(ref) == old, "Concurrent tag change. Review manually.")
            self.changed.append("tag "+ref)
            engine(["tag", ident, ref])
        for ref, ident in self.tags.items():
            require(identity(ref) == (self.before[ref] if ref in self.isolate else ident),
                    "Unexpected tag after image recovery. Reconcile local images before use.")
