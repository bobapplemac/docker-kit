# File:        lib/backup_policy.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Typed backup preferences shared by inspection, setup and operations.
# SPDX-License-Identifier: 0BSD
"""Only settings belong here. Reading them never authorizes a write."""
from pathlib import Path
import re

import yaml

NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
SSH = re.compile(r"(?:[a-zA-Z0-9_][\w.-]*@)?[a-zA-Z0-9][a-zA-Z0-9_.-]*", re.ASCII)
RETENTION = dict(keep_last=3, keep_hourly=0, keep_daily=7, keep_weekly=4, keep_monthly=3, keep_yearly=0)
RESERVE = "2G"
DEFAULTS = {
    "backup": dict(enabled=False, mode="cold", targets=["default"], tags=[], max_size="5G",
                   staging=dict(path="/var/tmp/docker-backup", min_free_space=RESERVE),
                   compression=dict(level=3, threads="auto", nice=10),
                   destinations={}, retention=RETENTION),
    "monitor": {"backup": dict(max_age="48h", max_verification_age="45d",
                               max_prune_age="7d", max_gc_age="7d")},
}
DEST = ("backup", "destinations")
SCOPE = ("directories", "files")
TYPES = ("symlink", "mountpoint", "contents")


def fields(path):
    if path[:2] == DEST and len(path) > 3:
        return None
    if path[:2] == DEST and len(path) == 3:
        return ("path", "require_mount", "min_free_space", "ssh", "default")
    value = DEFAULTS
    for part in path:
        value = value.get(part)
    if isinstance(value, dict):
        return (*value, "require_mount") if path == ("backup", "staging") else tuple(value)


def literal(value):
    return (isinstance(value, str) and value.startswith("/") and not value.startswith("//")
            and value != "/" and "$" not in value and len(value) <= 4096 and value.isprintable()
            and str(Path(value)) == value and ".." not in Path(value).parts)


def size(text):
    match = re.fullmatch(r"([1-9][0-9]{0,18})([KMGTPE](?:i?B)?|B?)", text, re.I)
    if match:
        unit = match[2][:1].upper() or "B"
        value = int(match[1]) << (10 * "BKMGTPE".index(unit))
        if value < 2**63:
            return value
    raise ValueError("Specify a positive size such as 5G, 512MiB or an exact byte count.")


def reserve(value, total):
    if value in ("0", 0):
        return 0
    if re.fullmatch(r"(?:100|[1-9]?[0-9])%", value):
        return (total * int(value[:-1]) + 99) // 100
    return size(value)


def seconds(value):
    if value in ("0", 0):
        return 0
    if match := re.fullmatch(r"([1-9][0-9]{0,5})([smhdw])", value):
        return int(match[1]) * dict(s=1, m=60, h=3600, d=86400, w=604800)[match[2]]
    raise ValueError("Use a duration such as 48h, 7d or 0 to disable.")


def names(node, key):
    if not isinstance(node.event, yaml.events.SequenceStartEvent) or len(node.children) > 256:
        raise ValueError("Use a list of up to 256 names.")
    result = []
    for item in node.children:
        value = item.value
        if (item.opaque or item.event.anchor or not value or len(value) > 128
                or not NAME.fullmatch(value) or value in result or
                not item.event.style and (value.isdigit() or value in ("true", "false", "null"))):
            raise ValueError("Use unique lowercase kebab-case strings. Quote numbers and booleans.")
        result.append(value)
    if key == "targets" and (not result or "all" in result and len(result) > 1):
        raise ValueError("Use [all], [default] or a nonempty selection of destinations.")
    return result


def decode(node, path):
    """Decode one leaf from original events, without implicit YAML coercion."""
    key = path[-1]
    if key in ("tags", "targets"):
        return names(node, key)
    text = node.value
    if not text or len(text) > 4096:
        raise ValueError("Expected a nonempty backup setting.")
    plain = not node.event.style
    if plain and text.lower() in ("true", "false"):
        if key in ("default", "enabled") or key == "require_mount" and text.lower() == "true":
            return text.lower() == "true"
        raise ValueError("Unexpected boolean in backup settings.")
    if plain and text.lower() in ("null", "~"):
        raise ValueError("Use an explicit value or inherit from a lower layer.")
    if key in ("enabled", "default"):
        raise ValueError("Use a literal boolean true or false.")
    if key == "threads" and text == "auto":
        return text
    if key in ("level", "nice", "threads") or key in RETENTION:
        low, high = {"level": (1, 9), "nice": (0, 19), "threads": (1, 65535)}.get(key, (0, 2147483647))
        if plain and re.fullmatch(r"(?:0|[1-9][0-9]{0,9})", text) and low <= int(text) <= high:
            return int(text)
        raise ValueError(f"Use an integer from {low} to {high} for {key}.")
    if key == "max_size":
        size(text)
    elif key == "min_free_space":
        reserve(text, 100)
    elif path[0] == "monitor":
        seconds(text)
    elif key in ("path", "require_mount") and not literal(text):
        raise ValueError("Use a literal absolute path without interpolation, traversal or trailing slash.")
    elif key == "ssh" and (len(text) > 255 or not SSH.fullmatch(text)):
        raise ValueError("Use a native SSH alias or [user@]host. Set ports and keys in SSH configuration.")
    elif key == "mode" and text not in ("cold", "hot"):
        raise ValueError("Use cold or hot for backup mode.")
    return text


def targets(policy, requested=None, *, inventory=False):
    """Resolve per stack. Operators may add named extras to the default set."""
    destinations = policy["destinations"]
    selected = requested or (["all"] if inventory else policy["targets"])
    if "all" in selected and set(selected) != {"all"}:
        raise ValueError("Specify all by itself.")
    unknown = set(selected) - {"default", "all"} - destinations.keys()
    if unknown:
        raise ValueError("Unknown destination. Review backup.destinations and --target.")
    result = {key: value for key, value in sorted(destinations.items())
              if "all" in selected or key in selected or "default" in selected and value.get("default")}
    if not result and (requested or not inventory):
        raise ValueError("No backup destination selected. Run docker-backup setup --host or specify --target.")
    return result
