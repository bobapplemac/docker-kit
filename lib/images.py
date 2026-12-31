# File:        lib/images.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Capture immutable deployment evidence and verify tag-free Docker save archives.
# SPDX-License-Identifier: 0BSD
"""Treat tags as observations, never as proof of a deployed image."""
import copy
import gzip
import hashlib
import json
import re
import tarfile
import tempfile
import zlib

import image_identity
import manifests as meta
import native
import receiver as fs
from receiver import Refusal, require
import repository as repo
import stack_archive as archive

DOCKER = ["/usr/bin/docker", "--host", "unix:///var/run/docker.sock"]
PREFIX = "com.docker.compose."


def regular(rows):
    return [row for row in rows if (row["Config"].get("Labels") or {}).get(PREFIX+"oneoff", "").lower() != "true"]


def platform(info):
    return "/".join(p for p in [info.get("Os"), info.get("Architecture"), info.get("Variant")] if p)


def details(info):
    system = image_identity.platform(info)
    require(system and meta.number(info.get("Size")) and meta.text(info.get("Created")),
            "Cannot verify image metadata.")
    digests = sorted({value for value in info.get("RepoDigests") or ()
                      if meta.REFERENCE.fullmatch(value) and "@sha256:" in value})
    return dict(repository_digests=digests, platform=system, created=info["Created"], image_size=info["Size"])


def inspect(refs):
    values = sorted(set(refs))
    if not values:
        return {}
    require(all(meta.IMAGE_ID.fullmatch(v) for v in values), "Invalid image ID.")
    rows = [dict(Image=ident) for ident in values]
    native.attach_images(rows)
    result = local_details(rows)
    for row in rows:
        ident = row["Image"]
        if ident in result and image_identity.media(row.get("ImageInfo") or {}) in image_identity.INDEXES:
            result[ident]["index"] = True
    return result


def local_details(rows):
    facts = {}
    for row in rows:
        info = row.get("ImageInfo")
        if info and info.get("Id") == row["Image"]:
            try:
                facts[row["Image"]] = details(info)
            except (ValueError, TypeError, KeyError):
                continue
    return facts


def observe(model, containers, *, now=None):
    now = now or meta.utc()
    services = {key:dict(image=spec.get("image"), build="build" in spec, replicas=[])
                for key, spec in model["services"].items()}
    identities = set()
    children = {}
    members = regular(containers)
    for row in members:
        labels = row["Config"]["Labels"]
        service = labels[PREFIX+"service"]
        ident = row.get("Image")
        require(service in services, "Unknown deployed service.")
        number = labels.get(PREFIX+"container-number") or ""
        ref = row["Config"].get("Image")
        replica = dict(number=int(number) if number.isdecimal() and len(number) <= 18 else None,
            name=row["Name"].lstrip("/"), image=ref if image_identity.key(ref) else None,
            state=row["State"]["Status"], exit_code=row["State"].get("ExitCode"), source="container",
            observed=now)
        if not isinstance(ident, str) or not meta.IMAGE_ID.fullmatch(ident):
            services[service].setdefault("unidentified", []).append(replica)
            continue
        identities.add(ident)
        services[service]["replicas"].append(dict(replica, image_id=ident))
        if "ImageManifestDescriptor" in row or image_identity.media(row.get("ImageInfo") or {}) in image_identity.INDEXES:
            descriptor = image_identity.child(row.get("ImageManifestDescriptor"))
            children.setdefault(ident, set()).add(descriptor)
    if all("ImageInfo" in row for row in members):
        facts = local_details(members)
    else:
        try:
            facts = inspect(identities)
        except (OSError, ValueError, native.Failure):
            facts = {}
    images = {}
    for ident in sorted(identities):
        data = facts.get(ident, {})
        if choices := children.get(ident):
            child = next(iter(choices))
            if len(choices) > 1 or not child or data and data["platform"] != child[1]:
                data = dict(platform_uncertain=True)
            else:
                data = dict(data or dict(platform=child[1], repository_digests=[]), selected_manifest=child[0])
        images[ident] = data
    require(meta.deployment(services, images, observation=True), "Unrecognized deployment identity or image reference.")
    return dict(services=services, images=images, observed=now)


def last_path(base):
    return repo.STATE/"observations"/(repo.key(str(base))+".json")


def history(base, catalogs):
    """Only original observations count. Never turn a filesystem-only run into a new observation."""
    try:
        last = repo.local(last_path(base))
        if last and last["path"] == str(base) and meta.deployment(last["services"], last["images"], observation=True):
            meta.parse(last["observed"])
            if meta.confirmed(last):
                return last, "monitor"
    except (OSError, AttributeError, KeyError, TypeError, ValueError):
        pass
    latest = max((pair for catalog in catalogs if (pair := catalog.latest(base.name))),
                 key=lambda p:p.name, default=None)
    if latest:
        return latest.data, "manifest"
    return None, None


def collect(base, model, rows, catalogs, warn):
    result = observe(model, rows)
    current = bool(result["images"]) or meta.unidentified(result)
    if not current:
        warn("No deployed containers. Backing up the stack files without current image evidence.")
        previous, source = history(base, catalogs)
        if previous:
            result["images"] = copy.deepcopy(previous["images"])
            for name, service in previous["services"].items():
                if not service["replicas"]:
                    continue
                current_service = result["services"].setdefault(name, dict(
                    image=None, build=False, historical_only=True, replicas=[]))
                for recorded in service["replicas"]:
                    row = dict(recorded, source=source)
                    row.setdefault("observed", previous.get("observed", previous.get("started")))
                    current_service["replicas"].append(row)
            warn(f"Using historical image evidence from {source}. Verify service identity before deployment.")
    for name, service in result["services"].items():
        if len({row["image_id"] for row in service["replicas"]}) > 1:
            warn(f"{name} has mixed image replicas. Reconcile manually before deployment.")
    return result["services"], result["images"], current


def inspect_archive(source, ident, system, selected=None, *, require_single=False):
    try:
        return inspect_oci(source, ident, system, selected, require_single)
    except (zlib.error, tarfile.TarError, EOFError, RecursionError, OverflowError):
        raise Refusal("Unreadable compressed image archive.") from None


def inspect_oci(source, ident, system, selected, require_single):
    """Check the native containerd index or classic config identity before allowing Docker load."""
    require(meta.IMAGE_ID.fullmatch(ident), "Invalid image ID.")
    reader = archive.HashReader(source)
    records = {}
    blobs = {}
    configs = {}
    descriptors = {}
    with gzip.GzipFile(fileobj=reader, mode="rb") as plain:
        with tarfile.open(fileobj=plain, mode="r:", stream=True) as tar:
            for member in tar:
                path = member.name
                require(meta.relative(path) and path not in records and path not in blobs and
                        len(records)+len(blobs) < 65536, "Unsafe or duplicate image archive entry.")
                if member.isdir() and path in ("blobs", "blobs/sha256"):
                    continue
                require(member.isreg() and not member.sparse and member.size >= 0,
                        "Invalid Docker save member.")
                src = tar.extractfile(member)
                if path in ("index.json", "manifest.json", "repositories", "oci-layout"):
                    require(member.size <= fs.MAX_JSON, "Oversized image index.")
                    records[path] = fs.decode(src.read())
                    continue
                match = re.fullmatch(r"blobs/sha256/([a-f0-9]{64})", path)
                require(match, "Unsupported Docker archive layout. Use a current Engine.")
                if member.size <= fs.MAX_JSON:
                    raw = src.read()
                    digest = hashlib.sha256(raw).hexdigest()
                    if raw.startswith(b"{"):
                        try:
                            config = fs.decode(raw)
                            if isinstance(config, dict) and config.get("schemaVersion") == 2:
                                descriptors[path] = config
                            if isinstance(config, dict) and "architecture" in config and "os" in config:
                                configs[path] = "/".join(str(config.get(k)) for k in ("os", "architecture", "variant")
                                                         if config.get(k))
                        except ValueError:
                            pass
                else:
                    digest = fs.digest(src)["sha256"]
                require(digest == match[1], "Image blob digest mismatch.")
                blobs[path] = member.size
        while block := plain.read(fs.CHUNK):
            require(not any(block), "Trailing data in image archive.")
    try:
        manifest, = records["manifest.json"]
        descriptor, = records["index.json"]["manifests"]
        target = descriptor["digest"]
        expected = "blobs/sha256/" + ident[7:]
        annotations = descriptor.get("annotations", {})
        require(not manifest.get("RepoTags") and not records.get("repositories") and
                not {"io.containerd.image.name", "org.opencontainers.image.ref.name"}.intersection(annotations),
                "Image archive could change local tags. Review manually.")
        def linked(item):
            digest = item["digest"]
            require(meta.IMAGE_ID.fullmatch(digest), "Invalid image descriptor.")
            name = "blobs/sha256/"+digest[7:]
            require(blobs[name] == item["size"], "Image descriptor length mismatch.")
            return name

        def matches(item, depth=0):
            # Docker save can retain a whole registry index even when only one
            # platform and its attestation are local. Follow only included blobs.
            if depth > 4 or "blobs/sha256/"+item["digest"][7:] not in descriptors:
                return False
            record = descriptors[linked(item)]
            if "manifests" in record:
                return any(matches(child, depth+1) for child in record["manifests"])
            return ((not selected or item["digest"] == selected)
                    and linked(record["config"]) == manifest["Config"] and
                    [linked(layer) for layer in record["layers"]] == manifest["Layers"])

        if require_single and target == ident:
            require("manifests" not in descriptors[expected], "Unknown deployed child of an image index.")
        require((target == ident or manifest["Config"] == expected)
                and configs[manifest["Config"]] == system and matches(descriptor),
                "Image identity, OCI descriptor or platform mismatch.")
    except (KeyError, TypeError, AttributeError, IndexError, ValueError) as error:
        if isinstance(error, Refusal):
            raise
        raise Refusal("Ambiguous Docker image archive. Cannot prove tag safety.") from None
    return reader.result()


def export(work, ident, facts, compression, budget):
    require(meta.IMAGE_ID.fullmatch(ident), "Expected an immutable image ID.")
    path = work.path/"image.tar.gz"
    work.check()
    native.require_runtime()
    with tempfile.TemporaryDirectory(dir="/tmp") as home:
        archive.compress([*DOCKER, "image", "save", ident], path, compression, budget=budget,
                         env=dict(HOME=home, PATH="/usr/bin:/bin", LC_ALL="C", DOCKER_CONFIG=home))
    work.check()
    with path.open("rb") as src:
        data = inspect_archive(src, ident, facts["platform"], facts.get("selected_manifest"))
    record = meta.image_record(ident, data, image_fields(facts))
    meta.validate(record, meta.library(ident))
    return path, record


def image_fields(data):
    return {k:data[k] for k in ("created", "image_size", "platform", "repository_digests", "selected_manifest")
            if k in data}
