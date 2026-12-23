# File:        lib/settings.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Typed stack preferences and discovery exclusions.
# SPDX-License-Identifier: 0BSD
"""Resolve authored preferences independently of operational checks."""
import argparse
import copy
import difflib
import json
import os
from pathlib import Path
import re
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import yaml
import backup_policy as policy
import config
import disclosure
import lint
import native
import show

from localfiles import LOCAL, private_directory

ENV_FIELDS = ("description", "required", "secret", "generate", "default")
COMMON = ("owner", "mode", "symlink", "require_mount", "backup")
DIRECTORY = COMMON + ("recursive_owner", "directory_mode", "file_mode", "canary")
ACCOUNT = re.compile(r"[a-z_][a-z0-9_-]{0,30}")
VARIABLE = re.compile(r"[a-zA-Z_][a-zA-Z_0-9]{0,127}")
MOUNT_REF = re.compile(r"([a-zA-Z0-9_][a-zA-Z0-9_.-]*):(/.*)")
GENERATOR = re.compile(r"(hex|base64|base64url):([1-9][0-9]{0,2})")


def valid_path(text, *, relative=False):
    return (bool(text) and text.isprintable() and len(text) <= 4096 and ".." not in Path(text).parts
            and text not in (".", "./", "/") and (not relative or not text.startswith("/")))


def fields(path):
    if not path:
        return ("ignore", "lint", "environment", "accounts", *policy.SCOPE, *policy.DEFAULTS)
    if path[0] in policy.DEFAULTS:
        return policy.fields(path)
    if path == ("lint",):
        return ("waivers",)
    if path == ("lint", "waivers") or len(path) == 1 and path[0] in ("environment", "accounts", *policy.SCOPE):
        return ()  # User-defined keys
    if len(path) == 2:
        return {"environment": ENV_FIELDS, "accounts": ("uid", "gid"),
                "directories": DIRECTORY, "files": COMMON}.get(path[0])
    return None


def resource_key(key):
    match = MOUNT_REF.fullmatch(key)
    if match:
        return "$" not in key and valid_path(match[2])
    return key.startswith(("./", "/")) and "$" not in key and valid_path(key)


def owner_syntax(text):
    parts = text.split(":")
    return (len(parts) <= 2 and any(parts) and all(not x or ACCOUNT.fullmatch(x)
            or re.fullmatch(r"[0-9]{1,10}", x) and int(x) < 4294967295 for x in parts))



BUILTIN = {"ignore": False, "lint": {"waivers": {}}, **policy.DEFAULTS}
LAYERS = ("builtin", "host", "recipe", "local", "cli")
SELECTOR = re.compile(r"([A-Z]+-\d+)(?:/([a-z0-9-]+))?(?:@([a-zA-Z0-9_.-]+))?")


def selector_error(name):
    match = SELECTOR.fullmatch(name)
    if len(name) > 320 or not match or len(match[3] or "") > 256:
        return "Use RULE[/subcheck][@service] with an exact service key."
    rule, check, _ = match.groups()
    catalog = lint.POLICY
    if rule not in catalog["rules"] and rule not in catalog["diagnostics"]:
        return "Unknown waiver rule. Check the rule catalog."
    if check:
        known = set(catalog["rules"].get(rule, {}).get("checks", ()))
        known.update(catalog["diagnostics"].get(rule, ()))
        known.update(k for k, v in catalog["inspection"].items() if v["rule"] == rule)
        if rule == "ID-02":
            known.update(("expectation", "directory-name"))
        if check not in known:
            return f"Unknown {rule} subcheck. Check verbose lint output."


def origin(entry):
    return entry["file"] + (f":{entry['line']}" if entry.get("line") else "")


def describe(value):
    # JSON double quotes are YAML-safe. Escape nonprintable characters alone
    # so non-BMP characters never turn into pairs of surrogate code points.
    text = json.dumps(value, ensure_ascii=False)
    return "".join(c if c.isprintable() else ascii(c)[1:-1] for c in text)


class Settings:
    """Keep snapshots per lower layer. Recipe fragments share one priority."""
    def __init__(self, defaults=BUILTIN):
        self.values = copy.deepcopy(defaults)
        self.origins = {}
        self.history = []
        self.problems = []
        self.snapshots = {}
        self.inputs = {}
        self.identity = None
        self.entries = 0
        self.local = None
        self.env = None
        self.variables = {}
        self.probed = set()
        self.trusted = True
        self.ambiguous = False
        self.historical = set()
        self.private_fields = set()
        self.classified = set()
        self.sensitive_paths = set()

    def problem(self, message, node=None, result="invalid"):
        mark = node.event.start_mark if node else None
        self.problems.append(dict(file=self.file, line=mark.line+1 if mark else None,
                                  column=mark.column+1 if mark else None, result=result, message=message))

    def merge(self, layer, mapping, locations=None):
        index = LAYERS.index(layer)
        for lower in LAYERS[:index]:
            if lower not in self.snapshots:
                self.snapshots[lower] = copy.deepcopy((self.values, self.origins))

        def apply(dest, patch, path):
            for key, value in patch.items():
                here = (*path, key)
                entry = dict(source=layer, file=getattr(self, "file", layer),
                             **(locations or {}).get(here, {}))
                if isinstance(value, dict) and not isinstance(value.get("inherit"), str):
                    if value:
                        apply(dest.setdefault(key, {}), value, here)
                        continue
                    dest.setdefault(key, {})
                    if not dest[key] or here == ("lint",):
                        self.origins[here] = entry
                    self.history.append(dict(path=list(here), **entry, value={}))
                    continue
                if isinstance(value, dict):
                    for old in list(self.origins):
                        if old[:len(here)] == here:
                            del self.origins[old]
                    target = value["inherit"]
                    tree, sources = self.snapshots[target]
                    for part in here:
                        tree = tree.get(part) if isinstance(tree, dict) else None
                    entry.update(inherit=target, withdrawn=tree is None)
                    if tree is None:
                        dest.pop(key, None)
                    else:
                        dest[key] = copy.deepcopy(tree)
                    for old, winner in sources.items():
                        if old[:len(here)] == here:
                            self.origins[old] = winner
                    entry["selected"] = sources.get(here, {"source": "builtin", "file": "builtin"})
                else:
                    dest[key] = value
                self.origins[here] = entry
                self.history.append(dict(path=list(here), **entry, value=copy.deepcopy(dest.get(key))))
        apply(self.values, mapping, ())

    def decode(self, node, path=()):
        """Use authored YAML events. Only true and false spell booleans."""
        if node.opaque or node.event.anchor:
            self.problem("Use explicit configuration without tags, aliases or anchors.", node)
            return
        if node.mapping:
            if "inherit" in node.fields() and not node.fields()["inherit"].mapping:
                target = node.fields()["inherit"]
                if (not path or len(node.children) != 2 or target.opaque or target.event.anchor or
                        target.value not in LAYERS[:LAYERS.index(self.layer)] or
                        any(k.opaque or k.event.anchor for k, _ in node.pairs())):
                    self.problem("Use inherit alone with a lower layer (builtin, host or recipe).", node)
                    return
                return {"inherit": target.value}
            choices = fields(path)
            if choices is None:
                self.problem("Expected a scalar or a single inheritance directive.", node)
                return
            result = {}
            seen = set()
            for k, v in node.pairs():
                self.entries += 1
                if self.entries > 1024:
                    raise lint.Limit
                key = k.value
                if not key or k.opaque or k.event.anchor or key in seen:
                    self.problem("Duplicate or unsupported configuration key.", k)
                    continue
                seen.add(key)
                if choices:
                    if key not in choices:
                        hint = difflib.get_close_matches(key, choices, n=1)
                        self.problem("Unknown setting. " + ("Did you mean " + hint[0] + "?" if hint
                                     else "Use " + " or ".join(choices) + "."), k)
                        continue
                elif path == ("lint", "waivers"):
                    if error := selector_error(key):
                        self.problem(error, k, "deviation")
                        continue
                elif path == ("environment",):
                    if not VARIABLE.fullmatch(key) or key in native.CONTROLS | {"PWD", "LC_ALL"}:
                        self.problem("Use an application variable name without process controls.", k)
                        continue
                elif path == policy.DEST:
                    if len(key) > 128 or not policy.NAME.fullmatch(key) or key in ("default", "all"):
                        self.problem("Use a lowercase kebab-case destination name other than default or all.", k)
                        continue
                elif path == ("accounts",):
                    if not ACCOUNT.fullmatch(key) or key in ("root", "nobody"):
                        self.problem("Use a nonprivileged system account name.", k)
                        continue
                elif not resource_key(key):
                    self.problem("Use ./path, an absolute host path or service:/target without traversal.", k)
                    continue
                here = (*path, key)
                mark = k.event.start_mark
                self.locations[here] = dict(line=mark.line+1, column=mark.column+1)
                child = self.decode(v, here)
                if child is not None:
                    result[key] = child
            return result
        value = node.value
        plain = not getattr(node.event, "style", None)
        if path and path[0] in policy.DEFAULTS and fields(path) is None:
            try:
                return policy.decode(node, path)
            except ValueError as error:
                self.problem(str(error), node)
                return
        if value is None or plain and value.lower() in ("null", "", "~"):
            self.problem("Supply a value. Lists and null cannot reset settings.", node)
        elif fields(path) is not None:
            self.problem("Expected a settings mapping. Use {} for an empty declaration.", node)
        else:
            prop = path[-1]
            waiver = path[:2] == ("lint", "waivers")
            boolean = plain and value in ("true", "false", "True", "False", "TRUE", "FALSE")
            number = plain and re.fullmatch(r"[-+]?(?:[0-9_.]+(?:[eE][-+]?\d+)?|0[xob][\da-fA-F_]+|\.(?:inf|nan))", value, re.I)
            if boolean and (waiver or prop in ("ignore", "required", "secret", "recursive_owner")
                            or prop == "require_mount" and value.lower() == "true"):
                return value.lower() == "true"
            if prop in ("uid", "gid"):
                if plain and re.fullmatch(r"[1-9][0-9]{0,9}", value) and int(value) < 4294967295:
                    return int(value)
                self.problem("Use a positive decimal account ID.", node)
            elif prop in ("ignore", "required", "secret", "recursive_owner"):
                self.problem("Use a literal boolean true or false.", node)
            elif boolean or number or len(value) > 2048 or (prop != "default" and not value.strip()):
                self.problem("Use a quoted string of up to 2048 characters.", node)
            elif waiver:
                if "$" in value and self.layer != "host":
                    value = self.interpolate(node, path)
                    if value is None:
                        return
                if not value.strip() or len(value) > 2048:
                    self.problem("Use true, false or a nonempty explanation up to 2048 characters.", node)
                else:
                    return value
            elif prop == "generate" and value != "uuid" and not (
                    (match := GENERATOR.fullmatch(value)) and int(match[2]) <= 256):
                self.problem("Use uuid or hex, base64 or base64url with 1–256 source bytes.", node)
            elif prop in ("mode", "file_mode", "directory_mode") and (
                    node.event.style not in ("'", '"') or not re.fullmatch(r"0[0-7]{3}", value)):
                self.problem("Use a quoted four-digit octal mode such as 0755.", node)
            elif prop in ("canary", "symlink", "require_mount") and (
                    not value.isprintable() or "$" not in value and prop != "symlink"
                    and not valid_path(value, relative=prop == "canary")):
                self.problem("Use a valid storage path. Canaries must stay inside the directory.", node)
            elif prop == "backup" and path[0] in policy.SCOPE and value not in policy.TYPES:
                self.problem("Choose contents, symlink or mountpoint.", node)
            elif prop == "owner" and "$" not in value and not owner_syntax(value):
                self.problem("Use a quoted UID, UID:GID, user or user:group.", node)
            else:
                return value

    def validate(self):
        for name, spec in self.values.get("environment", {}).items():
            if "generate" in spec and "default" in spec:
                self.file = self.winner(("environment", name, "generate"))["file"]
                self.problem(f"{name} cannot have both generate and default.")
        backup = self.values.get("backup")
        if backup:
            for name, place in [("staging", backup["staging"]), *backup["destinations"].items()]:
                path = ("backup", "staging") if place is backup["staging"] else (*policy.DEST, name)
                self.file = self.winner(path)["file"]
                if "path" not in place:
                    self.problem(f"Specify a path for {name}.")
                elif isinstance(mount := place.get("require_mount"), str) and not Path(place["path"]).is_relative_to(mount):
                    self.problem(f"Place {name} on its required mount.")
        for group in policy.SCOPE:
            for key, spec in self.values.get(group, {}).items():
                if spec.get("backup") == "mountpoint" and spec.get("symlink"):
                    self.file = self.winner((group, key, "backup"))["file"]
                    self.problem("A symlink cannot be archived as a mountpoint.")
        for account, spec in self.values.get("accounts", {}).items():
            if "uid" not in spec:
                self.file = self.winner(("accounts", account))["file"]
                self.problem(f"Specify a uid for {account}.")
        for key, spec in self.values.get("directories", {}).items():
            if spec.get("recursive_owner") and "owner" not in spec:
                self.file = self.winner(("directories", key, "recursive_owner"))["file"]
                self.problem(f"Specify owner before recursive_owner for {key}.")

    def interpolate(self, node, path):
        if len(node.value) > 4096 or node.value.count("$") > 64:
            raise lint.Limit
        names = disclosure.references(node.value)
        if names and self.env is None:
            self.problem("Deployment inputs unavailable. Inspect trusted settings with Compose.", node, "unknown")
            return
        missing = []
        def observe(key, kind):
            if kind == show.MISSING:
                missing.append(key)
            self.locations[path].setdefault("variables", []).append(dict(
                name=key, source="missing" if kind == show.MISSING else
                "default" if kind == show.DEFAULT else self.env))
        try:
            parts = show.bounded(show.interpolate(node.value, self.variables, observe))
            result = "".join(v for v, _ in parts).replace("$$", "$")
        except (show.Partial, lint.Limit):
            self.problem("Check the interpolation expression.", node)
            return
        if missing:
            self.problem("Missing deployment input: " + ", ".join(sorted(set(missing))), node, "unknown")
            return
        return result

    def apply(self, layer, file, node):
        self.layer, self.file, self.locations = layer, file, {}
        patch = self.decode(node)
        if patch:
            self.merge(layer, patch, self.locations)
            self.historical.update(disclosure.declared(self.values))

    @property
    def valid(self):
        return all(p["result"] in ("info", "deviation") for p in self.problems)

    @property
    def clean(self):
        return all(p["result"] == "info" for p in self.problems)

    @property
    def ignored(self):
        return self.trusted and self.clean and self.values["ignore"]

    @property
    def waivers(self):
        return self.values["lint"]["waivers"]

    def winner(self, path):
        while path:
            if path in self.origins:
                return self.origins[path]
            path = path[:-1]
        return {"source": "builtin", "file": "builtin"}

    def report(self, redact):
        report = copy.deepcopy(dict(effective=self.values, history=self.history, diagnostics=self.problems,
                                    origins=[dict(path=list(k), **v) for k, v in self.origins.items()],
                                    valid=self.valid))
        if redact:
            def mask(value, path, names):
                if isinstance(value, dict):
                    return {k: mask(v, (*path, k), names) for k, v in value.items()}
                if isinstance(value, list):
                    return [mask(item, path, names) for item in value]
                if path[:1] in (("backup",), ("monitor",)) and self.winner(path)["source"] == "builtin":
                    return value
                if isinstance(value, str) and (not self.valid or not self.trusted or path in self.sensitive_paths
                                                or disclosure.sensitive(path, value, names)):
                    return disclosure.MASK
                return value
            report["effective"] = mask(report["effective"], (), self.classified)
            for row in report["history"]:
                row["value"] = mask(row["value"], tuple(row["path"]), self.historical)
        return report


def document(raw, file):
    review = lint.Review(argparse.Namespace(file=file))
    root = review.parse(raw.decode("utf-8-sig"))
    if review.findings:
        raise ValueError
    return root


def declarations(node):
    """Inspect explicit mapping keys, including inline YAML merge operands."""
    if node.mapping:
        for key, value in node.pairs():
            if key.value == "<<":
                yield from declarations(value)
            else:
                yield key.value, value
    elif node.value is None:
        for item in node.children:
            yield from declarations(item)


def resolve(docs, args, *, replacement=None):
    state = Settings()
    base = Path(docs[0].args.file).parent
    local = base/LOCAL
    layers = []
    try:
        state.file = str(config.HOST)
        state.inputs[config.HOST] = None
        if show.present(config.HOST):
            config.read(config.HOST)
            raw = lint.read_source(config.HOST)
            state.inputs[config.HOST] = raw
            host = document(raw, state.file)
            if host and "defaults" in host.fields():
                layers.append(("host", state.file, host.fields()["defaults"]))
        state.trusted = base.resolve() == base and native.trusted(base, directory=True)
        for doc in docs:
            state.file = doc.file
            path = Path(doc.args.file)
            state.inputs[path] = getattr(doc, "raw", None)
            state.trusted &= path.resolve() == path and native.trusted(path)
            if not doc.root or not doc.root.mapping or doc.root.opaque:
                state.trusted = False
                if doc.root and doc.root.opaque:
                    state.ambiguous = True
                    state.problem("Cannot identify the top-level settings mapping.", result="unknown")
                continue
            fields = doc.root.fields()
            if "<<" in fields or any(k.opaque for k, _ in doc.root.pairs()):
                state.ambiguous = True
                state.problem("Cannot establish inherited top-level settings. Declare x-docker-kit explicitly.",
                              doc.root, "unknown")
            if "x-docker-kit" in fields:
                layers.append(("recipe", doc.file, fields["x-docker-kit"]))
            if any(k.value == "x-docker-kit" for name, template in fields.items()
                   if name.startswith("x-") and name != "x-docker-kit"
                   for k, _, key in show.walk(template) if key):
                state.problem("Do not nest x-docker-kit inside extension templates.", doc.root)
            services = fields.get("services")
            if services and services.mapping:
                for _, service in declarations(services):
                    for key, value in declarations(service):
                        if key == "x-docker-kit":
                            state.problem("Move x-docker-kit to the document root.", value)
        state.file = LOCAL
        private_directory(base)
        if replacement is not None or show.present(local):
            if replacement is None and (not native.trusted(local) or local.lstat().st_nlink != 1):
                raise OSError
            raw = replacement if replacement is not None else lint.read_source(local)
            state.inputs[local] = raw
            if replacement is None:
                state.identity = local.lstat()
            state.local = document(raw, LOCAL)
            if state.local:
                layers.append(("local", LOCAL, state.local))
        else:
            state.inputs[local] = None
    except yaml.YAMLError as exc:
        state.problem("Invalid configuration YAML. Check indentation.", result="invalid")
        if mark := getattr(exc, "problem_mark", None):
            state.problems[-1].update(line=mark.line+1, column=mark.column+1)
    except (ValueError, show.Invalid, UnicodeError, RecursionError):
        state.problem("Check configuration syntax and use one plain YAML mapping.")
    except (OSError, lint.Limit):
        state.problem("Cannot safely read settings. Check ownership, permissions and file type.", result="failed")
    names = set()
    for layer, file, root in layers:
        state.file = file
        try:
            for node, path, key in show.walk(root):
                if key or args.stage == "discovery" and path[:1] != ("lint",):
                    continue
                if layer != "host" or path[:1] and path[0] in (*policy.SCOPE, "environment"):
                    names.update(disclosure.references(node.value or ""))
        except show.Invalid:
            state.problem("Use simple configuration keys and valid Unicode strings.", root)
            return state
    if names and state.trusted and args.stage not in ("source", "skipped"):
        try:
            env = native.selected_environment(base, args, state.inputs)
            project = next((d.root.fields()["name"] for d in reversed(docs)
                            if d.root and "name" in d.root.fields()), None)
            name = project.value if project else None
            if name and not re.fullmatch("[a-z0-9][a-z0-9_-]*", name):
                name = None
            raw = state.inputs[env]
            if (names.intersection({"HOME", "DOCKER_CONFIG", "PATH", "LC_ALL"}) or
                    re.search(rb"\$\{?(?:HOME|DOCKER_CONFIG|PATH|LC_ALL)\b", raw or b"") or
                    not name and ("COMPOSE_PROJECT_NAME" in names or b"COMPOSE_PROJECT_NAME" in (raw or b""))):
                raise show.Partial
            if raw or names.intersection({"COMPOSE_PROJECT_NAME", "PWD"}):
                state.variables, _ = native.preview_values(base, name, raw, names, {})
                state.probed = names
            state.env = lint.safe(env.name)
            conflicts = sorted(k for k in names if k in os.environ and
                               os.environ[k].replace("$", "$$") != state.variables.get(k))
            if conflicts:
                state.file = state.env
                state.problem("Different shell inputs ignored: " + ", ".join(conflicts), result="info")
        except (native.Failure, show.Partial, OSError, ValueError, KeyError):
            pass
    for layer, file, root in layers:
        try:
            state.apply(layer, file, root)
        except lint.Limit:
            state.problem("Settings limit reached. Reduce entries or expression size.", root, "failed")
            break
    state.validate()
    environment = state.values.get("environment", {})
    env = Path(args.env_file).absolute() if getattr(args, "env_file", None) else base/".env"
    try:
        if state.historical and env not in state.inputs and state.trusted and args.stage not in ("source", "skipped"):
            native.selected_environment(base, args, state.inputs)
        raw = [state.inputs.get(env)]
        state.classified = disclosure.dependencies(disclosure.declared(state.values), raw, environment)
        state.historical = disclosure.dependencies(state.historical, raw, environment)
        state.classified.update(state.historical - environment.keys())
        state.private_fields = disclosure.properties(docs, state.classified)
    except (ValueError, OSError, native.Failure, show.Invalid):
        state.ambiguous = True
        state.problem("Cannot establish classified references. Review local input syntax.", result="unknown")
    for entry in state.history:
        if any(v["name"] in state.historical for v in entry.get("variables", [])):
            state.sensitive_paths.add(tuple(entry["path"]))
    return state


def history(state, redact):
    lines = []
    for item in state.report(redact)["history"]:
        value = describe(item["value"])
        if "inherit" in item:
            value = "inherit " + item["inherit"] + " → " + ("absent" if item["withdrawn"] else value)
        var = ", ".join(v["name"] + " from " + v["source"] for v in item.get("variables", ()))
        lines.append(f"  {'.'.join(item['path'])} · {origin(item)} · {value}" + (f" ({var})" if var else ""))
    return lines


def display(docs, args):
    args.stage = "settings"
    state = resolve(docs, args)
    print(disclosure.NOTICE if args.redact else disclosure.REVEAL, file=sys.stderr)
    if args.verbose:
        print("Docker Kit · Configuration History", *history(state, args.redact), sep="\n", file=sys.stderr)
    results = set()
    for issue in state.problems:
        print(origin(issue), issue["message"], file=sys.stderr)
        results.add(issue["result"])
    if not state.valid:
        print("Cannot establish effective settings. Correct the declarations first.", file=sys.stderr)
        return 2 if "failed" in results else 1 if "invalid" in results else 3
    if not state.history and state.clean:
        print("No authored stack settings. Built-in defaults apply.", file=sys.stderr)
    lines = []
    def paint(text, code):
        return show.colorize(text, code, args.color)

    authored = {tuple(h["path"][:i]) for h in state.history for i in range(1, len(h["path"])+1)}

    def emit(mapping, path=()):
        for key, value in mapping.items():
            here = (*path, key)
            if not args.verbose and here not in authored:
                continue
            entry = state.winner(here)
            label = origin(entry)
            if "inherit" in entry:
                label += " → " + entry["inherit"]
                if not isinstance(value, dict):
                    label += " (" + origin(entry["selected"]) + ")"
            label_key = key if re.fullmatch(r"[a-zA-Z_][\w.@/:-]*", key) and key.lower() not in (
                "null", "true", "false", "yes", "no", "on", "off") else describe(key)
            prefix = "  "*len(path) + paint(label_key, "36") + ":"
            if isinstance(value, dict) and value and (args.verbose or any(
                    tuple(h["path"][:len(here)]) == here and len(h["path"]) > len(here)
                    for h in state.history)):
                lines.append(prefix + (paint("  # " + label, "2") if here in state.origins else ""))
                emit(value, here)
            else:
                lines.append(prefix + " " + describe({} if isinstance(value, dict) else value) + paint("  # " + label, "2"))
    emit(state.report(args.redact)["effective"])
    for path, entry in state.origins.items():
        if entry.get("withdrawn"):
            lines.append(paint("# " + ".".join(path) + " withdrawn at " + origin(entry) +
                               " → " + entry["inherit"], "2"))
    print("\n".join(lines) or "{}")
    return 0 if state.clean else 3


def discovery(path, source=False):
    """Only a complete, trusted preference can exclude an automatic target."""
    try:
        base = path.parent
        extra = native.conventional(base, native.OVERRIDES)
        if len(extra) > 1 or native.conventional(base, native.BASES) != [path]:
            return
        docs = [show.read_document(p) for p in [path, *extra]]
        state = resolve(docs, argparse.Namespace(stage="source" if source else "discovery", env_file=None))
        if state.ignored:
            return state.winner(("ignore",))
    except (OSError, ValueError, lint.Limit, show.Invalid, RecursionError):
        return


if __name__ == "__main__":
    # docker-monitor consumes local, verified directory names only.
    root = Path(sys.argv[1])
    for path in sorted(root.glob("*/compose.yaml")):
        if re.fullmatch("[a-z0-9][a-z0-9_-]{0,127}", path.parent.name) and discovery(path):
            print(path.parent.name)
