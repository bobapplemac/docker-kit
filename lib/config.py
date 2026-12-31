# File:        lib/config.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Host configuration.
# SPDX-License-Identifier: 0BSD
"""Host configuration. Never read an application file as toolkit configuration."""
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

import yaml

HOST = Path("/etc/docker-kit.yaml")
LEGACY = Path("/etc/docker-kit/monitor.json")
DEFAULT_ROOT = "/opt"
REFERENCE = """# Docker Kit host settings. Missing or commented settings use built-in defaults.
# Use an existing absolute directory owned by root. Changing it moves no data.
# stack_root: /opt
# engine:
#   logging:
#     max_size: 20m
#     max_file: 5
# The shared bridge manager records the selected network.subnet below.
# defaults:
#   ignore: false
#   monitor:
#     backup:
#       grace_period: 5m     # allow scheduled backup and maintenance jobs to start
#
# Keep credentials private. Before enabling monitor settings, chmod 600 this file.
# monitor:
#   health:
#     startup_grace_seconds: 120
#     expected_stacks: []
#     jobs: []                # one-shot stack/service names
#     exclude: {}             # stacks, services or containers
#     pushers: []             # Kuma destinations (see docs/monitor.md)
#   updates:
#     include_stopped: false
#     max_age_seconds: 43200  # cache freshness, seconds
#     email:
#       enabled: false
#       mode: on-change
#       port: 587
#       tls: starttls
#     # versions: {policy: same-minor}  # optional version discovery
"""


class Strict(yaml.SafeLoader):
    def construct_document(self, node):
        # Settings consumes original events. Do not run PyYAML's implicit
        # date and boolean conversions on the stack defaults subtree.
        if isinstance(node, yaml.MappingNode):
            for key, value in node.value:
                if key.value == "defaults":
                    for scalar in self.scalars(value):
                        scalar.tag = "tag:yaml.org,2002:str"
        return super().construct_document(node)

    def scalars(self, node):
        if isinstance(node, yaml.ScalarNode):
            yield node
        elif isinstance(node, yaml.MappingNode):
            for _, child in node.value:
                yield from self.scalars(child)
        else:
            for child in node.value:
                yield from self.scalars(child)

    def construct_mapping(self, node, deep=False):
        names = [key.value for key, _ in node.value]
        if any(not isinstance(k, str) for k in names) or len(set(names)) != len(names):
            raise ValueError("Duplicate or unsupported YAML key.")
        return super().construct_mapping(node, deep)


MAX_BYTES = 256 * 1024


def read(path):
    try:
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) not in (0o400, 0o600, 0o644)):
            raise ValueError("Use a regular root-owned configuration with mode 0600 or 0644.")
        with path.open('rb') as src:
            raw = src.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("Configuration exceeds 256 KiB.")
        for event in yaml.parse(raw, Loader=Strict):
            if getattr(event, "anchor", None) or getattr(event, "tag", None):
                raise ValueError("Use plain configuration without YAML tags or anchors.")
        docs = list(yaml.load_all(raw, Loader=Strict))
        data = docs[0] if docs else {}
        if len(docs) > 1 or type(data) is not dict:
            raise ValueError("Expected one settings mapping.")
        json.dumps(data, allow_nan=False)
        return data, bool(info.st_mode & 0o077)
    except (yaml.YAMLError, UnicodeError, RecursionError, TypeError):
        raise ValueError("Invalid configuration YAML. Check types and indentation.") from None


# Reuse the monitor's field-level predicates for doctor, migration and delivery.
MONITOR_SCHEMA = {
    "updates": r"""def optional($key; $default): if has($key) then .[$key] else $default end;
        def keys_only($keys): type == "object" and ((keys - $keys) == []);
        def token($pattern): type == "string" and test("\\A(" + $pattern + ")\\z");
        def tokens($pattern): type == "array" and all(.[]; token($pattern));
        def address: token("[A-Za-z0-9][A-Za-z0-9._+%-]*@[A-Za-z0-9][A-Za-z0-9.-]*");
        def path: token("/[A-Za-z0-9_/.-]+");
        def versions:
            keys_only(["policy","variants","repositories"]) and
            (.policy == "same-minor" or .policy == "same-major" or .policy == "latest-stable") and
            (optional("variants"; []) | tokens("[A-Za-z0-9][A-Za-z0-9._-]*")) and
            (optional("repositories"; []) | tokens("[A-Za-z0-9][A-Za-z0-9._:/-]*/[A-Za-z0-9._-]+"));
        def email:
            keys_only(["enabled","mode","host","port","tls","ca_file","from","recipients","username","password","password_file","exclude"]) and
            (optional("enabled"; false) | type == "boolean") and
            (optional("mode"; "on-change") | . == "on-change" or . == "daily" or . == "weekly" or . == "always") and
            (optional("tls"; "starttls") | . == "starttls" or . == "implicit") and
            (optional("port"; 587) | type == "number" and floor == . and . > 0 and . <= 65535) and
            (optional("exclude"; {}) | keys_only(["images","stacks","services"]) and
                (optional("images"; []) | tokens("[A-Za-z0-9][A-Za-z0-9._:/-]*")) and
                (optional("stacks"; []) | tokens("[a-z0-9][a-z0-9_-]*")) and
                (optional("services"; []) | tokens("[a-z0-9][a-z0-9_-]*/[A-Za-z0-9_.-]+"))) and
            (if .enabled == true then
                (.host | token("[A-Za-z0-9][A-Za-z0-9.-]*")) and (.from | address) and
                (.recipients | type == "array" and length > 0 and length == (unique|length) and all(.[]; address)) and
                (if has("ca_file") then .ca_file | path else true end) and
                (if has("username") then
                    (.username | token("[A-Za-z0-9][A-Za-z0-9._+@%-]*")) and
                    ((has("password") and (.password | type == "string" and length > 0 and
                        (test("[[:cntrl:]]") | not)) and (has("password_file") | not)) or
                     (has("password_file") and (.password_file | path) and (has("password") | not)))
                 else (has("password") or has("password_file")) | not end)
            else true end);
        select(length == 1) | .[0] | select(type == "object" and ((keys - ["health","updates"]) == [])) |
        optional("updates"; {}) | select(keys_only(["include_stopped","max_age_seconds","versions","email"]) and
            (optional("include_stopped"; false) | type == "boolean") and
            (optional("max_age_seconds"; 43200) | type == "number" and floor == . and . >= 60 and . <= 604800) and
            (if has("versions") then .versions | versions else true end) and
            (optional("email"; {}) | email))""",
    "health": r"""def keys_only($allowed): type == "object" and ((keys_unsorted - $allowed) | length == 0);
    def token($pattern): type == "string" and test("\\A(" + $pattern + ")\\z");
    def names($pattern): type == "array" and all(.[]; token($pattern));
    def optional($key; $default): if has($key) then .[$key] else $default end;
    def selectors:
        keys_only(["stacks","services","containers"]) and
        (optional("stacks"; []) | names("[a-z0-9][a-z0-9_-]*")) and
        (optional("services"; []) | names("[a-z0-9][a-z0-9_-]*/[A-Za-z0-9_.-]+")) and
        (optional("containers"; []) | names("[A-Za-z0-9][A-Za-z0-9_.-]*"));
    def endpoint:
        token("(https://[A-Za-z0-9.\\[\\]:-]+|http://127\\.0\\.0\\.1(:[0-9]+)?)(/[A-Za-z0-9_.~-]+)*/api/push/[A-Za-z0-9_-]+");
    if length == 1 and (.[0] | keys_only(["health","updates"]) and (optional("health"; {}) |
        keys_only(["startup_grace_seconds","expected_stacks","jobs","exclude","pushers"]) and
        (optional("startup_grace_seconds"; 120) | type == "number" and floor == . and . >= 0 and . <= 900) and
        (optional("expected_stacks"; []) | names("[a-z0-9][a-z0-9_-]*")) and
        (optional("jobs"; []) | names("[a-z0-9][a-z0-9_-]*/[A-Za-z0-9_.-]+")) and
        (optional("exclude"; {}) | selectors) and
        (optional("pushers"; []) | type == "array" and
            all(.[]; keys_only(["name","url","include","exclude","include_updates"]) and
                (.name | token("[A-Za-z0-9][A-Za-z0-9_.-]*")) and
                (optional("include_updates"; false) | type == "boolean") and
                (.url | endpoint) and (optional("include"; {}) | selectors) and (optional("exclude"; {}) | selectors)) and
            ([.[].name] | length == (unique | length)))))
    then .[0] | optional("health"; {}) else error("invalid config") end"""
}


def validate_monitor(data):
    for key in data:
        if key not in MONITOR_SCHEMA:
            raise ValueError("Invalid monitor config. Expected health and updates.")
        try:
            subprocess.run(["/usr/bin/jq", "-se", MONITOR_SCHEMA[key]],
                           input=json.dumps(data).encode(), check=True, timeout=5,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except subprocess.SubprocessError:
            raise ValueError(f"Invalid monitor config in {key}. See the monitor guide.") from None
    return data


def monitor_file(path):
    data, public = read(path)
    if public or set(data) - {"health", "updates"}:
        raise ValueError("Use a private monitor configuration with health or updates sections.")
    return validate_monitor(data)


def validate_root(value):
    if (not isinstance(value, str) or not re.fullmatch(r"(/[A-Za-z0-9_][A-Za-z0-9_.-]*)+", value)
            or value.split('/')[1] in {"etc","dev","proc","sys","run","tmp","usr","boot","root","bin","sbin"}
            or value in ("/var", "/home", "/var/lib", "/var/tmp")
            or re.match(r"/var/lib/(docker|containerd|docker-kit)(/|$)", value)):
        raise ValueError("Expected a dedicated absolute stack_root such as /opt or /srv/docker.")
    root = Path(value)
    for part in [*reversed(root.parents), root]:
        try:
            info = part.lstat()
        except FileNotFoundError:
            if value == DEFAULT_ROOT:
                continue
            raise ValueError("Create the configured stack_root before using it.") from None
        if not stat.S_ISDIR(info.st_mode) or info.st_uid or info.st_mode & 0o022:
            raise ValueError("Stack root and parents must be real root-owned directories without group or other writes.")
    return value


def host_data():
    try:
        HOST.lstat()
    except FileNotFoundError:
        if os.path.lexists(LEGACY):
            raise ValueError("Migrate the legacy monitor configuration with the toolkit installer.")
        data, public = {}, False
    else:
        data, public = read(HOST)
    if set(data) - {"stack_root", "monitor", "defaults", "engine", "network"}:
        raise ValueError("Expected stack_root, defaults, engine, network or monitor in the host configuration.")
    return data, public


def load():
    data, public = host_data()
    monitor = data.get("monitor", {})
    if not isinstance(monitor, dict) or set(monitor) - {"health", "updates"}:
        raise ValueError("Invalid monitor section in /etc/docker-kit.yaml.")
    if monitor and public:
        raise ValueError("Protect monitor settings with chmod 600 /etc/docker-kit.yaml.")
    root = data.get("stack_root", DEFAULT_ROOT)
    if "stack_root" in data or os.geteuid() == 0:
        validate_root(root)
    return dict(stack_root=root, monitor=validate_monitor(monitor))


def initialize():
    if not os.path.lexists(HOST):
        legacy = os.path.lexists(LEGACY)
        text = REFERENCE
        if legacy:
            parent = LEGACY.parent.lstat()
            if not stat.S_ISDIR(parent.st_mode) or parent.st_uid or parent.st_mode & 0o022:
                raise ValueError("Review the legacy monitor directory before migration.")
            text += yaml.safe_dump({"monitor": monitor_file(LEGACY)}, sort_keys=False)
        with tempfile.NamedTemporaryFile(dir=HOST.parent) as f:
            f.write(text.encode())
            f.flush()
            if not legacy:
                os.fchmod(f.fileno(), 0o644)
            os.link(f.name, HOST)
    return load()


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["root"]:
            print(load()["stack_root"])
        elif len(sys.argv) in (2, 3) and sys.argv[1] in ("updates", "health", "status"):
            settings = load()["monitor"] if len(sys.argv) == 2 else monitor_file(Path(sys.argv[2]))
            print(json.dumps(settings.get("updates" if sys.argv[1] == "updates" else "health", {})))
        else:
            sys.exit("Expected root or a monitor action [FILE].")
    except (ValueError, OSError) as error:
        sys.exit(f"docker-kit: Check /etc/docker-kit.yaml or explicit settings. {error}")
