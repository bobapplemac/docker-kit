# File:        lib/disclosure.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Metadata-based masking for authored and resolved values.
# SPDX-License-Identifier: 0BSD
"""Classify names and references, never guess from the spelling or entropy of a value."""
import re

MASK = "<redacted>"
NOTICE = "Only declared secrets are masked. Review before sharing."
REVEAL = "Showing secrets. Keep this output private."
REF = re.compile(r"\$\$|\$\{?([a-zA-Z_]\w*)", re.ASCII)


def references(value):
    return {m[1] for m in REF.finditer(value) if m[1]}


def declared(values):
    return {k for k, v in values.get("environment", {}).items() if v.get("secret", "generate" in v)}


ASSIGNMENT = re.compile(r"""[ \t]*(?:export[ \t]+)?["']?([\w.-]+)["']?[ \t]*(?:[=:][ \t]*(.*)|$)""", re.ASCII)


def assignments(raw):
    """Identify keys and raw logical values, never parse a quoted continuation as a name.

    Compose remains responsible for interpreting values. This scan is for
    questions and disclosure only. Reject uncertain boundaries.
    """
    lines = iter((raw or b"").decode("utf-8-sig").split("\n"))
    for line in lines:
        line = line.rstrip("\r")
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = ASSIGNMENT.fullmatch(line)
        if not match:
            raise ValueError("Review unsupported environment file syntax.")
        value = match[2] or ""
        if value.startswith(("'", '"')):
            quote = value[0]
            parts = []
            part = value[1:]
            while True:
                parts.append(part)
                escaped = False
                for index, char in enumerate(part):
                    if char == quote and not escaped:
                        tail = part[index+1:].lstrip()
                        if tail and not tail.startswith("#"):
                            raise ValueError("Review trailing input after a quoted deployment value.")
                        break
                    escaped = char == "\\" and not escaped
                else:
                    part = next(lines, None)
                    if part is None:
                        raise ValueError("Review unterminated environment file quotes.")
                    continue
                break
            value = quote + "\n".join(parts)
        yield match[1], value


def dependencies(names, files, metadata=None):
    """Compute transitive references before resolved literals lose their origin."""
    if not names:
        return set()
    dependencies = {}
    for key, spec in (metadata or {}).items():
        for ref in references(spec.get("default", "")):
            dependencies.setdefault(ref, set()).add(key)
    for raw in files:
        for key, value in assignments(raw):
            for ref in references(value):
                dependencies.setdefault(ref, set()).add(key)
    result = set(names)
    pending = list(result)
    while pending:
        for key in dependencies.get(pending.pop(), ()):
            if key not in result:
                result.add(key)
                pending.append(key)
    return result


def properties(docs, names):
    """Track which model fields can contain a classified substitution."""
    import show
    fields = set()
    if names:
        for doc in docs:
            for node, path, key in show.walk(doc.root, masking=True):
                if key or not path or path[0] == "x-docker-kit" or not references(node.value) & names:
                    continue
                if path[0] == "services" and len(path) > 2:
                    fields.add(path[2])
                    if path[2:] == ("environment",) and references(node.value.partition("=")[0]) & names:
                        fields.add("variable-name")
                elif path[0] == "content" or path[0].startswith("x-"):
                    fields.add("*")  # A YAML alias can reuse this outside the extension.
                else:
                    fields.add(path[0])
    if "COMPOSE_PROJECT_NAME" in names:
        fields.add("name")
    return fields


def sensitive(path, value, names):
    if not names or not isinstance(value, str):
        return False
    if names.intersection(references(value)):
        return True
    if path[:1] == ("x-docker-kit",):
        path = path[1:]
    if path[:1] == ("environment",) and len(path) >= 3:
        return path[1] in names and path[2] == "default"
    return bool(path and path[-1] in names and path[:-1] != ("services",))


def replacement(path, original, names):
    if original is None or not names:
        return None
    if path and path[-1] in ("environment", "labels"):
        key, eq, value = original.partition("=")
        if eq and (key in names or "$" in key or references(value) & names):
            return key + "=" + MASK if re.fullmatch(r"[\w.-]+", key) else MASK
    if not original:
        return None  # Empty and pass-through values contain no secret.
    if (sensitive(path, original, names) or path[:1] == ("content",)
            or path[:1] == ("services",) and len(path) > 4 and path[2] == "environment" and path[3] in names):
        return MASK


def source_lines(review, names, historical=()):
    """Keep the authored layout and suppress ambiguous context on parse failures."""
    import show
    if review.root is None or names is None:
        return ["<source withheld>"] * len(review.lines)
    masks = {}
    ends = {}
    try:
        for node, path, key in show.walk(review.root, masking=bool(names)):
            start, end = node.event.start_mark, node.end
            ends[end.line] = max(ends.get(end.line, 0), end.column)
            classified = historical if historical and path[:1] == ("x-docker-kit",) else names
            hidden = None if key else replacement(path, node.value, classified)
            if hidden:
                for i in range(start.line, min(len(review.lines), end.line + bool(end.column))):
                    left = start.column if i == start.line else 0
                    right = end.column if i == end.line else len(review.lines[i])
                    masks.setdefault(i, []).append((left, right, hidden))
    except show.Invalid:
        return ["<source withheld>"] * len(review.lines)
    lines = review.lines.copy()
    for i, raw in enumerate(lines):
        # Comments are not part of diagnostic evidence.
        comment = raw.find("#", ends.get(i, 0))
        if comment >= 0:
            raw = raw[:comment] + "# …"
        for left, right, hidden in reversed(masks.get(i, ())):
            raw = raw[:left] + hidden + raw[right:]
        lines[i] = raw
    return lines

def protect_runtime(result, fields):
    """Mask values only after comparison. The underlying predicates and counts stand."""
    if not fields:
        return
    names = bool({"*", "container_name", "name"} & fields)
    if {"*", "name", "networks", "network_mode", "container_name"} & fields:
        fields = fields | {"network"}
    if fields & {"*", "scale", "deploy"}:
        for item in result.get("considerations", ()):
            if item["check"] == "reduction":
                item["message"] = "Compose may remove extra replicas. Check the saved scale."
        for service in result["services"]:
            service["expected"] = service["missing"] = None
    if names:
        for container in result["inventory"]:
            container["name"] = MASK
    for row in result["differences"]:
        if names and row["container"]:
            row["container"] = MASK
        check = row["check"]
        if fields & {"*", "image", "name", "build"}:
            for key in ("imageReference", "localId", "deployedId"):
                if row.get(key):
                    row[key] = MASK
        if check == "network" and "network" in fields:
            row["message"] = "Network configuration differs."
        if check == "environment" and ({"*", "variable-name"} & fields):
            row["message"] = "Environment variable differs."
        if ("*" in fields or check in fields or check == "container_name" and names
                or check == "image" and fields & {"name", "build"}
                or row.get("comparison") == "replicas" and fields & {"scale", "deploy"}
                or check in ("limits", "replicas", "restart") and
                fields.intersection({"deploy", "scale", "cpus", "mem_limit", "pids_limit"})):
            for key in ("expected", "observed"):
                if row[key] is not None:
                    row[key] = MASK
