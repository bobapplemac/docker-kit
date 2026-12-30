# File:        lib/show.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Read-only Compose preview.
# SPDX-License-Identifier: 0BSD
"""Read-only Compose preview."""
import argparse
import json
import os
import signal
from pathlib import Path
import re
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import native
import disclosure
from projects import BASES, OVERRIDES, choose, host_root, labels, present, select


class Invalid(Exception):
    pass


class Partial(Exception):
    pass


def read_document(path, text=None):
    import lint
    if text is None:
        try:
            text = lint.read_source(path).decode("utf-8")
        except UnicodeError:
            raise Invalid(f"{lint.identifier(path.name)}: invalid UTF-8.") from None
    doc = lint.Review(argparse.Namespace(file=str(path)))
    doc.raw = text.encode()
    doc.text = text
    doc.lines = text.splitlines(keepends=True)
    try:
        doc.root = doc.parse(text)
        if not doc.root or not doc.root.mapping:
            raise Invalid(f"{doc.file}:1:1: Expected one Compose mapping.")
        doc.check_keys(doc.root)
    except lint.yaml.YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        pos = f":{mark.line+1}:{mark.column+1}" if mark else ""
        raise Invalid(f"{doc.file}{pos}: Invalid YAML.") from None
    for row in doc.findings:
        if row["result"] == "invalid":
            loc = row["location"]
            raise Invalid(f"{doc.file}:{loc['line']}:{loc['column']}: {row['message']}")
    return doc


def walk(node, path=(), masking=False):
    """Yield authored scalars with their enclosing property names. Never follow aliases."""
    if masking and node.event.anchor:
        path = ("content", *path)  # Aliases can place the value in a sensitive field.
    if node.mapping:
        for key, value in node.pairs():
            if key.value is None:
                raise Invalid("Unsupported non-scalar mapping key.")
            yield key, path, True
            yield from walk(value, path + (key.value,), masking)
    elif node.value is not None:
        if re.search(r"[\ud800-\udfff]", node.value):
            mark = node.event.start_mark
            raise Invalid(f"Invalid Unicode scalar at {mark.line+1}:{mark.column+1}.")
        yield node, path, False
    else:
        for child in node.children:
            yield from walk(child, path, masking)


def line_end(node):
    line = node.last_line()
    if line is None:
        raise Partial
    return line + 1


def merge_document(base, layer, winners):
    """Splice unambiguous block properties. Decline merges requiring normalization."""
    import lint
    services = base.root.fields().get("services")
    extra = layer.root.fields()
    if not services or not services.mapping or set(extra) != {"services"} or not extra["services"].mapping:
        raise Partial
    if any(doc.root.opaque or doc.root.event.anchor or "<<" in doc.root.fields() for doc in (base, layer)):
        raise Partial
    if any(symbol in doc.text for doc in (base, layer) for symbol in ("\r", "\t")):
        raise Partial
    if any(line.lstrip().startswith("#") or re.search(r":\s+#", line) for line in layer.lines):
        raise Partial
    lines = base.lines.copy()
    inserts = {}

    def annotate(index, raw):
        indent = " " * (len(raw)-len(raw.lstrip()))
        if "#" in raw:
            inserts.setdefault(index, []).append(f"{indent}# From {layer.file}\n")
            return raw
        return raw.rstrip("\n") + f"  # {layer.file}\n"

    def block(node):
        if node.opaque or not node.mapping or node.event.flow_style or node.event.anchor or "<<" in node.fields():
            raise Partial
        return {k.value: (k, v) for k, v in node.pairs()}

    def combine(current, override, path):
        depth = len(path)
        before = block(current)
        items = block(override).items()
        if depth == 1:
            items = sorted(items, key=lambda pair: lint.RANK.get(pair[0], (99, 0)))
        for name, (key, value) in items:
            if key.opaque or value.opaque or value.event.anchor or name == "<<":
                raise Partial
            start = key.event.start_mark
            raw = layer.lines[start.line]
            if raw[:start.column].strip() or key.end.line != start.line:
                raise Partial
            if depth == 0:
                if name not in before:
                    raise Partial
                combine(before[name][1], value, path + (name,))
                continue
            if depth == 1 and name not in ("image", "hostname", "container_name", "restart", "user",
                                           "working_dir", "pull_policy", "environment", "labels", "ports",
                                           "domainname", "platform", "stop_grace_period", "stop_signal"):
                raise Partial
            # Only the final scalar gets synthetic provenance. Intermediate
            # layers still participate, including their authored comments.
            winner = winners.get(("services", *path, name))
            effective = not winner or winner[0] == layer.file
            if name in before:
                old_key, old = before[name]
                if depth == 1 and name in ("environment", "labels"):
                    combine(old, value, path + (name,))
                elif depth == 1 and name == "ports":
                    # Append only literal, distinct short bindings. Compose can
                    # otherwise replace entries by their normalized identity.
                    ports = set()
                    for seq in (old, value):
                        if (not isinstance(seq.event, lint.ev.SequenceStartEvent) or seq.event.flow_style
                                or seq.opaque or seq.event.anchor):
                            raise Partial
                        for item in seq.children:
                            match = re.fullmatch(r"(\d+):(\d+)(?:/(tcp|udp))?", item.value or "")
                            if not match or item.opaque or item.event.anchor:
                                raise Partial
                            port = int(match[1]), int(match[2]), match[3] or "tcp"
                            if port in ports:
                                raise Partial
                            ports.add(port)
                            if seq is value:
                                index = line_end(old)
                                indent = old.children[0].event.start_mark.column - 2
                                source = layer.lines[item.event.start_mark.line].lstrip()
                                if not source.startswith("- ") or item.end.line != item.event.start_mark.line:
                                    raise Partial
                                added = annotate(index, " "*indent + source)
                                inserts.setdefault(index, []).append(added)
                else:
                    if (old.value is None or value.value is None or old.opaque or old.event.anchor
                            or not old.value and not old.event.style or not value.value and not value.event.style
                            or old.event.start_mark.line != old_key.event.start_mark.line
                            or value.event.start_mark.line != start.line or value.end.line != start.line
                            or old.end.line != old.event.start_mark.line):
                        raise Partial
                    line = old.end.line
                    left = lines[line][:old.event.start_mark.column]
                    right = lines[line][old.end.column:]
                    new = raw[value.event.start_mark.column:value.end.column]
                    comment = raw[value.end.column:].strip()
                    if comment and "#" in right:
                        raise Partial
                    if comment:
                        right = "  " + comment + "\n"
                    updated = left + new + right
                    lines[line] = annotate(line, updated) if effective else updated
            else:
                if value.value is None or value.end.line != start.line or depth == 1 and name in ("ports", "environment", "labels"):
                    raise Partial
                index = line_end(current)
                if depth == 1:
                    for field, (k, _) in before.items():
                        if field in lint.RANK and lint.RANK[field] > lint.RANK[name]:
                            index = k.event.start_mark.line
                            if index and lines[index-1].lstrip().startswith("#"):
                                raise Partial
                            if lint.RANK[field][0] != lint.RANK[name][0]:
                                while index and not lines[index-1].strip():
                                    index -= 1
                            break
                indent = current.event.start_mark.column
                added = " "*indent + raw.lstrip()
                if effective:
                    added = annotate(index, added)
                inserts.setdefault(index, []).append(added)

    combine(services, extra["services"], ())
    for index in sorted(inserts, reverse=True):
        if index and not lines[index-1].endswith("\n"):
            lines[index-1] += "\n"
        lines[index:index] = inserts[index]
    try:
        return read_document(Path(base.args.file), "".join(lines))
    except Invalid:
        raise Partial from None


def env_sources(doc, base):
    """Collect only explicit, local service env_file inputs for --expand."""
    services = doc.root.fields().get("services")
    if not services:
        return
    if services.opaque or not services.mapping or "<<" in services.fields():
        raise Partial
    total = 0
    for service, spec in services.fields().items():
        if spec.opaque or not spec.mapping or "<<" in spec.fields():
            raise Partial
        fields = spec.fields()
        if "env_file" not in fields:
            continue
        env = fields.get("environment")
        if spec.event.flow_style or env and (env.opaque or env.event.anchor or not env.mapping or env.event.flow_style or "<<" in env.fields()):
            raise Partial
        ref = fields["env_file"]
        if ref.opaque or ref.event.anchor:
            raise Partial
        origins, sources = {}, []
        for entry in ([ref] if ref.mapping or ref.value is not None else ref.children):
            item = entry.fields()
            if entry.opaque or entry.event.anchor or any(n.opaque or n.event.anchor for n in entry.children):
                raise Partial
            if entry.mapping and (set(item) - {"path", "required"} or "path" not in item):
                raise Partial
            name = item["path"].value if item else entry.value
            if not name or not re.fullmatch(r"[a-zA-Z0-9_./-]+", name):
                raise Partial
            path = base/name
            if not path.is_relative_to(base) or ".." in path.parts or path.resolve() != path:
                raise Partial
            if any(not native.trusted(base/parent, directory=True) for parent in path.relative_to(base).parents):
                raise Partial
            raw = native.read_local(path, optional=True)
            if raw is None:
                if item.get("required") and item["required"].value == "false":
                    continue
                raise Partial
            total += len(raw)
            if len(sources) >= 32 or total > 2 << 20:
                raise Partial
            sources.append(raw)
            # Only infer attribution for unambiguous single-line assignments.
            for line in raw.decode("utf-8-sig").splitlines():
                if not line.strip() or line.lstrip().startswith("#"):
                    continue
                key = re.match(r"\s*(?:export\s+)?([a-zA-Z_]\w*)\s*=", line)
                if not key or key[1] == "<<":
                    raise Partial
                origins[key[1]] = name
        yield service, sources, origins


def expand_document(doc, values, origins):
    lines = doc.lines.copy()
    changes = []
    services = doc.root.fields()["services"].fields()
    for name, variables in values.items():
        fields = {k.value: (k, v) for k, v in services[name].pairs()}
        key, ref = fields["env_file"]
        indent = " " * key.event.start_mark.column
        if any("#" in line for line in lines[key.event.start_mark.line:line_end(ref)]):
            raise Partial
        env = fields.get("environment")
        inline = env[1].fields() if env else {}
        extra = []
        previous = None
        if variables.keys() != origins[name].keys():
            raise Partial
        for var, origin in origins[name].items():
            if var in inline:
                continue
            if origin != previous:
                extra.append(indent + "  # From " + origin + "\n")
                previous = origin
            if not isinstance(variables[var], str):
                raise Partial
            extra.append(f"{indent}  {var}: {quoted(variables[var])}\n")
        changes.append((key.event.start_mark.line, line_end(ref), []))
        if env and extra:
            start = env[0].event.start_mark.line + 1
            if env[1].event.start_mark.column != len(indent)+2:
                raise Partial
            changes.append((start, start, extra + [f"\n{indent}  # From {doc.file}\n"]))
        elif extra:
            changes[-1] = (*changes[-1][:2], [indent + "environment:\n", *extra])
    for start, end, replacement in sorted(changes, reverse=True):
        lines[start:end] = replacement
    try:
        return read_document(Path(doc.args.file), "".join(lines))
    except Invalid:
        raise Partial from None


VARIABLE = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")
SUPPLIED, DEFAULT, MISSING = "32", "33", "1;31"


def bounded(parts):
    import lint
    size = 0
    for text, style in parts:
        size += len(text)
        if size > 8 << 20:
            raise lint.Limit
        yield text, style


def interpolate(value, values, observe, level=0, *, usage=None):
    """Split substitutions for display. Preserve the literal of each missing expression."""
    if level > 16:
        raise Partial
    cursor = 0
    while (start := value.find("$", cursor)) >= 0:
        if start > cursor:
            yield value[cursor:start], None
        cursor = start + 1
        if value.startswith("$", cursor):
            cursor += 1
            yield "$$", None
            continue
        braced = value.startswith("{", cursor)
        match = VARIABLE.match(value, cursor + int(braced))
        if not match:
            if braced:
                raise Partial
            yield "$$", None
            continue
        key, cursor = match[0], match.end()
        op = body = ""
        if braced:
            depth = 1
            end = cursor
            while end < len(value) and depth:
                depth += (value[end] == "{") - (value[end] == "}")
                end += 1
            if depth:
                raise Partial
            tail = value[cursor:end-1]
            cursor = end
            if tail:
                operator = re.match(r":?[-?+]", tail)
                if not operator:
                    raise Partial
                op, body = operator[0], tail[operator.end():]
        literal = value[start:cursor]
        if usage:
            usage(key, op, body)
        present = values is not None and key in values
        available = present and (values[key] != "" or not op.startswith(":"))
        if values is None or not available and (not op or op.endswith("?")):
            observe(key, MISSING)
            yield literal, MISSING
        elif op.endswith("+") or (not available and op.endswith("-")):
            observe(key, DEFAULT)
            if available or not op.endswith("+"):
                nested = list(bounded(interpolate(body, values, observe, level+1, usage=usage)))
                if any(style == MISSING for _, style in nested):
                    yield literal, MISSING
                else:
                    yield "".join(v for v, _ in nested), DEFAULT
            else:
                yield "", DEFAULT
        else:
            observe(key, SUPPLIED)
            yield values[key], SUPPLIED
    if cursor < len(value):
        yield value[cursor:], None


def colorize(text, style, color):
    return f"\033[{style}m{text}\033[0m" if color and text and style else text


def quoted(text):
    # JSON escapes are valid in double-quoted YAML, except surrogate pairs.
    # Keep non-BMP characters intact even alongside invisible controls.
    encoded = json.dumps(text, ensure_ascii=False)
    return re.sub(r"[\x7f-\x9f\u061c\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]",
                  lambda m: f"\\u{ord(m[0]):04x}", encoded)


def quote_parts(parts, style, color):
    value = "".join(text for text, _ in parts)
    # Keep plain scalars only when both YAML syntax and string type are clear.
    if (not style and re.fullmatch(r"[A-Za-z_./][A-Za-z0-9_:./@+-]*", value)
            and not value.endswith(":") and value.lower() not in
            ("yes", "no", "y", "n", "true", "false", "on", "off", "null", ".nan", ".inf")):
        quote = ""
    else:
        quote = "'" if style == "'" and value.isprintable() else '"'

    def escape(text):
        if quote == "'":
            return text.replace("'", "''")
        if quote:
            return quoted(text)[1:-1]
        return text
    return quote + "".join(colorize(escape(text), tint, color) for text, tint in parts) + quote


def safe_source(text):
    text = re.sub(r"\r(?!\n)", "\n", text)
    return "".join(c if c in "\r\n\t\ufeff" or c.isprintable() or c.isspace() and ord(c) >= 160
                   else ascii(c)[1:-1] for c in text)


def display(doc, values, args, occurrences, issues):
    import lint

    def comment(match):
        text = match[0]
        provenance = text.removeprefix("# ") in args.layers or text.startswith("# From ")
        if args.redact and disclosure.references(text) & args.secrets:
            return colorize("# <redacted>", "35", args.color)
        return colorize(safe_source(text), "35" if provenance else "2;37", args.color)

    def gap(text):
        # Only gaps between parser spans contain YAML comments.
        return re.sub(r"#[^\r\n]*", comment, safe_source(text))

    output = []
    cursor = 0
    size = 0
    for node, path, key in walk(doc.root, masking=bool(args.secrets)):
        event = node.event
        start, end = event.start_mark.index, node.end.index
        output.append(gap(doc.text[cursor:start]))
        raw = doc.text[start:end]
        cursor = end
        value = node.value
        if key:
            output.append(colorize(safe_source(raw), "1;36" if path == ("services",) else "36", args.color))
            continue
        where = (doc.file, event.start_mark.line+1)

        def observe(name, kind):
            if occurrences is not None:
                occurrences.append((name, kind, *where))

        try:
            if event.tag or event.anchor or event.style in ("|", ">"):
                if "$" in value:
                    raise Partial
                parts = [(value, None)]
            else:
                parts = list(bounded(interpolate(value, values, observe)))
        except Partial:
            issues.add("Unsupported interpolation at %s:%d." % where)
            parts = [(value, MISSING)]
        nonempty = [(t, c) for t, c in parts if t]
        if any(style == MISSING and VARIABLE.fullmatch(text[1:]) and
               re.match("[A-Za-z_0-9]", nonempty[i+1][0]) for i, (text, style) in enumerate(nonempty[:-1])):
            parts = [(value, MISSING)]
        rendered = "".join(text for text, _ in parts)
        classified = args.historical if path[:1] == ("x-docker-kit",) else args.secrets
        masked = disclosure.replacement(path, value, classified) if raw else None
        if masked:
            prefix = f"&{event.anchor} " if event.anchor else ""
            result = prefix + quote_parts([(masked, "35")], event.style, args.color)
            if raw.endswith("\n"):
                result += "\n"
        elif not any(t for _, t in parts) or (rendered == value and not args.color):
            result = safe_source(raw)
        elif rendered == value and raw in (value, f"'{value}'", f'"{value}"'):
            result = (event.style or "") + "".join(colorize(safe_source(t), c, args.color)
                                                    for t, c in parts) + (event.style or "")
        elif rendered == value:
            result = safe_source(raw)
        elif event.anchor or event.tag or event.style in ("|", ">"):
            result = colorize(safe_source(raw), MISSING, args.color)
        else:
            result = quote_parts(parts, event.style, args.color)
        size += len(result)
        if size > 8 << 20:
            raise lint.Limit
        output.append(result)
    output.append(gap(doc.text[cursor:]))
    return "".join(output)


def runtime_preview(docs, args):
    """Supplementary evidence only. Bound the whole lookup, including Compose."""
    if args.no_runtime or args.env_file or args.override or not Path("/var/run/docker.sock").exists():
        return
    import checks
    import image_identity
    import runtime
    base = Path(args.file).parent
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,127}", base.name):
        return
    signal.setitimer(signal.ITIMER_REAL, 0.36)
    try:
        if base.parent != host_root() or native.operational_files(base) != [Path(d.args.file) for d in docs]:
            return
        rows = native.inventory(base.name)
        if not any(r["State"]["Status"] == "running" and
                   labels(r).get(checks.PREFIX+"oneoff", "").lower() != "true" for r in rows):
            return
        if not all(checks.canonical(labels(r), base, [d.args.file for d in docs]) for r in rows):
            return
        command, inputs, _, _ = native.prepare(docs, args)
        model, missing = native.render(base, command, [])
        if missing or model["name"] != base.name:
            return
        if any(native.read_local(p, optional=True) != raw for p, raw in inputs.items()):
            return
        regular = [r for r in rows if labels(r).get(checks.PREFIX+"oneoff", "").lower() != "true"
                   and labels(r).get(checks.PREFIX+"service") in model["services"]]
        running = {r["Name"].lstrip("/") for r in regular if r["State"]["Status"] == "running"}
        if not running:
            return
        private = disclosure.properties(docs, args.secrets) if args.redact else {"*"}
        local = image_identity.Lookup().collect(model, model, regular, private)
        report = runtime.evaluate(model, model, regular, local)
        changes = [d for d in report["differences"] if d["material"] and d["container"] in running]
        disclosure.protect_runtime(report, private)
        if changes:
            count = len(changes)
            services = len({d["service"] for d in changes})
            kinds = ", ".join(sorted({d["check"] for d in changes}))
            print("⚠ Running deployment differs from saved configuration.", file=sys.stderr)
            print(f"  {count} difference{'s' if count != 1 else ''} across {services} "
                  f"service{'s' if services != 1 else ''} ({kinds}).", file=sys.stderr)
            if args.verbose:
                for row in changes:
                    print(f"  {row['service']} · {row['check']} · {row['message']}", file=sys.stderr)
            print(f"  Run 'docker-kit lint {base.name}' for details.", file=sys.stderr)
    except Exception:
        if args.verbose:
            print("  Runtime comparison unavailable.", file=sys.stderr)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)


def show_args():
    class Parser(argparse.ArgumentParser):
        def error(self, message):
            self.exit(2, "docker-kit show: Invalid arguments. See docker-kit show --help.\n")

    parser = Parser(prog="docker-kit show", allow_abbrev=False,
                    description="Preview a trusted Compose recipe. Output may contain credentials.")
    parser.add_argument("file", nargs="?", metavar="STACK|PATH")
    parser.add_argument("--verbose", "-v", action="store_true", help="Explain inputs on stderr")
    parser.add_argument("--config", action="store_true", help="Show effective Docker Kit settings and origins")
    parser.add_argument("--expand", action="store_true", help="Include reviewed service environment files")
    parser.add_argument("--no-runtime", action="store_true", help="Skip local Engine comparison")
    parser.add_argument("--env-file", help="Select an interpolation file instead of local .env")
    parser.add_argument("--override", action="append", default=[], help="Supply an ordered override (repeatable)")
    parser.add_argument("--show-secrets", dest="redact", action="store_false",
                        help="Include declared secrets, even in pipes and files")
    colors = parser.add_mutually_exclusive_group()
    colors.add_argument("--plain", dest="color", action="store_const", const="never")
    colors.add_argument("--color", choices=("auto", "always", "never"), default="auto")
    parser.set_defaults(stage="source", format="text", host=False, color="auto", redact=True)
    args = parser.parse_args()
    if args.config and args.expand:
        parser.error("conflicting views")
    args.color = args.color == "always" or (args.color == "auto" and sys.stdout.isatty()
        and os.getenv("TERM", "dumb") not in ("", "dumb") and "NO_COLOR" not in os.environ)
    return args


def show():
    import lint
    args = show_args()
    if not lint.yaml:
        raise OSError
    signal.signal(signal.SIGALRM, lint.timeout)
    signal.alarm(12)
    args.file = args.file or "."
    try:
        _, path = select(args)
        layers = [Path(p).absolute() for p in args.override]
        if not layers and path.name in BASES:
            override = choose(path.parent, args, OVERRIDES)
            if override:
                layers.append(override)
    except ValueError as error:
        print("docker-kit show:", error, file=sys.stderr)
        return 2
    if not present(path) or len(layers) > 8 or len({p.name for p in [path, *layers]}) != len(layers)+1:
        print("docker-kit show: Select a readable Compose file and distinct overrides. "
              "Usage: docker-kit show [STACK|PATH]", file=sys.stderr)
        return 2
    args.file = str(path)
    if sum(p.lstat().st_size for p in [path, *layers]) > 4 << 20:
        raise lint.Limit
    docs = [read_document(p) for p in [path, *layers]]
    for index, doc in enumerate(docs):
        if doc.file == "<withheld>":
            doc.file = f"<source {index+1}>"
    import settings
    if args.config:
        return settings.display(docs, args)
    # Do not evaluate the project, run a second native probe or silently
    # fall back to disclosure when configuration cannot be read.
    args.secrets = set()
    args.historical = set()
    metadata = {}
    if args.redact:
        prefs = settings.resolve(docs, args)
        if any(p["result"] in ("failed", "invalid") for p in prefs.problems):
            print("Cannot establish secret declarations. Review docker-kit show --config.", file=sys.stderr)
            return 2 if any(p["result"] == "failed" for p in prefs.problems) else 1
        if prefs.ambiguous or not prefs.trusted and prefs.history:
            print("Cannot verify secret declarations. Check explicit metadata and file ownership.", file=sys.stderr)
            return 3
        args.historical = prefs.historical
        args.secrets = prefs.classified
        metadata = prefs.values.get("environment", {})
    args.layers = [doc.file for doc in docs[1:]]
    issues = set()
    # Sequence items can share a path. Only scalar replacements in the
    # supported block merge have a single winner.
    winners = {}
    for layer in docs[1:]:
        for node, fields, key in walk(layer.root):
            if not key and (len(fields) == 3 and fields[-1] != "ports" or
                            len(fields) == 4 and fields[2] in ("environment", "labels")):
                winners[fields] = (layer.file, node.event.start_mark.line+1)
    merged = docs[0]
    try:
        for layer in docs[1:]:
            merged = merge_document(merged, layer, winners)
        output_docs = [merged]
    except Partial:
        issues.add("Cannot safely consolidate overrides. Showing separate source documents.")
        output_docs = docs
    project = docs[0].root.fields().get("name")
    declared = project is not None
    project = project.value if project and re.fullmatch("[a-z0-9][a-z0-9_-]*", project.value or "") else None
    names = set()
    for doc in docs:
        for node, fields, key in walk(doc.root):
            if key:
                if not fields and node.value == "include" or len(fields) == 2 and node.value in ("extends", "provider"):
                    issues.add("External composition preserved without loading other projects.")
                continue
            names.update(filter(None, re.findall(r"\$\$|\$\{?([a-zA-Z_]\w*)", node.value, re.ASCII)))

    base = path.parent
    env = Path(args.env_file).absolute() if args.env_file else base/".env"
    inputs, files, origins = {}, {}, {}
    trusted = (base.resolve() == base and native.trusted(base, directory=True)
               and all(p.resolve() == p and native.trusted(p) for p in [path, *layers]))
    if args.expand and len(output_docs) == 1:
        try:
            if not trusted and any(key and node.value == "env_file" for node, _, key in walk(merged.root)):
                raise Partial
            for service, sources, keys in env_sources(merged, base):
                if len(files) >= 64:
                    raise Partial
                files[service], origins[service] = sources, keys
        except (Partial, native.Failure, OSError, UnicodeError):
            issues.add("Service environment inputs missing or unsupported. Keeping env_file declarations.")
            files.clear()
    values = {}
    expanded = {}
    # If every optional file is absent, Compose has no values to contribute.
    native_files = files if any(files.values()) else {}
    if names or native_files or args.env_file:
        try:
            if (args.env_file or present(env) or files) and not trusted:
                raise Partial
            env = native.selected_environment(base, args, inputs)
            raw_inputs = [inputs[env], *(s for sources in files.values() for s in sources)]
            if names.intersection({"HOME", "DOCKER_CONFIG", "PATH", "LC_ALL"}) or any(
                    re.search(rb"\$\{?(?:HOME|DOCKER_CONFIG|PATH|LC_ALL)\b", raw or b"")
                    for raw in raw_inputs):
                raise Partial
            if declared and not project and ("COMPOSE_PROJECT_NAME" in names or
                    any(b"COMPOSE_PROJECT_NAME" in (raw or b"") for raw in raw_inputs)):
                raise Partial
            if inputs[env] or native_files or names.intersection({"COMPOSE_PROJECT_NAME", "PWD"}):
                values, expanded = native.preview_values(base, project, inputs[env], names, native_files)
        except (Partial, native.Failure, OSError, UnicodeError, ValueError, KeyError):
            values = None
            issues.add("Cannot safely resolve selected inputs. Check local files, permissions and Compose.")
    if files and not native_files:
        expanded = {service: {} for service in files}
    if expanded:
        try:
            output_docs = [expand_document(merged, expanded, origins)]
        except Partial:
            expanded = {}
            issues.add("Cannot safely expand service files. Keeping env_file declarations.")
    try:
        args.secrets = disclosure.dependencies(args.secrets, [inputs.get(env), *(
            raw for sources in files.values() for raw in sources)], metadata)
    except ValueError:
        print("Cannot verify classified references. Check environment syntax.", file=sys.stderr)
        return 3
    args.historical.update(args.secrets)
    occurrences = []
    replacements = {}
    # Compose interpolates before merging. Check even replaced values and
    # retain the real source coordinates across line insertions.
    if layers or expanded:
        for doc in docs:
            for node, fields, key in walk(doc.root):
                if key or "$" not in node.value:
                    continue
                where = (doc.file, node.event.start_mark.line+1)

                def record(name, kind):
                    winner = winners.get(fields)
                    if winner and winner != where:
                        replacements[where] = winner
                    occurrences.append((name, kind, *where))

                try:
                    if node.event.tag or node.event.anchor or node.event.style in ("|", ">"):
                        raise Partial
                    for _ in bounded(interpolate(node.value, values, record)):
                        pass
                except Partial:
                    issues.add("Unsupported interpolation at %s:%d." % where)
        if layers and (issues or any(kind == MISSING for _, kind, *_ in occurrences)):
            issues.add("Cannot safely consolidate overrides. Showing separate source documents.")
            output_docs = docs
    documents = [display(doc, values, args, None if layers or expanded else occurrences, issues)
                 for doc in output_docs]
    if len(documents) == 1:
        rendered = documents[0]
    else:
        rendered = "\n".join(f"# Source: {doc.file}\n" + ("" if doc.document.explicit else "---\n") + text
                             for doc, text in zip(docs, documents))
    if len(rendered.encode()) > 12 << 20:
        raise lint.Limit
    signal.alarm(0)

    def notice(message):
        print(message, file=sys.stderr)

    notice(disclosure.NOTICE if args.redact else disclosure.REVEAL)
    unresolved = sorted({key for key, kind, *_ in occurrences if kind == MISSING})
    if unresolved:
        issues.add("Unresolved: " + ", ".join(unresolved))
    conflicts = sorted({key for key, *_ in occurrences if key in os.environ and values is not None and
                        os.environ[key].replace("$", "$$") != values.get(key)})
    if conflicts:
        notice("⚠ Different shell inputs ignored: " + ", ".join(conflicts))
    if args.verbose:
        notice("Docker Kit · Compose Preview\n")
        notice("  Stack          " + (project or lint.identifier(base.name)))
        notice("  Source         " + docs[0].file)
        env_name = env.name if re.fullmatch(r"\.env(?:\.[\w.-]+)?", env.name) else lint.identifier(env.name)
        notice("  Environment    " + (env_name if env.exists() else "none"))
        notice("  Overrides      " + (", ".join(args.layers) or "none"))
        if expanded and len(output_docs) == 1:
            for service, entries in origins.items():
                notice(f"  Service files  {lint.identifier(service)} · " + (", ".join(dict.fromkeys(entries.values())) or "empty"))
        lines = {}
        for number, line in enumerate((inputs.get(env) or b"").decode(errors="replace").splitlines(), 1):
            assignment = re.match(r"\s*(?:export\s+)?([a-zA-Z_]\w*)\s*=", line)
            if assignment:
                lines[assignment[1]] = number
        superseded = []
        if len(output_docs) == 1 and replacements:
            contributing = []
            for row in occurrences:
                name, kind, file, line = row
                if (file, line) in replacements:
                    superseded.append((name, file, line, *replacements[file, line]))
                else:
                    contributing.append(row)
            occurrences = contributing
        for style, label in ((SUPPLIED, "Supplied"), (DEFAULT, "Defaults"), (MISSING, "Unresolved")):
            uses = [(name, file, line) for name, kind, file, line in occurrences if style == kind]
            if uses:
                notice(f"\n  {label} · {len(uses)}")
                for name, file, line in uses:
                    source = f"{env_name}:{lines[name]} → " if style == SUPPLIED and name in lines else ""
                    notice(f"    {name:24} {source}{file}:{line}")
        if superseded:
            notice(f"\n  Superseded · {len(superseded)}")
            for name, file, line, target, number in superseded:
                notice(f"    {name:24} {file}:{line} → overridden by {target}:{number}")
    for issue in sorted(issues):
        notice("⚠ " + issue)
    if not issues:
        runtime_preview(docs, args)
    sys.stdout.buffer.write(rendered.encode("utf-8"))
    return 3 if issues else 0


if __name__ == "__main__":
    try:
        sys.exit(show())
    except Invalid as error:
        sys.exit("docker-kit show: " + str(error))
    except Exception:
        print("docker-kit show: Cannot inspect the selected inputs. Check permissions, limits and dependencies.",
              file=sys.stderr)
        sys.exit(2)
