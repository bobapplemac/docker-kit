# File:        lib/manifests.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Portable v1 metadata validation and conservative repository inventory.
# SPDX-License-Identifier: 0BSD
"""Interpret only known, internally consistent pairs. Never use claims as paths."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import re

import backup_policy as policy
from image_identity import IMAGE_ID, PLATFORM, REFERENCE
import receiver as fs
from receiver import require
import repository as repo

STACK = "docker-kit.backup/1"
IMAGE = "docker-kit.image/1"
IMAGE_LIMITS = {
    "unavailable": "exact image unavailable",
    "capacity": "insufficient image space above stack and reserve requirements",
    "export": "local image export or validation failed",
    "transfer": "image transfer or publication failed",
    "damaged": "existing library entry damaged or inconsistent",
    "unverified": "existing library entry unverified",
    "platform": "deployed platform uncertain or inconsistent",
}
SAFE = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,254}")
LIB = Path(__file__).resolve().parent
REVISION = (Path("/usr/local/share/docker-kit") if LIB == Path("/usr/local/lib/docker-kit")
            else LIB.parent) / "REVISION"


def utc():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse(value):
    require(isinstance(value, str) and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", value),
            "Invalid UTC timestamp.")
    return datetime.fromisoformat(value)


def local(value):
    return parse(value).astimezone().isoformat(timespec="seconds")


def zone():
    path = Path("/etc/localtime").resolve()
    if path.is_relative_to("/usr/share/zoneinfo"):
        return str(path.relative_to("/usr/share/zoneinfo"))
    return datetime.now().astimezone().tzname()


def common():
    return dict(docker_kit_revision=int(REVISION.read_text().strip()[1:]), hostname=repo.SYSTEM, timezone=zone())


def point(stack, started):
    require(fs.STACK.fullmatch(stack), "Unsupported stack identity.")
    return f"stacks/{stack}/{stack}-{parse(started):%Y%m%d-%H%M%S}Z"


def library(image_id):
    require(IMAGE_ID.fullmatch(image_id), "Expected an immutable SHA-256 image ID.")
    return "images/" + image_id[7:]


def verification(at, old=None, reason=None, interrupted=False):
    data = dict(old or {})
    data["last_attempt"] = at
    if interrupted:
        if data.get("result") == "failed":
            data.setdefault("reason", "Previous verification failed.")
        data["result"] = "interrupted"
    elif reason:
        data.update(result="failed", reason=reason)
    else:
        data.pop("reason", None)
        data.update(last_success=at, result="passed")
    return data


def stack_record(stack, started, elapsed, archive, compose, storage, excluded, services, images, *,
                 mode, protected=False, note=""):
    end = utc()
    return dict(**common(), schema=STACK, stack=stack.name, stack_path=str(stack), started=started,
                started_local=local(started), completed=end, completed_local=local(end),
                duration_seconds=int(elapsed), mode=mode, protected=protected, note=note,
                archive=dict(archive, filename=Path(point(stack.name, started)).name+".tar.gz"),
                compose=compose, storage=storage, excluded_binds=sorted(excluded),
                services=services, images=images, verification=verification(end))


def image_record(image_id, archive, facts):
    now = utc()
    return dict(**common(), schema=IMAGE, image_id=image_id, archived=now, archived_local=local(now),
                archive=dict(archive, filename=image_id[7:]+".tar.gz"),
                verification=verification(now), **facts)


def number(value):
    return type(value) is int and 0 <= value < 2**63


def text(value):
    return isinstance(value, str) and 0 < len(value) <= 4096 and value.isprintable()


def relative(value):
    return text(value) and all(p not in ("", ".", "..") for p in value.split("/"))


def consistent(data, key):
    local_time = datetime.fromisoformat(data[key+"_local"])
    return local_time.tzinfo is not None and parse(data[key]) == local_time


def image_details(data):
    return (PLATFORM.fullmatch(data["platform"]) and isinstance(data["repository_digests"], list)
            and ("selected_manifest" not in data or IMAGE_ID.fullmatch(data["selected_manifest"]))
            and all(REFERENCE.fullmatch(d) and "@sha256:" in d for d in data["repository_digests"]))


def agrees(item, data):
    return all(item[k] == data[k] for k in ("platform", "selected_manifest") if k in item and k in data)


def storage_entry(name, item):
    if not name.startswith("./") or not relative(name[2:]) or not number(item["size"]):
        return False
    kind = item["type"]
    if kind not in ("symlink", "mountpoint", "contents") or item["backup"] not in (kind, "contents"):
        return False
    if item["backup"] != "symlink" and item.get("kind") not in ("directory", "file"):
        return False
    if kind == "symlink" and not text(item["target"]):
        return False
    if any(k in item and not text(item[k]) for k in ("source", "target")):
        return False
    if "omitted" in item and not (item["omitted"] is True and item["backup"] == "mountpoint"):
        return False
    if "canary" in item and not relative(item["canary"]):
        return False
    if "require_mount" in item and item["require_mount"] is not True and not text(item["require_mount"]):
        return False
    return True


def deployment(services, images, *, observation=False):
    used = set()
    current = set()
    for name, service in services.items():
        if (not SAFE.fullmatch(name) or type(service["build"]) is not bool or
                service.get("image") is not None and not REFERENCE.fullmatch(service["image"]) or
                not isinstance(service["replicas"], list) or not isinstance(service.get("unidentified", []), list)):
            return False
        for row in service.get("unidentified", []):
            if ("image_id" in row or row["source"] != "container" or not SAFE.fullmatch(row["name"])
                    or not SAFE.fullmatch(row["state"]) or row.get("image") is not None and not REFERENCE.fullmatch(row["image"])
                    or row.get("number") is not None and not number(row["number"])):
                return False
            parse(row["observed"])
        for row in service["replicas"]:
            ident = row["image_id"]
            used.add(ident)
            if (not IMAGE_ID.fullmatch(ident) or row.get("image") is not None and not REFERENCE.fullmatch(row["image"])
                    or not SAFE.fullmatch(row["name"]) or not SAFE.fullmatch(row["state"])
                    or row.get("number") is not None and not number(row["number"])):
                return False
            if row["source"] == "container":
                current.add(ident)
            elif row["source"] in ("monitor", "manifest"):
                parse(row["observed"])
            else:
                return False
    if used != images.keys():
        return False
    for ident, item in images.items():
        if ((not observation or "archived" in item) and (type(item["archived"]) is not bool or
                "limitation" in item and (item["archived"] or item["limitation"] not in IMAGE_LIMITS)
                or ident in current and not item["archived"] and "limitation" not in item)):
            return False
        if "image_size" in item and not number(item["image_size"]):
            return False
        if (item.get("archived") or {"platform", "repository_digests", "selected_manifest"} & item.keys()) and not image_details(item):
            return False
    return True


def validate(data, expected=None):
    """Validate the v1 contract before reuse, edits, restore or pruning. Keep optional fields."""
    try:
        schema = data["schema"]
        archive = data["archive"]
        ok = (number(data["docker_kit_revision"]) and text(data["hostname"]) and text(data["timezone"])
              and re.fullmatch(r"[0-9a-f]{64}", archive["sha256"]) and number(archive["size"]) and archive["size"])
        if schema == STACK:
            name = point(data["stack"], data["started"])
            model = data["compose"]
            files = model["files"]
            ok = (ok and consistent(data, "started") and consistent(data, "completed")
                  and number(data["duration_seconds"]) and data["mode"] in ("cold", "hot")
                  and number(archive["uncompressed_size"]) and type(data["protected"]) is bool
                  and (data.get("note", "") == "" or text(data["note"]))
                  and isinstance(data.get("tags", []), list)
                  and all(policy.NAME.fullmatch(t) for t in data.get("tags", []))
                  and text(data["stack_path"]) and data["stack_path"].startswith("/")
                  and fs.STACK.fullmatch(model["project"]) and type(model["drift"]) in (bool, type(None))
                  and isinstance(files, list) and files and len(set(files)) == len(files)
                  and all(relative(f) for f in files)
                  and isinstance(model["profiles"], list) and all(text(p) for p in model["profiles"])
                  and isinstance(data.get("excluded_binds", []), list)
                  and all(text(p) for p in data.get("excluded_binds", []))
                  and all(storage_entry(k, v) for k, v in data["storage"].items())
                  and deployment(data["services"], data["images"]))
            if ok:
                for key, resource in data["storage"].items():
                    if "canary" in resource:
                        canary = data["storage"].get(key+"/"+resource["canary"], {})
                        if canary.get("backup") == "mountpoint" and not canary.get("omitted"):
                            ok = False
        elif schema == IMAGE:
            name = library(data["image_id"])
            ok = (ok and image_details(data) and consistent(data, "archived")
                  and number(data["image_size"]) and text(data["created"]))
        else:
            raise ValueError
        verification_ = data.get("verification")
        if verification_ is not None:
            parse(verification_["last_attempt"])
            if verification_.get("last_success"):
                parse(verification_["last_success"])
            ok = (ok and verification_["result"] in ("passed", "failed", "interrupted")
                  and (verification_["result"] != "passed" or
                       verification_["last_success"] == verification_["last_attempt"] and "reason" not in verification_)
                  and ("reason" not in verification_ or text(verification_["reason"])))
        if not ok or archive["filename"] != Path(name).name+".tar.gz" or expected and expected != name:
            raise ValueError
        return name
    except (ValueError, TypeError, AttributeError, KeyError, OverflowError, IndexError):
        raise fs.Refusal("Invalid, unsupported or inconsistent v1 manifest. Review manually.") from None


def confirmed(data):
    return any(row["source"] == "container" for service in data["services"].values()
               for row in service["replicas"])


def unidentified(data):
    return any(spec.get("unidentified") for spec in data["services"].values())


def coverage(data):
    """Presence at capture, independent of current integrity or subsequent library arrivals."""
    if unidentified(data) or confirmed(data) and not all(i["archived"] for i in data["images"].values()):
        return "incomplete"
    if not confirmed(data):
        return "historical" if data["images"] else "files_only"
    return "complete"


def coverage_limits(data):
    for service, spec in data["services"].items():
        for row in spec.get("unidentified", ()):
            yield f"{service} · {row['name']} · deployed image ID unidentified"
    for ident, record in sorted(data["images"].items()):
        if not record["archived"]:
            reason = IMAGE_LIMITS.get(record.get("limitation"), "historical evidence")
            yield f"Image {ident[7:19]} was not archived at capture · {reason}"


@dataclass
class Pair:
    name: str
    data: dict
    previous: str
    stamp: list | None
    access_error: bool = False

    @property
    def verification(self):
        return self.data.get("verification") or {}

    @property
    def failure(self):
        return self.verification.get("result") == "failed" or bool(self.verification.get("reason"))

    @property
    def complete(self):
        return self.stamp is not None and self.data["archive"]["size"] == self.stamp[-1]

    @property
    def usable(self):
        return self.complete and not self.failure

    @property
    def integrity(self):
        if self.stamp is None:
            return "incomplete"
        if self.failure or not self.complete:
            return "failed"
        return "verified" if self.verification.get("result") == "passed" else "unverified"

    def component(self):
        return dict(archive=self.name+".tar.gz", integrity=self.integrity,
                    size=self.data["archive"]["size"], sha256=self.data["archive"]["sha256"],
                    verification=self.verification)

    def proof(self):
        require(self.usable, "Required recovery pair is incomplete or damaged.")
        return self.stamp, fs.fingerprint(self.data)

    def remove(self, destination, **guards):
        require(self.usable, "Cannot delete an incomplete or damaged pair.")
        destination.remove(self.name+".json", self.previous, self.stamp, **guards)


class Catalog:
    """Inventory is derived. Never discard a reference merely because its archive failed."""
    def __init__(self, destination, *, concurrent=False):
        raw = destination.inventory()
        if concurrent:
            for path in list(raw):
                if path.endswith(".tar.gz") and path[:-7]+".json" not in raw:
                    with repo.publishing(destination, path[:-7], observe=True) as active:
                        if active:
                            del raw[path]
                        else:
                            # The publisher might have finished while the inventory travelled over SSH.
                            raw = destination.inventory()
                            break
        self.errors = {}
        self.stacks = defaultdict(list)
        self.images = {}
        self.affected = set()
        self.entries = set(raw)
        self.version = None if any("error" in v for v in raw.values()) else fs.stack_version(raw)
        self.reviewed = fs.inventory_version(raw) if self.version else None
        for key, row in sorted(raw.items()):
            if "error" in row:
                self.errors[key] = row["error"]
                continue
            if key.endswith(".tar.gz"):
                if key[:-7]+".json" not in raw:
                    self.errors[key] = "Missing manifest."
                continue
            name = key[:-5]
            try:
                validate(row["data"], name)
            except ValueError:
                self.errors[key] = "Invalid or unsupported manifest."
                continue
            archive = raw.get(name+".tar.gz", {})
            pair = Pair(name, row["data"], row["sha256"], archive.get("stamp"), "error" in archive)
            if not pair.complete and not pair.access_error:
                self.errors[key] = "Missing archive or size mismatch."
            if pair.data["schema"] == IMAGE:
                self.images[pair.data["image_id"]] = pair
            else:
                self.stacks[pair.data["stack"]].append(pair)
        for stack, pairs in self.stacks.items():
            pairs.sort(key=lambda pair:pair.name, reverse=True)
            for pair in pairs:
                if not pair.usable:
                    self.affected.add(stack)
                for ident, item in pair.data["images"].items():
                    image = self.images.get(ident)
                    if not item["archived"]:
                        if (image and not image.usable
                                or not image and not self.vacant(library(ident))):
                            self.affected.add(stack)
                        continue
                    if not image or not agrees(item, image.data):
                        self.errors[pair.name+".json"] = "Missing or inconsistent referenced image."
                        self.affected.add(stack)
                    elif not image.usable:
                        self.affected.add(stack)
        for item in self.errors:
            parts = item.split("/")
            if parts[0] == "stacks" and len(parts) > 1:
                self.affected.add(parts[1])

    def vacant(self, name):
        return not self.entries.intersection((name+".json", name+".tar.gz"))

    def latest(self, stack):
        return next((p for p in self.stacks.get(stack, ()) if p.usable and confirmed(p.data)
                     and p.name+".json" not in self.errors), None)

    def references(self, excluding=()):
        """Count points, not replicas. Include historical references and unmanaged stacks."""
        refs = defaultdict(list)
        for series in self.stacks.values():
            for pair in series:
                if pair.name not in excluding:
                    for ident in pair.data["images"]:
                        refs[ident].append(pair)
        return refs

    def integrity(self, point):
        """Derive integrity from this destination. Coverage and application recovery are separate."""
        components = [dict(point.component(), required=True)]
        limits = list(coverage_limits(point.data))
        if coverage(point.data) in ("files_only", "historical"):
            limits.append("Historical image evidence only" if point.data["images"] else "Files only")
        for service, spec in point.data["services"].items():
            if not spec["replicas"] and not spec.get("unidentified") and point.data["images"]:
                limits.append(f"No observed image for {service}")
            elif len({row["image_id"] for row in spec["replicas"]}) > 1:
                limits.append(f"Mixed replicas for {service}")
        for ident, record in sorted(point.data["images"].items()):
            pair = self.images.get(ident)
            required = record["archived"]
            if pair:
                component = pair.component()
                if not agrees(record, pair.data):
                    component["problem"] = "Image platform mismatch"
                    if not required:
                        limits.append(f"Image {ident[7:19]} · library contains another platform or manifest")
                    elif pair.stamp is not None:
                        component["integrity"] = "failed"
            else:
                component = dict(archive=library(ident)+".tar.gz", verification={},
                                 integrity="incomplete" if required or not self.vacant(library(ident)) else "unavailable")
            if not required and component["integrity"] in ("failed", "incomplete"):
                limits.append(f"Image {ident[7:19]} · damaged or incomplete library entry")
            components.append(dict(component, image_id=ident, required=required))
        needed = [item for item in components if item["required"]]
        states = {item["integrity"] for item in needed}
        overall = next(k for k in ("incomplete", "failed", "unverified", "verified") if k in states)
        at = min(item["verification"]["last_success"] for item in needed) if overall == "verified" else None
        return dict(integrity=overall, last_verified=at, components=components, limitations=limits,
                    image_coverage=coverage(point.data))
