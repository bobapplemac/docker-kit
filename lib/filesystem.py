# File:        lib/filesystem.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Descriptor-based stack resource and storage inspection and preparation.
# SPDX-License-Identifier: 0BSD
"""No mount management. A declaration never grants permission to follow an unexpected link."""
from contextlib import contextmanager
from dataclasses import dataclass, field
import os
from pathlib import Path
import stat
from typing import NamedTuple

import accounts
import disclosure
import environment
import native
import settings


class Incomplete(ValueError):
    """A missing input prevents a determination."""


class Identity(NamedTuple):
    mount: int
    dev: int
    ino: int
    kind: int


class Object(NamedTuple):
    identity: Identity
    uid: int
    gid: int
    mode: int
    links: int
    changed: int


def inspect_fd(fd, path):
    if os.readlink(f"/proc/self/fd/{fd}") != str(path):
        raise ValueError("Resource moved during inspection. Retry with the stack idle.")
    info = os.fstat(fd)
    with open(f"/proc/self/fdinfo/{fd}") as details:
        for line in details:
            if line.startswith("mnt_id:"):
                mid = int(line.split()[1])
                break
        else:
            raise Incomplete("Cannot establish the mount ID.")
    identity = Identity(mid, info.st_dev, info.st_ino, stat.S_IFMT(info.st_mode))
    return Object(identity, info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode),
                  info.st_nlink, info.st_ctime_ns)


@contextmanager
def pinned(path, *, root_fd=None):
    """Pin a path without opening devices, blocking on FIFOs or following links."""
    if path.anchor != "/" or ".." in path.parts:
        raise ValueError("Expected an unambiguous absolute path.")
    fd = os.dup(root_fd) if root_fd is not None else os.open("/", os.O_PATH | os.O_DIRECTORY)
    try:
        for part in path.parts[1:]:
            child = os.open(part, os.O_PATH | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    except NotADirectoryError:
        raise ValueError("Parent is not a real directory. Inspect links and path components.") from None
    finally:
        os.close(fd)


@contextmanager
def opened(path):
    with pinned(path) as fd:
        yield fd, inspect_fd(fd, path)


def probe(path):
    try:
        with opened(path) as (_, info):
            return info
    except FileNotFoundError:
        return None


def require_type(obj, directory):
    if obj is None:
        raise ValueError("Target is missing. Prepare it before retrying.")
    if obj.identity.kind != (stat.S_IFDIR if directory else stat.S_IFREG):
        wanted = "directory" if directory else "regular file"
        raise ValueError(f"Expected a {wanted}. Inspect the conflicting object manually.")
    if not directory and obj.links != 1:
        raise ValueError("Refusing a hard-linked file. Review other names first.")


def bind_path(key, model):
    match = settings.MOUNT_REF.fullmatch(key)
    if not match:
        return Path(key)
    if not model:
        raise Incomplete("Resolve the Compose model before selecting a bind.")
    service, wanted = match[1], Path(match[2])
    spec = model["services"].get(service)
    if not spec:
        raise ValueError("Unknown service key in mount reference.")
    mounts = [(Path(m["target"]), m) for m in spec.get("volumes", ())]
    for kind in ("secrets", "configs"):
        for item in spec.get(kind, ()):
            target = item.get("target") or item["source"]
            mounts.append((Path("/run/secrets" if kind == "secrets" else "/")/target, {}))
    for item in spec.get("tmpfs", ()):
        mounts.append((Path(item.split(":")[0]), {}))
    if any(dest.anchor != "/" or ".." in dest.parts for dest, _ in mounts) or wanted.anchor != "/":
        raise ValueError("Use absolute, unambiguous container mount targets.")
    matches = [(dest, m) for dest, m in mounts if wanted.is_relative_to(dest)]
    if not matches or spec.get("volumes_from"):
        raise ValueError("No unambiguous bind at the requested container target.")
    closest = max(len(dest.parts) for dest, _ in matches)
    winners = [(dest, m) for dest, m in matches if len(dest.parts) == closest]
    if len(winners) != 1 or winners[0][1].get("type") != "bind":
        raise ValueError("The most specific container mount must be one bind.")
    dest, mount = winners[0]
    source = Path(mount["source"])
    if not source.is_absolute() or ".." in source.parts:
        raise ValueError("Cannot establish an absolute host bind source.")
    return source/wanted.relative_to(dest)


def resolved(spec, values, secrets, unavailable=frozenset()):
    result = {}
    for key, value in spec.items():
        if isinstance(value, str) and "$" in value:
            if disclosure.references(value) & secrets:
                raise ValueError("Do not use credentials as filesystem attributes or paths.")
            blocked = disclosure.references(value) & unavailable
            value, missing = environment.expressions(value, values)
            missing.update(blocked)
            if missing:
                raise Incomplete("Supply " + ", ".join(sorted(missing)) + " before preparing this resource.")
            if not value or not value.isprintable():
                raise ValueError("An interpolated attribute is empty or unsafe.")
        result[key] = value
    return result


def allowed(path, base):
    if len(path.parts) < 3 or path.anchor != "/" or path == base or base.is_relative_to(path):
        raise ValueError("Refusing a host or stack root.")
    local = path.is_relative_to(base)
    parts = path.relative_to(base).parts if local else path.parts
    if set(parts) & {".git", ".ssh", ".docker", ".docker-kit", ".gnupg", ".config", ".aws",
                     ".env", ".env.example", *native.BASES, *native.OVERRIDES}:
        raise ValueError("This path belongs to configuration or administrator data.")
    protected = {"etc", "usr", "bin", "sbin", "dev", "run", "proc", "boot", "lib", "lib64", "sys"}
    if path.parts[1] in protected or not local and path.parts[1] in {"var", "home", "opt", "root"}:
        raise ValueError("Refusing a protected host path or another stack. Use a dedicated data location.")


@dataclass
class Resource:
    key: str
    path: Path
    target: Path
    directory: bool
    spec: dict
    mount: Path | None = None
    canary: Path | None = None
    inspected_path: Path | None = None

    @property
    def link(self):
        return self.spec.get("symlink")

    def history_key(self, base):
        return "./"+str(self.path.relative_to(base)) if self.path.is_relative_to(base) else str(self.path)

    def mount_check(self, obj):
        if self.mount:
            point = probe(self.mount)
            parent = probe(self.mount.parent)
            if (not point or not parent or point.identity.kind == stat.S_IFLNK
                    or point.identity.mount == parent.identity.mount or not obj
                    or obj.identity.mount != point.identity.mount):
                raise ValueError("Required mount unavailable or a nested mount intervenes. Check findmnt.")

    def canary_check(self, obj):
        if self.canary:
            mark = probe(self.canary)
            if mark:
                require_type(mark, False)
                if not obj or mark.identity.mount != obj.identity.mount:
                    raise ValueError("Canary crosses a mount boundary.")
                return mark.identity

    def link_check(self):
        if self.link:
            location = self.inspected_path or self.path
            obj = probe(location)
            if obj:
                if obj.identity.kind != stat.S_IFLNK:
                    raise ValueError("A non-link occupies the declared link. Inspect it manually.")
                with opened(location) as (fd, current):
                    if current != obj:
                        raise ValueError("Link changed during inspection.")
                    if os.readlink("", dir_fd=fd) == self.link:
                        return obj
            return None


def resource(base, group, key, spec, model, *, inspected=None):
    path = base/bind_path(key, model)
    if ".." in path.parts:
        raise ValueError("Resource traversal is not allowed.")
    allowed(path, base)
    if inspected:
        allowed(inspected, base)
    location = inspected or path
    target = location
    if group == "files" and key.endswith(("/", "/.")):
        raise ValueError("A file declaration must name a file.")
    if link := spec.get("symlink"):
        if group == "files" and link.endswith(("/", "/.")):
            raise ValueError("Use a regular file as the declared target.")
        if not path.is_relative_to(base) or link.startswith("//"):
            raise ValueError("Use a stack-local link with an unambiguous target.")
        raw = location.parent/link
        target = Path(os.path.normpath(raw))
        if ".." in raw.parts:
            # Lexical '..' is valid only if the components it cancels are real directories.
            current = Path("/")
            for part in raw.parts[1:]:
                if part == "..":
                    obj = probe(current)
                    if obj or not location.parent.is_relative_to(current) or not current.is_relative_to(base):
                        require_type(obj, True)
                    current = current.parent
                else:
                    current /= part
        allowed(target, base)
        if target.is_relative_to(location) or location.is_relative_to(target):
            raise ValueError("Refusing a circular link.")
    mount = spec.get("require_mount")
    if spec.get("backup") == "mountpoint":
        if mount and mount is not True and base/mount != target:
            raise ValueError("A mountpoint policy requires the object itself to be mounted.")
        mount = True
    if spec.get("backup") == "symlink" and not spec.get("symlink"):
        # Inspect an existing link without acquiring permission to manufacture one.
        obj = probe(location)
        if not obj or obj.identity.kind != stat.S_IFLNK:
            raise ValueError("Expected an existing link. Declare its target before preparation.")
        with opened(location) as (fd, current):
            if obj != current:
                raise ValueError("Link changed during inspection.")
            return resource(base, group, key, {**spec, "symlink": os.readlink("", dir_fd=fd)}, model, inspected=inspected)
    if mount is True:
        mount = target
    elif mount:
        if not settings.valid_path(mount):
            raise ValueError("Invalid mount path.")
        mount = base/mount
        if not target.is_relative_to(mount):
            raise ValueError("Target must be on the specified mounted filesystem.")
    marker = spec.get("canary")
    if marker and (not settings.valid_path(marker, relative=True) or marker.endswith(("/", "/."))):
        raise ValueError("Canary must be a relative file without traversal.")
    if marker:
        allowed(target/marker, base)
    return Resource(key, path, target, group == "directories", spec, mount,
                    target/marker if marker else None, inspected)


def storage_identity(resources):
    """Current facts only. Used independently of setup history or advisory lint results."""
    facts = []
    for item in resources:
        if not (item.mount or item.canary or item.link):
            continue
        obj = probe(item.target)
        require_type(obj, item.directory)
        item.mount_check(obj)
        link = item.link_check()
        if item.link and not link:
            raise ValueError("Missing or incorrect declared storage link.")
        marker = item.canary_check(obj)
        if item.canary and not marker:
            raise ValueError("Required storage canary missing. Investigate before starting.")
        facts.append((item.key, obj.identity, link and link.identity, marker))
    return facts


@dataclass
class Change:
    path: Path
    before: Object | None
    kind: str
    owner: tuple = (None, None)
    mode: int | None = None
    link: str | None = None


@dataclass(eq=False)
class Item:
    group: str
    key: str
    status: str = "ready"
    description: str = ""
    resource: Resource | None = None
    actions: list = field(default_factory=list)
    external: bool = False
    descendant_changes: int = 0
    inherited_change: bool = False
    recreate: bool = False
    privileged: bool = False
    established: bool = False
    marker: Identity | None = None
    link_before: Object | None = None
    pinned: Identity | None = None
    ancestors: list = field(default_factory=list)
    descendants: dict = field(default_factory=dict)

    def block(self, reason, status="blocked"):
        self.status, self.description = status, reason
        self.actions.clear()
        self.descendant_changes = 0
        self.inherited_change = False

    def report(self):
        row = dict(group=self.group, key=self.key, status=self.status, detail=self.description)
        if self.resource:
            row.update(path=str(self.resource.path), target=str(self.resource.target))
        if self.actions:
            row.update(changes=len(self.actions), privileged=self.privileged,
                       external=self.external, recursive=bool(self.descendant_changes),
                       descendantChanges=self.descendant_changes, inheritedChange=self.inherited_change)
        return row


def describe(error):
    if isinstance(error, PermissionError):
        return "Insufficient permission to inspect this resource."
    if isinstance(error, OSError):
        return f"Filesystem operation failed ({error.strerror or 'unknown error'}). Inspect the resource."
    return str(error)


def attributes(spec, declarations):
    mode = int(spec["mode"], 8) if "mode" in spec else None
    return accounts.ownership(spec.get("owner"), declarations), mode


def changes(obj, owner, mode):
    return (obj is None or mode is not None and obj.mode != mode
            or any(v is not None and v != old for v, old in zip(owner, (obj.uid, obj.gid))))


def inherited(parent, directory):
    child = {}
    if parent.get("recursive_owner"):
        child["owner"] = parent["owner"]
    key = "directory_mode" if directory else "file_mode"
    if key in parent:
        child["mode"] = parent[key]
    return child


class Plan:
    """An in-memory snapshot. Derive all destinations and conflicts before proposing changes."""
    def __init__(self, base, setup, model, values, secrets, history, recursive, admin=None,
                 *, unavailable=frozenset(), protected=()):
        self.base = base
        self.admin = admin or (os.geteuid(), os.getegid())
        self.accounts = setup.get("accounts", {})
        self.items = []
        self.parents = {}
        self.by_path = {}
        self.protected = set(protected)
        self.skipped = []
        self.recursive = recursive
        self.unlocated = False
        self.unknown_storage = False
        self.scanned = 0
        self.limit = 100000
        self.base_id = probe(base).identity
        self.inspect_accounts()
        resources = []
        objects = {}

        inspect_only = set()

        def reserve(item, path):
            if path in self.protected or self.protected.intersection(path.parents):
                raise ValueError("Selected deployment files cannot be prepared as application data.")
            for identity in self.identities(path):
                previous = objects.setdefault(identity, item)
                if previous is not item:
                    item.block("Duplicate resolved resource. Keep one declaration.", "invalid")
                    previous.block(item.description, "invalid")

        for group in ("directories", "files"):
            for key, spec in setup.get(group, {}).items():
                item = Item(group, key)
                resources.append(item)
                try:
                    # Reserve even an unresolved declaration. A sibling or a
                    # recursive rule must never stand in for a missing prerequisite.
                    path = None
                    try:
                        path = base/bind_path(key, model)
                        self.by_path[path] = item
                        reserve(item, path)
                        if "symlink" in spec:
                            # Attribute resolution may fail. Still protect the intended
                            # target from a sibling declaration or an inherited chmod.
                            link = resolved({"symlink":spec["symlink"]}, values, secrets, unavailable)
                            target = resource(base, group, key, link, model).target
                            self.by_path[target] = item
                            reserve(item, target)
                    except (OSError, ValueError):
                        self.unlocated = True
                        if path is None and any(k in spec for k in ("require_mount", "canary", "symlink")):
                            self.unknown_storage = True
                        raise
                    spec = resolved(spec, values, secrets, unavailable)
                    obj = item.resource = resource(base, group, key, spec, model)
                    if spec.keys() == {"backup"} and spec["backup"] in ("symlink", "mountpoint"):
                        # Preserving an observed boundary grants no authority to create
                        # or change it, even through a recursive parent declaration.
                        inspect_only.add(item)
                        if obj.link:
                            reserve(item, obj.target)
                            self.by_path[obj.target] = item
                    if obj.link or obj.mount or obj.canary or not obj.target.is_relative_to(base):
                        item.group = "storage"
                    if obj.canary:
                        reserve(item, obj.canary)
                except (OSError, ValueError) as error:
                    if item.status != "invalid":
                        self.problem(item, error)

        # Both the link's parent and the target's parent can have explicit
        # requirements. Inspect and schedule them before the child in either spelling.
        visiting, inspected = set(), set()

        def visit(item):
            if item in inspected:
                return
            if item in visiting or len(visiting) >= 128:
                item.block("Circular or excessively nested resource declarations.", "invalid")
                return
            visiting.add(item)
            if obj := item.resource:
                for path in (obj.target, obj.path) if obj.link else (obj.path,):
                    for directory in path.parents:
                        if parent := self.by_path.get(directory):
                            visit(parent)
                            break
            visiting.remove(item)
            inspected.add(item)
            self.items.append(item)
            if item.status == "ready":
                try:
                    if item in inspect_only:
                        item.pinned = storage_identity([item.resource])[0][1]
                        item.description = "existing storage · backup policy only"
                        return
                    self.inspect_resource(item, history)
                    if self.unknown_storage and item.actions:
                        raise Incomplete("Resolve the storage bind location before preparing potentially overlapping paths.")
                except (OSError, ValueError) as error:
                    self.problem(item, error)

        for item in resources:
            visit(item)

    def markers(self):
        return {path for item in self.items if (r := item.resource) and r.canary
                for path in (r.canary, r.path/r.spec["canary"])}

    @staticmethod
    def problem(item, error):
        unavailable = isinstance(error, (PermissionError, Incomplete))
        item.block(describe(error), "unknown" if unavailable else "blocked")
        item.privileged = isinstance(error, PermissionError) and os.geteuid() != 0

    @staticmethod
    def identities(path):
        yield path
        if obj := probe(path):
            yield obj.identity.dev, obj.identity.ino

    def inspect_accounts(self):
        ids = {}
        for name, spec in self.accounts.items():
            item = Item("accounts", name)
            self.items.append(item)
            uid, gid = spec["uid"], spec.get("gid", spec["uid"])
            for ident in (("uid", uid), ("gid", gid)):
                other = ids.setdefault(ident, item)
                if other is not item:
                    item.block("Conflicting declared identity.", "invalid")
                    other.block(item.description, "invalid")
            if item.status != "ready":
                continue
            try:
                create = accounts.status(name, spec)
                item.description = f"{uid}:{gid} · locked system account"
                if create:
                    item.status = "create"
                    item.description += " · create " + create
                    item.privileged = bool(os.geteuid())
            except (OSError, ValueError) as error:
                self.problem(item, error)

    def parents_for(self, item, path, mount, allow_create=False):
        parent = path.parent
        pending = []
        while not (current := probe(parent)):
            if not allow_create or not parent.is_relative_to(self.base) or parent == self.base:
                raise ValueError("Parent directory missing. Prepare the external path first.")
            pending.append(parent)
            parent = parent.parent
        require_type(current, True)
        if current.identity.mount != mount:
            raise ValueError("Unexpected mount boundary. Review the path and require_mount declaration.")
        self.parents[parent] = current.identity
        for directory in reversed(pending):
            if directory not in self.by_path:
                ancestor = next((self.by_path[d] for d in directory.parents if d in self.by_path), None)
                rule = inherited(ancestor.descendants, True) if ancestor else {}
                owner, mode = attributes(rule, self.accounts)
                self.propose(item, directory, None, True, rule)
                if os.geteuid() and mode is not None and mode & 0o300 != 0o300:
                    item.privileged = True
        if os.geteuid() and not os.access(parent, os.W_OK | os.X_OK):
            item.privileged = True
        return current

    def descendant(self, item, path, obj, mount, spec):
        self.scanned += 1
        if self.scanned > self.limit:
            raise ValueError("Recursive inspection limit reached. Narrow the declaration.")
        if not obj or obj.identity.mount != mount:
            raise ValueError("Missing descendant or nested mount. Refusing recursive changes.")
        directory = obj.identity.kind == stat.S_IFDIR
        if path in self.by_path or path == item.resource.canary:
            return
        require_type(obj, directory)
        if path in self.protected:
            raise ValueError("Recursive rule includes a selected deployment file.")
        allowed(path, self.base)
        self.propose(item, path, obj, directory, inherited(spec, directory))
        if directory:
            self.children(item, path, obj, spec)

    def children(self, item, path, obj, spec):
        if len(path.parts) > 128:
            raise ValueError("Recursive depth limit exceeded.")
        self.parents[path] = obj.identity
        with opened(path) as (fd, current):
            if obj.identity != current.identity:
                raise ValueError("Directory identity changed during inspection.")
            with os.scandir(f"/proc/self/fd/{fd}") as entries:
                for entry in entries:
                    child = path/entry.name
                    self.descendant(item, child, probe(child), obj.identity.mount, spec)

    def propose(self, item, path, obj, directory, spec):
        owner, mode = attributes(spec, self.accounts)
        if not changes(obj, owner, mode):
            return
        if obj and obj.mode & 0o6000:
            raise ValueError("Review special permission bits before changing attributes.")
        if os.geteuid() and (obj and obj.uid != os.geteuid() or
                owner[0] not in (None, os.geteuid()) or owner[1] not in (None, *os.getgroups(), os.getegid())):
            item.privileged = True
        item.actions.append(Change(path, obj, "directory" if directory else "file", owner, mode))

    def inspect_resource(self, item, history):
        res = item.resource
        path = res.target
        spec = res.spec
        # An owner-only override applies to the child, not its entire subtree.
        # Carry inherited descendant policy separately from this object's attributes.
        if res.canary:
            for directory in res.canary.parents:
                if directory == path:
                    break
                if directory in self.by_path:
                    raise ValueError("Declare the canary on the more specific directory so its requirements apply.")
        inherited_rule = {}
        for parent in path.parents:
            above = self.by_path.get(parent)
            if not above:
                continue
            if (above.status in ("blocked", "invalid", "unknown") or not above.resource
                    or not above.resource.directory or above.resource.target != parent):
                raise ValueError("Resolve the parent declaration first.")
            item.ancestors.append(above)
            if len(item.ancestors) == 1:
                item.descendants.update(above.descendants)
                inherited_rule = {k: v for k, v in inherited(above.descendants, res.directory).items() if k not in spec}
                spec.update(inherited_rule)
        if res.link:
            for parent in res.path.parents:
                above = self.by_path.get(parent)
                if not above:
                    continue
                if (above.status not in ("ready", "create", "change") or not above.resource.directory
                        or above.resource.target != parent):
                    raise ValueError("Resolve the declared link parent before creating its child.")
                item.ancestors.append(above)
        if res.directory:
            for key in ("directory_mode", "file_mode", "recursive_owner"):
                if key in spec:
                    item.descendants[key] = spec[key]
            if spec.get("recursive_owner"):
                item.descendants["owner"] = spec["owner"]
        if spec.get("owner"):
            for name in spec["owner"].split(":"):
                if name in self.accounts and any(row.key == name and row.status in ("blocked", "invalid", "unknown")
                                                 for row in self.items):
                    raise ValueError("Resolve the declared account first.")
        obj = probe(path)
        external = not path.is_relative_to(self.base)
        if obj or res.link or external:
            require_type(obj, res.directory)
        item.pinned = obj and obj.identity
        res.mount_check(obj)
        if os.geteuid() and not obj and any(
                a.path in path.parents and (a.owner[0] not in (None, os.geteuid())
                                            or a.mode is not None and a.mode & 0o300 != 0o300)
                for above in item.ancestors for a in above.actions):
            item.privileged = True
        if obj and obj.identity.mount != self.base_id.mount:
            if not external and not res.mount:
                raise ValueError("Unexpected stack-local mount. Declare require_mount explicitly.")
            external = True
        if obj is None:
            self.parents_for(item, path, self.base_id.mount, allow_create=True)
        else:
            parent = probe(path.parent)
            self.parents[path.parent] = parent.identity
        item.description = " ".join(p for p in (
            spec.get("owner"), spec.get("mode"), "mounted" if res.mount else None) if p)
        if res.directory and any(item.descendants.get(k) for k in ("recursive_owner", "file_mode", "directory_mode")):
            if self.recursive and obj:
                if self.unlocated:
                    raise Incomplete("Resolve all resource locations before applying recursive changes.")
                # Count only the scan. The root, link and marker are separate actions.
                before = len(item.actions)
                self.children(item, path, obj, item.descendants)
                item.descendant_changes = len(item.actions) - before
                if item.descendant_changes:
                    rules = item.descendants
                    for key, label in (("owner", "tree owner"), ("directory_mode", "directories"), ("file_mode", "files")):
                        if key in rules and (key != "owner" or rules.get("recursive_owner")):
                            item.description += f" · {label} {rules[key]}"
            elif not self.recursive:
                self.skipped.append(item.key)
        if res.canary:
            item.marker = res.canary_check(obj)
            item.established = bool(item.marker)
            if not item.established:
                if obj:
                    self.parents[path] = obj.identity
                item.recreate = str(Path(spec["canary"])) in history.get(res.history_key(self.base), ())
                if item.recreate:
                    item.description += " · ESTABLISHED CANARY MISSING. Investigate storage before recreation."
                else:
                    item.description += " · establish " + spec["canary"]
        self.propose(item, path, obj, res.directory, spec)
        if obj and inherited_rule and changes(obj, *attributes(inherited_rule, self.accounts)):
            item.inherited_change = True
        if res.canary and not item.established:
            if res.canary.parent != path:
                self.parents_for(item, res.canary, obj.identity.mount if obj else self.base_id.mount,
                                 allow_create=not external)
            item.actions.append(Change(res.canary, None, "canary"))
            if os.geteuid() and ((obj and not os.access(path, os.W_OK))
                                 or "mode" in spec and int(spec["mode"], 8) & 0o300 != 0o300):
                item.privileged = True
        item.external = external and bool(item.actions)
        if res.link:
            item.link_before = probe(res.path)
        if res.link and not res.link_check():
            parent = self.parents_for(item, res.path, self.base_id.mount, allow_create=True)
            uid, mode = parent.uid, parent.mode
            for above in (*item.ancestors, item):
                for change in above.actions:
                    if change.path == res.path.parent:
                        if change.owner[0] is not None:
                            uid = change.owner[0]
                        if change.mode is not None:
                            mode = change.mode
            if uid not in (0, self.admin[0]) or mode & 0o022:
                raise ValueError("Use a private administrator-controlled link directory.")
            before = probe(res.path)
            item.description += " · correct symlink" if before else " · create symlink"
            item.actions.append(Change(res.path, before, "link", link=res.link))
        item.description = item.description.removeprefix(" · ")
        if item.actions:
            item.status = "change" if any(a.before for a in item.actions) else "create"
            if item.recreate:
                item.status = "blocked"

    def apply(self, item, *, recreate=False):
        if item.status not in ("create", "change") and not (item.recreate and recreate and item.actions):
            raise ValueError("Item is not eligible for automatic execution.")
        if item.group == "accounts":
            accounts.create(item.key, self.accounts[item.key])
            return
        res = item.resource
        for name in (res.spec.get("owner", ""), item.descendants.get("owner", "")):
            if any(accounts.status(k, self.accounts[k]) for k in name.split(":") if k in self.accounts):
                raise ValueError("Prepare the declared account first.")
        if res.link:
            if probe(res.path) != item.link_before:
                raise ValueError("Storage link changed before preparation.")
            if item.actions[-1].kind == "link" and (parent := probe(res.path.parent)):
                if (parent.identity != self.parents.get(res.path.parent) or
                        parent.uid not in (0, self.admin[0]) or parent.mode & 0o022):
                    raise ValueError("Prepare the private link directory before changing its target.")
        for action in item.actions:
            for above in item.ancestors:
                parent = probe(above.resource.target)
                if not parent or parent.identity != above.pinned:
                    raise ValueError("Parent changed or is not prepared. Inspect again.")
                above.resource.mount_check(parent)
                if above.resource.link and not above.resource.link_check():
                    raise ValueError("Prepare the declared parent link first.")
                if above.resource.canary and (not above.marker or above.resource.canary_check(parent) != above.marker):
                    raise ValueError("Parent storage canary missing or changed.")
            if action.kind == "directory" and action.before is None and action.path in self.parents:
                # A shared implicit parent was created by an earlier declaration.
                if not (prepared := probe(action.path)) or prepared.identity != self.parents[action.path]:
                    raise ValueError("Prepared parent changed. Inspect again.")
                continue
            current = probe(res.target)
            if item.pinned and (not current or current.identity != item.pinned):
                raise ValueError("Resource replaced before execution. Inspect again.")
            res.mount_check(current)
            if item.established and res.canary_check(current) != item.marker:
                raise ValueError("Canary changed before execution.")
            identity = self.execute(action)
            if not item.pinned and action.path == res.target:
                item.pinned = identity
            if action.kind == "canary":
                item.marker, item.established = identity, True

    def execute(self, change):
        path = change.path
        with opened(path.parent) as (parent, info):
            if info.identity != self.parents.get(path.parent) or probe(path) != change.before:
                raise ValueError("Resource identity changed. Reinspect before continuing.")
            if change.kind == "link":
                if info.uid not in (0, self.admin[0]) or info.mode & 0o022:
                    raise ValueError("Link directory is no longer private.")
                if change.before:
                    require_link = change.before.identity.kind == stat.S_IFLNK
                    if not require_link:
                        raise ValueError("Refusing to replace a non-link.")
                    # Link correction only in a private administrator-controlled
                    # parent. Recheck immediately, create exclusively, never replace a file.
                    if probe(path) != change.before:
                        raise ValueError("Link changed. Inspect again.")
                    os.unlink(path.name, dir_fd=parent)
                os.symlink(change.link, path.name, dir_fd=parent)
                if self.admin[0] != os.geteuid():
                    os.chown(path.name, *self.admin, dir_fd=parent, follow_symlinks=False)
                return
            directory = change.kind == "directory"
            created = change.before is None
            if created and directory:
                os.mkdir(path.name, 0o700, dir_fd=parent)
            flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY if created and not directory else os.O_PATH
            fd = os.open(path.name, flags | os.O_NOFOLLOW, 0o600, dir_fd=parent)
            try:
                current = inspect_fd(fd, path)
                require_type(current, directory)
                if created:
                    if current.identity.mount != info.identity.mount or current.uid != os.geteuid():
                        raise ValueError("New resource changed or crossed a mount.")
                elif current != change.before:
                    raise ValueError("Resource changed. Reinspect before continuing.")
                owner = tuple((default if created else old) if v is None else v
                              for v, default, old in zip(change.owner, self.admin, (current.uid, current.gid)))
                mode = change.mode if change.mode is not None else (
                    (0o755 if directory else 0o644) if created else current.mode)
                pinned = f"/proc/self/fd/{fd}"
                if owner != (current.uid, current.gid):
                    os.chown(pinned, *owner)
                if mode != current.mode:
                    os.chmod(pinned, mode)
                result = inspect_fd(fd, path)
                if changes(result, owner, mode) or result.identity != current.identity:
                    raise ValueError("Filesystem did not retain requested ownership or permissions.")
                if probe(path) != result or not directory and result.links != 1:
                    raise ValueError("Resource changed during preparation. Inspect again.")
                if directory:
                    self.parents[path] = result.identity
                return result.identity
            finally:
                os.close(fd)


def declarations(base, model, state, destination=None, *, complete=False):
    """Resolve only storage prerequisites. Never import setup progress or evaluate waivers."""
    if state.ambiguous or any(p["result"] in ("invalid", "failed") for p in state.problems):
        raise Incomplete("Cannot verify storage declarations. Review stack configuration.")
    result = []
    materialized = {}
    # An explicitly included parent must be identified before any of its descendants.
    pending = [(group,key,spec) for group in ("directories","files")
               for key,spec in state.values.get(group, {}).items()]
    selected = []
    for group,key,spec in pending:
        if complete or spec.get("backup") in ("symlink","mountpoint") or spec.keys() & {"symlink","require_mount","canary"}:
            selected.append((base/bind_path(key,model), group, key, spec))
    for logical, group, key, spec in sorted(selected, key=lambda row:len(row[0].parts)):
        fields = {k: v for k, v in spec.items() if k in ("symlink", "require_mount", "canary")}
        if spec.get("backup") in ("symlink", "mountpoint") or complete and "backup" in spec:
            fields["backup"] = spec["backup"]
        if not fields and not complete:
            continue
        if state.env is None and any(disclosure.references(str(v)) for v in fields.values()):
            raise Incomplete("Cannot verify storage interpolation inputs.")
        if settings.MOUNT_REF.fullmatch(key) and state.private_fields & {"*", "volumes"}:
            raise Incomplete("Cannot select storage from classified bind references.")
        required = {k for k, v in state.values.get("environment", {}).items()
                    if v.get("required", "generate" in v) and not state.variables.get(k)}
        attrs = resolved(fields, state.variables, state.classified, required)
        if destination and destination != base:
            # During restore check the staged local objects and the external
            # dependencies they will refer to at their final destination.
            path = base/bind_path(key, model)
            if path.is_relative_to(destination):
                path = base/path.relative_to(destination)
            if not path.is_relative_to(base) and attrs.get("symlink"):
                raise ValueError("Expected a stack-local storage link.")
            link = attrs.get("symlink")
            if link:
                # Check the original link bytes at staging, but project
                # resolution through the final parent, including absolute links.
                placed = destination/path.relative_to(base)
                logical = Path(os.path.normpath(placed.parent/link))
                attrs["symlink"] = str(base/logical.relative_to(destination)
                                       if logical.is_relative_to(destination) else logical)
            mount = attrs.get("require_mount")
            if isinstance(mount, str) and Path(mount).is_relative_to(destination):
                attrs["require_mount"] = str(base/Path(mount).relative_to(destination))
            item = resource(base, group, str(path), attrs, model)
            if link:
                item.spec["symlink"] = link
            item.key = key
        else:
            # Read-only inspection may descend through a reviewed parent link.
            # Preparation still uses resource() without redirection and will not
            # modify anything through a linked parent.
            parent = next((p for p in logical.parents if p in materialized), None)
            inspected = materialized[parent]/logical.relative_to(parent) if parent else None
            item = resource(base, group, key, attrs, model, inspected=inspected)
            if group == "directories" and item.link and spec.get("backup") == "contents":
                if not item.link_check():
                    raise ValueError("Declared storage link changed.")
                materialized[logical] = item.target
        result.append(item)
    return result


def declared_storage(base, model, state, destination=None):
    return storage_identity(declarations(base, model, state, destination))


def operational_state(base):
    import argparse
    import show

    import lint
    try:
        docs = [show.read_document(p) for p in native.operational_files(base)]
    except (show.Invalid, lint.Limit) as error:
        raise Incomplete("Cannot read storage declarations. Review Compose inputs.") from error
    state = settings.resolve(docs, argparse.Namespace(stage="operation", env_file=None))
    if not state.trusted:
        raise Incomplete("Cannot verify storage inputs. Review file ownership.")
    return state


def operational_storage(base, model, destination=None):
    return declared_storage(base, model, operational_state(base), destination)
