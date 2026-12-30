# File:        lib/image_identity.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Reference normalization and bounded local Engine image evidence.
# SPDX-License-Identifier: 0BSD
"""A creation reference, Engine ID and platform manifest answer different questions."""
import json
import re
import time

import native

IMAGE_ID = re.compile(r"sha256:[a-f0-9]{64}")
PLATFORM = re.compile(r"[a-z0-9][a-z0-9_.-]*(?:/[a-z0-9][a-z0-9_.-]*){1,2}")
MANIFESTS = ("application/vnd.oci.image.manifest.v1+json", "application/vnd.docker.distribution.manifest.v2+json")
INDEXES = ("application/vnd.oci.image.index.v1+json", "application/vnd.docker.distribution.manifest.list.v2+json")
REFERENCE = re.compile(r"(?:\[[a-fA-F0-9:]{2,39}\](?::[0-9]{1,5})?/)?"
                       r"[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,440}(?:@sha256:[a-f0-9]{64})?")


def tag_name(ref):
    """Compare familiar names, implicit latest and Docker Hub aliases together."""
    if not ref or "@" in ref or IMAGE_ID.fullmatch(ref) or re.fullmatch(r"[0-9a-f]{64}", ref):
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


def key(ref):
    if not isinstance(ref, str) or not REFERENCE.fullmatch(ref):
        return None
    if IMAGE_ID.fullmatch(ref) or re.fullmatch("[0-9a-f]{64}", ref):
        return "sha256:" + ref.removeprefix("sha256:")
    path, _, digest = ref.partition("@")
    name = tag_name(path)
    if not name:
        return None
    return name.rsplit(":", 1)[0] + "@" + digest if digest else name


def declared(project, service, spec):
    if spec.get("image"):
        return spec["image"]
    if "build" not in spec or not project:
        return None
    # This selection excludes COMPOSE_COMPATIBILITY. Prior container names
    # cannot establish the flags of a subsequent ordinary Compose command.
    return f"{project}-{service}"


def platform(info):
    if not isinstance(info, dict):
        return None
    fields = [info.get("Os"), info.get("Architecture")]
    if info.get("Variant"):
        fields.append(info["Variant"])
    if all(isinstance(v, str) and v and "/" not in v for v in fields):
        value = "/".join(fields)
        if PLATFORM.fullmatch(value):
            return value
    return None


def child(descriptor):
    if not isinstance(descriptor, dict):
        return None
    digest = descriptor.get("digest")
    selected = descriptor.get("platform") or {}
    if (isinstance(digest, str) and IMAGE_ID.fullmatch(digest) and
            descriptor.get("mediaType") in MANIFESTS
            and isinstance(selected, dict)):
        system = platform(dict(Os=selected.get("os"), Architecture=selected.get("architecture"),
                               Variant=selected.get("variant")))
        if system:
            return digest, system
    return None


def media(info):
    descriptor = info.get("Descriptor")
    return descriptor.get("mediaType") if isinstance(descriptor, dict) else None


def compatible(row, info):
    system = platform(info)
    if not consistent_descriptor(info):
        return False
    if "ImageManifestDescriptor" in row:
        current = child(row["ImageManifestDescriptor"])
        return (current and current[1] == system
                and (media(info) not in MANIFESTS or current[0] == info["Id"]))
    return system and row.get("Platform", system.split("/")[0]) == system.split("/")[0]


def consistent_descriptor(info):
    descriptor = info.get("Descriptor")
    if descriptor is None:
        return True
    if not isinstance(descriptor, dict) or descriptor.get("digest",info["Id"]) != info["Id"]:
        return False
    return "platform" not in descriptor or child(descriptor) == (info["Id"], platform(info))


def defaults(info):
    config = info.get("Config")
    if not isinstance(config, dict):
        return None
    health = config.get("Healthcheck") or {}
    if not isinstance(health, dict):
        return None
    for field in (config.get("Cmd"), config.get("Entrypoint"), config.get("Env"), health.get("Test")):
        if field is not None and (not isinstance(field, list) or any(not isinstance(v, str) for v in field)):
            return None
    return config


class Lookup:
    """Only within one inspection. Bound total CLI time, output and distinct requests."""
    def __init__(self):
        self.cache = {}
        self.seconds = 5.0
        self.remaining = 8 << 20

    def read(self, ref, system=None):
        token = ref, system
        if token in self.cache:
            return self.cache[token]
        if (not key(ref) or system is not None and not PLATFORM.fullmatch(system)
                or len(self.cache) >= 128 or self.seconds <= 0 or self.remaining <= 0):
            return {}
        started = time.monotonic()
        self.cache[token] = result = {}
        try:
            flags = ["--platform", system] if system else []
            output, error = native.run(["image", "inspect", *flags, "--", ref], network=True,
                                       timeout=min(self.seconds, 2), limit=min(self.remaining, 1 << 20))
            self.remaining -= len(output) + len(error)
            data = json.loads(output)
            if error:
                missing = re.fullmatch(rb"(?:Error response from daemon|Error): No such image: (\S+)\n?", error)
                if not system and data == [] and missing and key(missing[1].decode()) == key(ref):
                    result["missing"] = True
            elif isinstance(data, list) and len(data) == 1 and isinstance(data[0], dict):
                row = data[0]
                ident = row["Id"]
                if (IMAGE_ID.fullmatch(ident) and consistent_descriptor(row)
                        and (system or not IMAGE_ID.fullmatch(key(ref)) or ident == key(ref))):
                    result.update(row)
        except native.Failure as exc:
            if exc.check in ("limit", "timeout"):
                self.remaining = 0
        except (ValueError, OSError, TypeError, KeyError, RecursionError):
            pass
        finally:
            self.seconds -= time.monotonic() - started
        return result

    def collect(self, full, active, inventory, private=()):
        """Look up deployed members and selected positive-scale definitions only."""
        if {"*", "image", "name", "build", "platform"}.intersection(private):
            return {}  # A masked rendering cannot hide an already exposed CLI argument.
        wanted = set()
        deployed = set()
        indexes = {}
        selected = (active or {}).get("services", {})
        for row in inventory:
            labels = row["Config"].get("Labels") or {}
            name = labels.get("com.docker.compose.service")
            if name not in full["services"] or labels.get("com.docker.compose.oneoff", "").lower() == "true":
                continue
            deployed.add(name)
            spec = selected.get(name, full["services"][name])
            ref = declared(full.get("name"), name, spec)
            if key(ref):
                wanted.add((ref, spec.get("platform") or ""))
                if child(row.get("ImageManifestDescriptor")):
                    indexes.setdefault(ref, set()).add(row.get("Image"))
        for name, spec in selected.items():
            ref = declared(full.get("name"), name, spec)
            if (name not in deployed and key(ref)
                    and spec.get("scale", (spec.get("deploy") or {}).get("replicas", 1))):
                wanted.add((ref, spec.get("platform") or ""))
        result = {}
        for ref, requested in sorted(wanted):
            info = self.read(ref)
            system = platform(info)
            selected_info = info
            manifest = child(info.get("Descriptor"))
            # Compare Docker's ordinary ID only to a container's .Image. A
            # platform query may instead report a child of the same index.
            index = media(info) in INDEXES
            # Qualify an index change using the locally selected child, even
            # without a platform pin. Anchor the second query to the first ID.
            inspect_child = index and indexes.get(ref, set()) - {info.get("Id")}
            target = requested or (system if inspect_child else None)
            if info.get("Id") and target and (target != system or index):
                selected_info = self.read(info["Id"], target)
                manifest = child(selected_info.get("Descriptor"))
                if (index and not manifest or manifest and manifest != (selected_info.get("Id"), target)
                        or platform(selected_info) != target or not index and selected_info.get("Id") != info["Id"]):
                    selected_info, manifest = {}, None
            result[ref, requested] = dict(id=info.get("Id"), missing=info.get("missing", False),
                                         platform=platform(selected_info), manifest=manifest, index=index,
                                         single=media(info) in MANIFESTS,
                                         config=defaults(selected_info))
        return result
