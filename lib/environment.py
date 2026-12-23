# File:        lib/environment.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Discover deployment questions and edit individual Compose .env assignments.
# SPDX-License-Identifier: 0BSD
import base64
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import secrets
import socket
import uuid

import disclosure
import lint
import localfiles
import native
import settings
import show

ASSIGN = re.compile(r'([ \t]*(?:export[ \t]+)?([a-zA-Z_]\w*)[ \t]*=[ \t]*)(.*)', re.ASCII)
SYSTEM = native.CONTROLS | {"PWD", "LC_ALL"}


def generate(method):
    if method == "uuid":
        return str(uuid.uuid4())
    match = settings.GENERATOR.fullmatch(method)
    if not match or int(match[2]) > 256:
        raise ValueError("Unsupported credential generator.")
    raw = secrets.token_bytes(int(match[2]))
    if match[1] == "hex":
        return raw.hex()
    if match[1] == "base64":
        return base64.b64encode(raw).decode("ascii")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def encode(value):
    if "\0" in value or len(value) > 65536:
        raise ValueError("Use a shorter deployment value without NUL characters.")
    # Compose double-quoted dotenv strings support escapes and interpolation.
    # Quoting even plain strings preserves hashes, whitespace and leading zeros.
    if not value or re.fullmatch(r"[a-zA-Z0-9_./:@%+-]+", value):
        return value
    return json.dumps(value, ensure_ascii=False).replace("$", "$$")


def split(text):
    """Recognize one complete assignment. Never edit inside a quoted continuation."""
    match = ASSIGN.fullmatch(text)
    if not match:
        return
    value = match[3]
    if value.startswith(("'", '"')):
        close = re.fullmatch(r"""(['"])(?:\\.|(?!\1)[^\\])*\1([ \t]*(?:#.*)?)""", value)
        if not close:
            return
        suffix = close[2]
    else:
        comment = re.search(r"[ \t]#", value)
        suffix = value[len(value[:comment.start() if comment else None].rstrip(" \t")):]
    return match[2], match[1], value[:len(value)-len(suffix)], suffix


def template(raw):
    """Comment out every suggestion. Do not copy active or ambiguous dotenv syntax."""
    lines = []
    slots = set()
    seen = set()
    for line in (raw or b"").decode("utf-8-sig").splitlines():
        if line.lstrip().startswith("#") or not line.strip():
            lines.append(line)
        elif (assignment := split(line)) and assignment[0] not in seen:
            seen.add(assignment[0])
            slots.add(len(lines))
            lines.append("# " + line)
        else:
            return None
    return "\n".join(lines) + ("\n" if lines else ""), slots


def edit(raw, changes, template_text=None):
    """Replace only explicitly accepted keys. Refuse ambiguous edits, even on append."""
    text, slots = (raw.decode(), set()) if raw is not None else template_text or ("", set())
    bom = "\ufeff" if text.startswith("\ufeff") else ""
    lines = text.removeprefix(bom).splitlines(True)
    pending = dict(changes)
    seen = set()
    eol = "\r\n" if "\r\n" in text else "\n"
    for i, line in enumerate(lines):
        body = line.rstrip("\r\n")
        suffix = line[len(body):]
        if not body.strip():
            continue
        example = i in slots
        if body.lstrip().startswith("#") and not example:
            continue
        assignment = split(body[2:] if example else body)
        if not assignment:
            if example:
                continue
            raise ValueError("Complex .env syntax. Edit it manually and resume setup.")
        key, prefix, _, comment = assignment
        if key in changes and key in seen:
            raise ValueError(f"Duplicate {key} assignments. Reconcile .env manually.")
        seen.add(key)
        if key in pending:
            value = pending.pop(key)
            lines[i] = ("# " + key + "=" if value is None else prefix + encode(value)) + comment + suffix
    for key, value in pending.items():
        if value is not None:
            if lines and not lines[-1].endswith("\n"):
                lines.append(eol)
            lines.append(key + "=" + encode(value) + eol)
    return (bom + "".join(lines)).encode()


def expressions(text, values, usage=None):
    missing = set()
    def record(name, style):
        if style == show.MISSING:
            missing.add(name)
    try:
        value = "".join(v for v, _ in show.bounded(show.interpolate(text, values, record, usage=usage)))
    except (lint.Limit, show.Partial):
        raise ValueError("Review unsupported interpolation in the selected recipe.") from None
    return (None if missing else value.replace("$$", "$")), missing


@dataclass
class Variable:
    name: str
    spec: dict = field(default_factory=dict)
    secret: bool = False
    present: bool = False
    empty: bool = False
    required: bool = False
    nonempty: bool = False
    defaults: list = field(default_factory=list)
    example: str | None = None
    service_input: bool = False
    private_default: bool = False

    @property
    def missing(self):
        return self.required and (not self.present or self.nonempty and self.empty)

    def suggested(self, values):
        """Return an action and an optional value. Never manufacture a credential here."""
        if self.present:
            return ("deferred" if self.missing else "keep"), None
        if self.service_input:
            return "review", None
        if self.defaults:
            # Materializing a competing suggestion can change multiple native defaults.
            return ("review" if self.required else "default"), None
        if "generate" in self.spec:
            return "generate", None
        if "default" in self.spec:
            value, missing = expressions(self.spec["default"], values)
            if not missing and (value or not self.nonempty):
                return "write", value
            return "deferred", None
        if self.name == "DOCKER_HOSTNAME":
            return "write", socket.gethostname()
        if self.example is not None:
            return "example", self.example
        return "deferred", None


class Environment:
    def __init__(self, docs, state, args):
        self.docs, self.state, self.args = docs, state, args
        self.base = Path(docs[0].args.file).parent
        self.notes = []
        self.inputs = state.inputs.copy()
        self.service_keys = set()
        self.file_profiles = []
        self.service_texts = []
        self.private_texts = set()
        files = {}
        for doc in docs:
            native.references(doc.root, self.base, files, None)
        self.inputs.update(files)
        self.path = native.selected_environment(self.base, args, self.inputs)
        self.service_files = [raw for path, raw in files.items() if path != self.path and raw is not None]
        self.raw = self.inputs[self.path]
        if self.raw is not None and self.path.lstat().st_nlink != 1:
            raise ValueError("Refusing a hard-linked deployment environment.")
        self.metadata = state.values.get("environment", {})
        self.texts = []
        self.mount_texts = []
        self.initial = self.raw is None
        self.accepted = {}
        self.passthrough = []
        for doc in docs:
            for node, path, key in show.walk(doc.root):
                if key:
                    continue
                value = node.value
                if len(path) >= 3 and path[0] == "services" and path[2] == "environment":
                    if len(path) == 4 and not node.event.style and value.lower() in ("", "~", "null"):
                        self.passthrough.append(path[3])
                    elif len(path) == 3 and settings.VARIABLE.fullmatch(value):
                        self.passthrough.append(value)
                if "$" in value:
                    self.texts.append(value)
                    if disclosure.replacement(path, value, state.classified | state.historical):
                        self.private_texts.add(value)
                    if ("volumes" in path or path[:1] == ("name",) or node.event.anchor
                            or path and path[0].startswith("x-") and path[0] != "x-docker-kit"):
                        self.mount_texts.append(value)
            services = doc.root.fields().get("services")
            for spec in services.fields().values() if services and services.mapping else ():
                field = spec.fields().get("env_file")
                if not field:
                    continue
                profiles = spec.fields().get("profiles")
                profiles = {n.value for n in profiles.children} if profiles else set()
                supplied = set()
                for entry in ([field] if field.mapping or field.value is not None else field.children):
                    fields = entry.fields()
                    name = fields.get("path", entry).value
                    if not name:
                        continue
                    if self.base/name == self.path:
                        if not ("required" in fields and fields["required"].value == "false"):
                            self.file_profiles.append(profiles)
                        continue
                    for key_name, raw in disclosure.assignments(files.get(self.base/name)):
                        self.service_keys.add(key_name)
                        if "$" in raw and not raw.startswith("'") and not (
                                fields.get("format") and fields["format"].value == "raw"):
                            # Earlier assignments can satisfy service-local references.
                            # Compose still establishes actual validity and precedence.
                            row = split("V=" + raw)
                            text = row[2] if row else raw
                            refs = disclosure.references(text) - supplied
                            if refs:
                                self.service_texts.append((profiles, text, refs))
                                if key_name in state.classified:
                                    self.private_texts.add(text)
                        supplied.add(key_name)
        for group in ("directories", "files"):
            for spec in state.values.get(group, {}).values():
                self.texts.extend(v for v in spec.values() if isinstance(v, str) and "$" in v)
        for name, spec in self.metadata.items():
            if "$" in spec.get("default", ""):
                self.texts.append(spec["default"])
                if name in state.classified:
                    self.private_texts.add(spec["default"])
        self.names = set(self.metadata)
        for _, _, refs in self.service_texts:
            self.names.update(refs)
        for text in self.texts:
            self.names.update(disclosure.references(text))
        self.names.update(self.passthrough)
        self.examples = {}
        self.foundation = None
        try:
            example = localfiles.read(self.base/".env.example")
            self.inputs[self.base/".env.example"] = example
            self.foundation = template(example)
            if self.foundation is None:
                self.notes.append("Complex .env.example. Using a sparse file.")
            else:
                for line in (example or b"").decode("utf-8-sig").splitlines():
                    if row := split(line):
                        value = row[2]
                        self.examples[row[0]] = value if value and not re.search(r"""['"$\\]""", value) else None
        except (ValueError, OSError, lint.Limit):
            self.notes.append("Cannot safely read .env.example. Using a sparse file.")
        self.names.update(self.examples)
        self.keys = [name for name, _ in disclosure.assignments(self.raw)]
        self.names.update(self.keys)
        self.names = {k for k in self.names if settings.VARIABLE.fullmatch(k) and k not in SYSTEM}
        if len(self.names) > 1024:
            raise ValueError("Too many deployment variables.")
        project = next((d.root.fields()["name"].value for d in reversed(docs) if "name" in d.root.fields()), None)
        self.project = project if project and re.fullmatch("[a-z0-9][a-z0-9_-]*", project) else None
        if project and not self.project and "COMPOSE_PROJECT_NAME" in self.names:
            native.unavailable("Use an explicit project identity before referring to COMPOSE_PROJECT_NAME.")
        self.values = self.read_values(self.raw)
        self.refresh()

    def read_values(self, raw):
        if not raw and not self.names.intersection({"COMPOSE_PROJECT_NAME"}):
            return {}
        if (raw == self.state.inputs.get(self.path) and self.names <= self.state.probed):
            return self.state.variables.copy()
        return native.preview_values(self.base, self.project, raw, self.names, {})[0]

    def refresh(self):
        self.variables = {}
        self.secrets = disclosure.dependencies(self.state.classified, [self.raw, *self.service_files], self.metadata)
        self.private_fields = disclosure.properties(self.docs, self.secrets)
        self.state.private_fields.update(self.private_fields)
        self.state.classified.update(self.secrets)

        def add(name):
            if name not in self.names:
                return
            spec = self.metadata.get(name, {})
            item = self.variables.get(name)
            if not item:
                item = self.variables[name] = Variable(name, spec, name in self.secrets,
                                                      name in self.values, self.values.get(name) == "")
                item.nonempty = item.required = spec.get("required", "generate" in spec)
                item.example = self.examples.get(name)
                item.service_input = name in self.service_keys
            return item

        def discover(text, service_refs=None):
            private = text in self.private_texts or bool(disclosure.references(text) & self.secrets)

            def use(name, op, body):
                if service_refs is not None and name not in service_refs:
                    return
                item = add(name)
                if item is None:
                    return
                if op.endswith("?"):
                    if service_refs is not None:
                        self.service_requirements.setdefault(name, (item.required, item.nonempty))
                    item.required = True
                    item.nonempty |= op == ":?"
                if op.endswith("-"):
                    if body not in item.defaults:
                        item.defaults.append(body)
                    item.private_default |= private

            expressions(text, self.values, use)

        self.service_requirements = {}
        for key in self.metadata:
            add(key)
        for text in self.texts:
            discover(text)
        profiles = set(getattr(self.args, "profile", None) or self.values.get("COMPOSE_PROFILES", "").split(","))

        def active(wanted):
            return not wanted or "*" in profiles or not profiles.isdisjoint(wanted)

        self.needs_file = any(active(wanted) for wanted in self.file_profiles)
        for wanted, text, refs in self.service_texts:
            if active(wanted):
                discover(text, refs)
        for key in [*self.passthrough, *self.examples, *self.keys]:
            add(key)
        controls = {"COMPOSE_FILE", "COMPOSE_ENV_FILES", "COMPOSE_DISABLE_ENV_FILE", "COMPOSE_PROJECT_NAME",
                    "COMPOSE_PROFILES", "DOCKER_HOST", "DOCKER_CONTEXT"}
        self.conflicts = sorted(k for k in controls | set(self.variables) if k in os.environ
                                and os.environ[k].replace("$", "$$") != self.values.get(k))

    @property
    def unavailable(self):
        return {name for name, var in self.variables.items() if var.missing}

    @property
    def unsafe_bind(self):
        unavailable = self.unavailable
        return bool(self.private_fields & {"*", "volumes"}) or any(
            references & unavailable or expressions(text, self.values)[1]
            for text in self.mount_texts if (references := disclosure.references(text)))

    def resolved_services(self, active):
        """A successful active model supersedes service-file discovery hints.

        Local assignments, escaping and profile overrides can satisfy or remove
        a question. Never relax a Compose-source or metadata requirement.
        """
        if active is not None:
            for name, original in self.service_requirements.items():
                self.variables[name].required, self.variables[name].nonempty = original
            self.needs_file = False

    def ensure_file(self):
        if self.needs_file and self.raw is None:
            self.save({}, create=True)

    def save(self, changes, *, create=False):
        if not changes and not create:
            return
        if self.initial:
            updated = edit(None, self.accepted | changes, self.foundation)
        else:
            updated = edit(self.raw, changes)
        if self.raw == updated or not create and self.raw is None and not updated:
            return
        values = self.read_values(updated)
        if any((values[key].replace("$$", "$") if key in values else None) != value
               for key, value in changes.items()):
            raise ValueError("Compose did not read back the accepted values. Review .env manually.")
        localfiles.write(self.path, updated, self.raw, inputs=self.inputs)
        self.accepted.update(changes)
        self.raw, self.values = updated, values
        self.keys = [name for name, _ in disclosure.assignments(updated)]
        self.inputs[self.path] = updated
        self.refresh()
