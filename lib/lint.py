# File:        lib/lint.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Docker Kit diagnostics and source inspection.
# SPDX-License-Identifier: 0BSD
"""Docker Kit diagnostics and source inspection."""
import argparse
from bisect import bisect_right
from functools import cache
import hashlib
import json
from ipaddress import ip_address
from pathlib import Path
import os
import re
import signal
import stat
import sys
from dataclasses import dataclass, field

try:
    import yaml
    from yaml import events as ev
except ImportError:
    yaml = None

LIB = Path(__file__).resolve().parent
sys.path.insert(0, str(LIB))
CATALOG = (Path("/usr/local/share/docker-kit/rules.json") if LIB == Path("/usr/local/lib/docker-kit")
           else LIB.parent / "standards/rules.json")

MAX_BYTES = 2 * 1024 * 1024
MAX_REPORT = 1024 * 1024
MAX_FINDINGS = 500


class Usage(argparse.ArgumentParser):
    def error(self, message):
        # argparse can include raw command-line values in errors.
        self.exit(2, "Invalid lint arguments. See docker-kit lint --help.\n")


def arguments():
    parser = Usage(prog="docker-kit lint", allow_abbrev=False,
                   description="Inspect this stack, or the host outside a stack. Use --source for offline authoring.")
    parser.add_argument("file", nargs="?", metavar="STACK|PATH")
    parser.add_argument("--host", action="store_true", help="Inspect all local definitions and containers")
    mode = parser.add_mutually_exclusive_group()
    for stage, explanation in (("source", "Only authored source. No Docker or .env"),
                               ("resolved", "Require Compose resolution of a trusted stack"),
                               ("runtime", "Inspect resolved inputs, containers and local images without pulling")):
        mode.add_argument("--" + stage, dest="stage", action="store_const", const=stage, help=explanation)
    parser.add_argument("--for", dest="operation", choices=("backup", "restore", "monitor"),
                        help="Require read-only operation prerequisites")
    parser.add_argument("--profile", action="append", default=[], help="Select a Compose profile (repeatable)")
    parser.add_argument("--env-file", help="Use this interpolation file instead of stack .env")
    parser.add_argument("--override", action="append", default=[], help="Explicit ordered override (repeatable)")
    parser.add_argument("--project", action="append", metavar="NAME", help="Expected explicit project name")
    parser.add_argument("--format", action="append", choices=["text", "json"])
    parser.add_argument("-j", "--json", action="append_const", dest="format", const="json", help="Alias for --format json")
    parser.add_argument("-v", "--verbose", action="count", default=0, help="Explain findings with annotated source.")
    parser.add_argument("-s", "--strict", action="count", default=0, help="Exit 4 for active warnings on complete runs")
    parser.add_argument("--plain", action="store_true", help="Disable terminal color without changing disclosure")
    parser.add_argument("--show-secrets", dest="redact", action="store_false",
                        help="Include declared secrets in source excerpts and settings")
    management = parser.add_mutually_exclusive_group()
    for flag, description in (("waive", "Select warnings to waive locally"),
                              ("unwaive", "Restore local enforcement interactively"),
                              ("waivers", "List effective waiver preferences"),
                              ("no-waivers", "Temporarily disable saved waivers")):
        management.add_argument("--" + flag, action="store_true", help=description)
    args = parser.parse_args()
    for key in ("project", "format"):
        values = getattr(args, key) or [None]
        if len(values) != 1:
            parser.error("repeated option")
        setattr(args, key, values[0])
    if (args.verbose > 1 or args.strict > 1 or (args.format == "json" and args.verbose)
            or args.file == "-" or (args.project is not None and
                                    not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,127}", args.project))):
        parser.error("invalid combination")
    if ((args.host and (args.file or args.project or args.override or args.env_file)) or
            (args.stage == "source" and (args.operation or args.profile or args.env_file)) or
            len(args.override) > 8 or len(args.profile) > 32 or
            any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*|\*", p) for p in args.profile)):
        parser.error("conflicting inspection options")
    if args.waive or args.unwaive or args.waivers:
        if args.host or args.operation or (not args.waivers and
                (args.format == "json" or not all(s.isatty() for s in (sys.stdin, sys.stdout, sys.stderr)))):
            parser.error("use one stack and an interactive terminal")
        args.file = args.file or "."
    if args.stage is None and (args.env_file or args.profile or args.override):
        args.stage = "resolved"
    return args


def excerpt(text):
    # Bound even strings made entirely of escaped controls or wide characters.
    result = safe(text[:160])
    return result[:160] + ("…" if len(text) > 160 or len(result) > 160 else "")


def safe(text):
    """Escape controls, including terminal escapes and Unicode direction overrides."""
    return "".join(c if c.isprintable() else ascii(c)[1:-1] for c in text)


def service_key(value):
    return value if re.fullmatch(r"[A-Za-z0-9._-]{1,256}", value) else "<withheld>"


def identifier(value):
    if re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}", value):
        return value
    return "<withheld>"


class Limit(Exception):
    pass


@dataclass
class Node:
    event: object
    children: list = field(default_factory=list)
    end: object = None

    @property
    def value(self):
        return getattr(self.event, "value", None)

    @property
    def mapping(self):
        return isinstance(self.event, ev.MappingStartEvent)

    @property
    def opaque(self):
        return isinstance(self.event, ev.AliasEvent) or self.event.tag is not None

    def last_line(self):
        # A block end mark can point at the next key. Follow its last value.
        last = self
        while last.children and not last.event.flow_style:
            last = last.children[-1]
        if getattr(last.event, "style", None) in ("|", ">"):
            return None  # Chomping can make blank lines significant.
        return last.end.line

    def pairs(self):
        return zip(self.children[::2], self.children[1::2])

    def fields(self):
        return {k.value: v for k, v in self.pairs() if k.value is not None}


def span(file, start, end):
    return dict(file=file, line=start.line + 1, column=start.column + 1,
                endLine=end.line + 1, endColumn=end.column + 1)


try:
    POLICY = json.loads(CATALOG.read_text())
    if not all(isinstance(POLICY[key], dict) for key in ("referenceTitles", "subcheckSections", "diagnosticSections")):
        raise ValueError
    SECTIONS = {name: (i, 0) for i, name in enumerate(POLICY["sections"])}
    RANK = {name: (group, i) for group, keys in enumerate(POLICY["groups"], 1)
            for i, name in enumerate(keys)}
except (OSError, ValueError, KeyError, TypeError):
    sys.stderr.write("Cannot read lint policy. Check the installed catalog or standards/rules.json.\n")
    sys.exit(2)


@cache
def documentation_revision():
    """Use public provenance only as a hint for links to this installed catalog."""
    if LIB == Path("/usr/local/lib/docker-kit"):
        receipt = Path("/var/lib/docker-kit/installed.json")
        try:
            info = receipt.lstat()
            if stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_mode & 0o022 == 0 and info.st_size <= 65536:
                data = json.loads(receipt.read_bytes())
                commit = data["commit"]
                if (isinstance(commit, str) and re.fullmatch("[0-9a-f]{40}", commit) and
                        data["components"]["standards/rules.json"] == hashlib.sha256(CATALOG.read_bytes()).hexdigest()):
                    return commit
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            pass
    return "main"


def reference(row):
    rule = row["rule"]
    if not rule:
        return None
    check = row.get("comparison") or row["check"]
    if check == "network-namespace":
        check = "network"
    section = (POLICY["subcheckSections"].get(rule + "/" + check) or
               POLICY["diagnosticSections"].get(rule) or POLICY["rules"][rule]["section"])
    path, anchor = ("standards/" + section).split("#")
    return dict(title=POLICY["referenceTitles"][section], path=path, anchor=anchor,
                url=f"https://github.com/bobapplemac/docker-kit/blob/{documentation_revision()}/{path}#{anchor}")


PORT = r"[0-9]{1,5}(?:-[0-9]{1,5})?"
SHORT_PORT = re.compile(r"(?:(\[[a-fA-F0-9:.]+\]|(?:[0-9]{1,3}\.){3}[0-9]{1,3}):)?" rf"(?:({PORT}):)?({PORT})")


def shape(value):
    """Mask variable expressions for lexical checks without resolving them."""
    for _ in range(16):
        masked = re.sub(r"\$\{[^{}]*\}|\$[a-zA-Z_][a-zA-Z_0-9]*", "?", value)
        if masked == value:
            break
        value = masked
    return "?" if "$" in value else value


def port_target(host, published, target):
    # An unknown selector component doesn't erase an observable protocol omission.
    item = {"protocol": "tcp"}
    for key, value in (("target", target), ("published", published)):
        if value is None and key == "published":
            continue
        if re.fullmatch(PORT, value or ""):
            item[key] = int(value) if value.isdigit() else value
        else:
            item["ambiguous"] = True
    if host is not None:
        try:
            item["host"] = str(ip_address(host.strip("[]").split("%")[0]))
            if "%" in host:
                item["ambiguous"] = True
        except ValueError:
            item["ambiguous"] = True
    return item


def ordered_indices(ranks):
    """Retain a longest ordered subsequence, including equally ranked extensions."""
    tails, indices, previous = [], [], []
    for i, rank in enumerate(ranks):
        slot = bisect_right(tails, rank)
        previous.append(indices[slot-1] if slot else -1)
        tails[slot:slot+1] = [rank]
        indices[slot:slot+1] = [i]
    keep = []
    i = indices[-1]
    while i != -1:
        keep.append(i)
        i = previous[i]
    return keep[::-1]


def events(text):
    # PyYAML 6 can raise ValueError from chr() rather than a marked scanner
    # error on out-of-range \U escapes. Preserve the scanner position.
    loader = yaml.SafeLoader(text)
    try:
        while True:
            try:
                event = loader.get_event()
            except (ValueError, OverflowError) as error:
                if "chr()" not in str(error) and "Python int too large" not in str(error):
                    raise
                raise yaml.scanner.ScannerError(problem_mark=loader.get_mark()) from None
            if event is None:
                return
            yield event
    finally:
        loader.dispose()


class Review:
    def __init__(self, args):
        self.args = args
        self.file = identifier(os.path.basename(args.file))
        self.project = None
        self.root = None
        self.port_style = None
        self.blocks = {}
        self.scalar_lines = set()
        self.lines = []
        self.findings = []

    def runtime_evidence(self, diff):
        rule = "DRIFT-01" if diff["material"] or diff["check"] == "coverage" else "HEALTH-01"
        if diff["check"] not in POLICY["diagnostics"][rule]:
            raise ValueError("Unregistered runtime diagnostic")
        return rule

    def location(self, node):
        if isinstance(node, Node):
            e = node.event
            return span(self.file, e.start_mark, e.end_mark)
        return node

    def add(self, code, node, message, action, *, service=None, prop=None, item=None,
            result="deviation", observed=None, expected=None, why=None, related=None):
        if len(self.findings) >= MAX_FINDINGS - 1 and code != "inspection/limit":
            raise Limit
        family, check = code.split("/")
        domain = family if family.islower() else "standard"
        if domain == "standard" and check not in POLICY["rules"][family]["checks"]:
            raise ValueError("Unregistered lint subcheck")
        severity = {"deviation": "warning", "unknown": None, "invalid": "error", "failed": "error"}[result]
        target = {}
        if service is not None:
            target["service"] = service_key(service)
            if target["service"] == "<withheld>":
                target["ambiguous"] = True
        if prop:
            target["field"] = prop
        if item:
            if item.get("ambiguous"):
                target["ambiguous"] = True
            if fields := {k: v for k, v in item.items() if k != "ambiguous"}:
                target["item"] = fields
        location = self.location(node)
        if isinstance(node, Node) and node.children:
            self.record_block(location["line"], node)
        row = dict(domain=domain, rule=family if domain == "standard" else None, check=check,
                   result=result, severity=severity, evidence="source", target=target, location=location,
                   message=message, observed=observed, expected=expected, why=why, action=action, snippet=None)
        if related:
            row["related"] = [self.location(related)]
        self.findings.append(row)

    def fail(self, check, message, action):
        self.add("inspection/" + check, None, message, action, result="failed")

    def parse(self, text):
        # Keep lexical order, explicit duplicates and marks. Never construct YAML
        # objects, expand aliases or let implicit typing resolve Compose values.
        stack, anchors, root = [], set(), None
        aliases = 0
        for count, event in enumerate(events(text), 1):
            if count > 100000 or len(stack) > 128:
                raise Limit
            if isinstance(event, ev.DocumentStartEvent):
                if root:
                    self.add("source/multiple-documents", Node(event), "Multiple YAML documents.",
                             "Inspect one complete Compose document at a time.", result="unknown")
                    return None
                self.document = event
            elif isinstance(event, ev.CollectionEndEvent):
                stack.pop().end = event.end_mark
            elif isinstance(event, ev.NodeEvent):
                if isinstance(event, ev.ScalarEvent) and event.end_mark.line > event.start_mark.line:
                    # Protect multiline content, including a block's chomped final lines.
                    stop = event.end_mark.line + bool(event.end_mark.column)
                    self.scalar_lines.update(range(event.start_mark.line, stop))
                node = Node(event, end=event.end_mark)
                if isinstance(event, ev.AliasEvent):
                    aliases += 1
                    if aliases > 1024:
                        raise Limit
                    if event.anchor not in anchors:
                        self.add("source/undefined-alias", node, "Alias has no preceding anchor.",
                                 "Check the anchor name and declaration order.", result="invalid")
                elif event.anchor:
                    anchors.add(event.anchor)
                if stack:
                    stack[-1].children.append(node)
                else:
                    root = node
                if isinstance(event, ev.CollectionStartEvent):
                    stack.append(node)
        return root

    def check_keys(self, node, path=()):
        if node.mapping:
            seen = {}
            for key, value in node.pairs():
                name = key.value
                if name is None or key.opaque:
                    self.add("source/unsupported-key", key, "Cannot identify this mapping key.",
                             "Review the key with native Compose.", result="unknown")
                    continue
                if name in seen:
                    original = seen[name]
                    pos = self.location(original)
                    self.add("source/duplicate-key", key,
                             f"Duplicate key. First declared at {pos['line']}:{pos['column']}.",
                             "Keep the intended definition once, then run lint again.",
                             service=path[1] if len(path) >= 2 and path[0] == "services" else None,
                             prop=name if len(path) == 2 and path[0] == "services" and name in RANK else None,
                             result="invalid", related=original, expected="one explicit key",
                             observed="repeated explicit key", why="Choosing a winner can hide a conflicting value.")
                seen.setdefault(name, key)
                self.check_keys(value, path + (name,))
        else:
            for child in node.children:
                self.check_keys(child, path)

    def unknown(self, node, service=None, prop=None, check="unsupported-shape"):
        subject = prop or "declaration"
        if check == "external-definition":
            subject = "external definitions without the referenced source"
        elif check == "inherited-fields":
            subject = "inherited fields without merge or alias resolution"
        self.add("source/" + check, node, f"Cannot assess {subject}.",
                 "Review the effective definition with trusted Compose inputs.",
                 service=service, prop=prop, result="unknown")

    def inspect(self, data):
        if yaml is None:
            self.fail("dependency", "PyYAML unavailable.", "Install the Debian python3-yaml package.")
            return
        try:
            text = data.decode("utf-8-sig")
        except UnicodeError:
            self.add("source/encoding", None, "Input is not UTF-8.", "Check the file encoding.", result="invalid")
            return
        self.lines = re.split(r"\r\n|[\r\n\x85\u2028\u2029]", text)
        try:
            root = self.parse(text)
        except yaml.YAMLError as error:
            mark = getattr(error, "problem_mark", None)
            invalid_escape = mark and text[max(0, mark.index-2):mark.index] == "\\U"
            self.add("source/syntax", span(self.file, mark, mark) if mark else None,
                     "Invalid YAML Unicode escape." if invalid_escape else "Cannot parse YAML.",
                     "Use a valid Unicode code point." if invalid_escape else
                     "Check quoting, collection delimiters and indentation near this point.",
                     result="invalid")
            return
        if root is None and self.findings:
            return
        if root is None or (root.value == "" and not root.event.style):
            self.add("source/empty", root, "Empty YAML document.", "Select a complete Compose file.", result="invalid")
            return
        self.root = root
        if root.mapping:
            names = [v for k, v in root.pairs() if k.value == "name"]
            if len(names) == 1 and names[0].value and not names[0].opaque and "$" not in names[0].value:
                self.project = identifier(names[0].value)
        self.check_keys(root)
        if any(f["result"] == "invalid" for f in self.findings):
            return
        if not root.mapping or root.opaque:
            self.unknown(root)
            return
        self.reuse(root)
        self.layout(root, text)
        fields = root.fields()
        name = fields.get("name")
        if name is None:
            if "<<" not in fields and ("services" in fields or "include" in fields):
                self.add("ID-02/explicit-name", root, "Declare an explicit project name.",
                         "Check the deployed identity before adding a top-level name.", prop="name",
                         observed="absent", expected="explicit name", why="Implicit names depend on checkout location.")
        elif not name.opaque and name.value == "":
            self.add("ID-02/explicit-name", name, "Specify a nonempty project name.",
                     "Check the deployed identity before setting a name.", prop="name")
        elif name.opaque or not name.value or "$" in name.value:
            if self.args.project:
                self.add("ID-02/expected-name", name, "Cannot compare the project name from source.",
                         "Confirm the effective project name with trusted local inputs.",
                         result="unknown", prop="name", observed="unresolved name", expected="requested name")
            elif not name.value or name.opaque:
                self.unknown(name, prop="name")
        else:
            if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name.value):
                self.add("ID-02/name-style", name, "Use lowercase kebab-case for the project name.",
                         "Plan any change to an existing project as a migration.", prop="name",
                         observed="noncanonical spelling", expected="lowercase words separated by hyphens")
            if self.args.project and self.args.project != name.value:
                self.add("ID-02/expected-name", name, "Reconcile the declared and expected project names.",
                         "Review the intended identity before renaming an existing deployment.", prop="name",
                         observed="different literal name", expected="requested name",
                         why="Changing project identity can create a separate deployment.")
        if "include" in fields:
            self.unknown(fields["include"], check="external-definition")
        if "<<" in fields:
            self.unknown(fields["<<"], check="inherited-fields")
        services = fields.get("services")
        if services is None:
            if not {"include", "<<"}.intersection(fields):
                self.unknown(root, prop="services")
            return
        if not services.mapping or services.opaque or not services.children:
            self.unknown(services, prop="services")
            return
        previous = None
        for key, body in services.pairs():
            if key.value is None or key.opaque:
                continue
            if previous and not services.event.flow_style and key.value != "<<":
                self.gap(previous, key, "service", key.value)
            previous = body if key.value != "<<" else None
            if key.value == "<<" or body.opaque:
                self.unknown(body, key.value, check="inherited-fields")
            elif not body.mapping:
                self.unknown(body, key.value)
            else:
                self.service(key.value, body)

    def reuse(self, node, merged=False):
        if isinstance(node.event, ev.AliasEvent):
            if not merged:
                self.add("FMT-01/alias", node, "Prefer an explicit definition to a YAML alias.",
                         "Check the referenced value before replacing the alias.")
            return
        if node.event.anchor:
            self.add("FMT-01/anchor", node, "Prefer an explicit definition to a YAML anchor.",
                     "Review all consumers together. Interpolate deployment values where useful.")
        if node.mapping:
            for key, value in node.pairs():
                merge = key.value == "<<" and not getattr(key.event, "style", None)
                if merge:
                    self.add("FMT-01/merge-key", key, "Declare inherited properties explicitly.",
                             "Check merge precedence before replacing the merge key.")
                self.reuse(key)
                self.reuse(value, merge)
        else:
            for child in node.children:
                self.reuse(child, merged)

    def layout(self, root, text):
        if self.file != "compose.yaml":
            self.add("FMT-01/filename", None, "Use compose.yaml as the filename.",
                     "Review file selection and references before renaming to compose.yaml.",
                     expected="compose.yaml", observed="alternate filename")
        if self.document.explicit:
            self.add("FMT-01/document-marker", Node(self.document), "Omit the leading YAML document marker.",
                     "Keep one complete Compose document per file.")
        for i, separator in enumerate(re.finditer(r"\r\n|[\r\n\x85\u2028\u2029]", text)):
            # Check original separators, not YAML's normalized scalar values.
            if separator.group() != "\n":
                self.add("FMT-05/line-ending", self.point(i, len(self.lines[i])), "Use LF line endings.",
                         "Preserve application data in embedded scripts and configuration.", expected="LF", observed="non-LF")
                break
        self.whitespace()
        for key, _ in root.pairs():
            if key.value == "version":
                self.add("FMT-01/obsolete-version", key, "Remove the obsolete top-level version.",
                         "Check compatibility with older Compose clients first.", prop="version")
        self.indent(root, 0)
        self.order_fields(root)

    def whitespace(self):
        lines = self.lines
        if not lines[0].strip():
            self.add("FMT-05/leading-blank", self.point(0, 0), "Remove leading blank lines.",
                     "Start on line 1 with a declaration or a comment header.")
        elif lines[0].startswith("#"):
            end = 1
            while end < len(lines) and lines[end].startswith("#"):
                end += 1
            first = end
            while first < len(lines) and not lines[first].strip():
                first += 1
            if first < len(lines) and first - end != 1 and not lines[first].lstrip().startswith("#"):
                self.add("FMT-05/header-gap", self.point(first, 0), "Leave one blank line after the header.",
                         "The header is optional.", expected="1", observed=str(first-end))
        for i, line in enumerate(lines):
            if i in self.scalar_lines:
                continue
            trimmed = line.rstrip(" \t")
            if len(trimmed) != len(line):
                self.add("FMT-05/" + ("trailing-space" if trimmed else "separator-space"),
                         self.point(i, len(trimmed)),
                         "Remove trailing whitespace." if trimmed else "Empty the whitespace-only line.",
                         "Keep intentional spaces inside scalar values.", item={"ambiguous": True})
        last = len(lines) - 1
        while last and not lines[last].strip():
            last -= 1
        if last not in self.scalar_lines and len(lines) - last != 2:
            self.add("FMT-05/final-newline", self.point(last, len(lines[last])),
                     "End the file with exactly one newline.", "Preserve the final value and its quoting.")

    def point(self, line, column):
        return dict(file=self.file, line=line+1, column=column+1, endLine=line+1, endColumn=column+1)

    def indent(self, node, expected):
        # Check block starts once per subtree. Inline flow, block content and
        # indentation of continued scalar lines belong to the YAML parser.
        if not node.children or node.event.flow_style or node.event.anchor or node.opaque:
            return
        start = node.event.start_mark
        column = start.column
        if column != expected:
            self.add("FMT-05/indent", self.point(start.line, column),
                     f"Indent this block with {expected} spaces.",
                     "Use two spaces per block level. Keep multiline payloads intact.",
                     expected=str(expected), observed=str(column), item={"ambiguous": True})
            return
        for child in node.children:
            self.indent(child, column + 2)

    def record_block(self, line, value):
        last = value.last_line()
        if last is not None and line <= last + 1 <= line + 5:
            self.blocks[line] = last + 1

    def gap(self, before, key, kind, service=None, prop=None):
        start = before.last_line()
        stop = key.event.start_mark.line
        if start is None or start >= stop:
            return
        # Only a directly attached, equally indented comment block has clear ownership.
        while stop > start + 1:
            line = self.lines[stop-1]
            if not line.lstrip().startswith("#"):
                break
            if len(line) - len(line.lstrip()) != key.event.start_mark.column:
                return
            stop -= 1
        if any(line.strip() for line in self.lines[start+1:stop]):
            return
        actual = stop - start - 1
        wanted = {"service": 2, "property": 0}.get(kind, 1)
        if actual == wanted:
            return
        name = "service " + identifier(service) if kind == "service" else prop
        if wanted == 0:
            message = f"Remove the blank line before {name}." if actual == 1 else f"Remove blank lines before {name}."
            advice = "Keep properties in the same logical group together."
        elif wanted == 1:
            message = (f"Insert a blank line before {name}." if not actual else
                       f"Leave one blank line before {name}.")
            advice = f"Separate populated {kind}s with one empty line."
        else:
            message = f"Leave two blank lines before {name}."
            advice = "Keep attached comments with the following service."
        self.add("FMT-05/" + kind + "-gap", key, message, advice, service=service, prop=prop,
                 observed=str(actual), expected=str(wanted), related=self.point(start, len(self.lines[start])))

    def order_fields(self, node, service=None):
        # Unknown fields interrupt adjacency, not the relative order of known keys.
        run = []
        for index, (key, value) in enumerate(node.pairs()):
            name = key.value or ""
            if service is None:
                if name.startswith("x-") and name != "x-docker-kit":
                    name = "x-*"
                rank = SECTIONS.get(name)
                if name == "x-docker-kit" and index == len(node.children)//2 - 1 and "services" in node.fields():
                    rank = (len(SECTIONS), 0)
            else:
                rank = RANK.get(name)
            if rank is not None and not key.opaque:
                if value.children and service is not None:
                    self.record_block(key.event.start_mark.line + 1, value)
                run.append((key, value, name, rank, index))
        if len(run) < 2:
            return
        keep = ordered_indices([entry[3] for entry in run])
        retained = set(keep)
        ranks = [run[j][3] for j in keep]
        for i, (key, _, name, rank, index) in enumerate(run):
            if i not in retained:
                slot = bisect_right(ranks, rank)
                if slot and keep[slot-1] > i:
                    direction, anchor = "after", run[keep[slot-1]]
                else:
                    direction, anchor = "before", run[keep[slot]]
                if service is None:
                    code = "FMT-01/section-order"
                else:
                    group = anchor[3][0] != rank[0]
                    code = "FMT-05/group-order" if group else "FMT-05/property-order"
                # Show just the populated convention, never a rewritten block.
                if code == "FMT-05/property-order":
                    expected = [n for n in POLICY["groups"][rank[0]-1] if any(r[2] == n for r in run)]
                else:
                    expected = [name, anchor[2]] if direction == "before" else [anchor[2], name]
                self.add(code, key, f"Place {name} {direction} {anchor[2]}.",
                         "Keep the value and attached comments together.",
                         service=service, prop=name, related=anchor[0], observed="out of order",
                         expected=" → ".join(expected))
            elif not node.event.flow_style and i and i-1 in retained and run[i-1][4] == index-1:
                kind = "section" if service is None else "group"
                if run[i-1][3][0] == rank[0] and service is not None:
                    kind = "property"
                self.gap(run[i-1][1], key, kind, service, name)

    def service(self, service, body):
        self.order_fields(body, service)
        fields = body.fields()
        if "<<" in fields:
            self.unknown(fields["<<"], service, check="inherited-fields")
        if "extends" in fields:
            self.unknown(fields["extends"], service, check="external-definition")
        image = fields.get("image")
        if image:
            self.image(service, image)

        for prop in ("environment", "labels"):
            if prop in fields:
                self.strings(service, prop, fields[prop])
        for prop, entries in fields.items():
            if prop in ("ports", "expose"):
                self.ports(service, prop, entries)

    def strings(self, service, prop, node):
        labels = prop == "labels"
        if node.opaque:
            self.unknown(node, service, prop)
        elif isinstance(node.event, ev.SequenceStartEvent):
            # Compose interpolates a list entry as a value, not a mapping key.
            if labels and any("$" in (v.value or "").partition("=")[0] for v in node.children):
                return
            self.add("CFG-01/" + ("label-mapping" if labels else "mapping-style"), node,
                     f"Use mapping syntax for {prop}.",
                     "Check duplicate keys, empty values and interpolation before changing syntax."
                     if labels else "Check duplicates, pass-through names, empty values and interpolation before converting.",
                     service=service, prop=prop, observed="list", expected="mapping",
                     why="Changing representation can change native resolution.")
        elif node.mapping:
            for key, value in node.pairs():
                if key.value == "<<" or value.opaque or value.value is None:
                    self.unknown(value, service, prop)
                    continue
                if (value.event.style or value.value in ("", "~", "null", "Null", "NULL")
                        or value.event.start_mark.line != value.end.line):
                    continue
                name = identifier(key.value or "")
                item = {"key": name} if name != "<withheld>" else {"ambiguous": True}
                self.add("CFG-01/" + ("label-quoted-value" if labels else "quoted-value"), value,
                         "Quote the label value." if labels else "Quote the environment value.",
                         "Confirm the intended string and compare native resolution.",
                         service=service, prop=prop, item=item, observed="plain scalar",
                         expected="quoted string", why="Quoting can change YAML types and leading zeros.")
        elif node.value not in ("", "~", "null", "Null", "NULL"):
            self.unknown(node, service, prop)

    def ports(self, service, prop, node):
        if node.opaque or not isinstance(node.event, ev.SequenceStartEvent):
            self.unknown(node, service, prop)
            return
        for entry in node.children:
            item = None
            if not entry.opaque and entry.mapping and prop == "ports":
                fields = entry.fields()
                if "protocol" in fields:
                    if fields["protocol"].value:
                        continue
                elif "<<" not in fields and "target" in fields:
                    host = fields.get("host_ip")
                    published = fields.get("published")
                    item = port_target((host.value or "?") if host else None,
                                       (published.value or "?") if published else None, fields["target"].value)
            elif not entry.opaque and entry.value and entry.event.style in (None, "'", '"'):
                value = shape(entry.value)
                address, _, protocol = value.partition("/")
                match = SHORT_PORT.fullmatch(address)
                if match and (prop == "ports" or match[1] is None and match[2] is None):
                    item = port_target(*match.groups())
                elif prop == "ports" and "?" in address and ":" in address:
                    # The published side need not be known to see a literal target.
                    target = address.rsplit(":", 1)[1]
                    if re.fullmatch(PORT, target):
                        item = port_target(None, "?", target)
                if item or protocol:
                    quoted = bool(entry.event.style)
                    if self.port_style is None:
                        self.port_style = (quoted, entry)
                    elif quoted != self.port_style[0]:
                        selector = dict(item or {"ambiguous": True})
                        if protocol in ("tcp", "udp", "sctp"):
                            selector["protocol"] = protocol
                        elif protocol:
                            selector.pop("protocol", None)
                            selector["ambiguous"] = True
                        self.add("NET-04/consistent-quoting", entry, "Use consistent quoting for ports and expose.",
                                 "Choose one style across services. Keep address, range and protocol unchanged.",
                                 service=service, prop=prop, related=self.port_style[1],
                                 item=selector,
                                 observed="quoted" if quoted else "plain", expected="plain" if quoted else "quoted")
                if protocol:
                    continue
            if item is None:
                self.add("NET-04/explicit-protocol", entry, "Source does not establish the transport protocol.",
                         "Verify the complete mapping with trusted local inputs.", result="unknown",
                         service=service, prop=prop, expected="explicit protocol", observed="unresolved mapping",
                         item={"ambiguous": True})
                continue
            action = ("Set protocol: tcp to retain the default. Keep all other mapping fields."
                      if entry.mapping else "Append /tcp to retain the default. Preserve the address and port mapping.")
            self.add("NET-04/explicit-protocol", entry, "Specify an explicit transport protocol.", action,
                     service=service, prop=prop, item=item, observed="implicit protocol",
                     expected="explicit protocol", why="Docker Kit makes the implicit TCP default visible.")

    def image(self, service, node):
        literal = shape(node.value or "")
        if not node.opaque and re.fullmatch(r"[^@\s]+@[\w+.-]+:[\w=?-]+", literal):
            return
        tail = literal.rsplit("/", 1)[-1]
        if not node.opaque and re.fullmatch(r"[^:$@\s]+:[^:$@\s]+", tail):
            return
        if not node.opaque and re.fullmatch(r"[a-zA-Z0-9._-]+", tail):
            self.add("IMG-01/explicit-tag", node, "Specify an explicit image tag or digest.",
                     "Choose the intended version or digest. Explicit :latest is acceptable.",
                     service=service, prop="image", observed="no tag or digest", expected="explicit tag or digest",
                     why="An implicit latest hides the update choice.")
        else:
            self.add("IMG-01/explicit-tag", node, "Source does not establish the image tag or digest.",
                     "Check the resolved image with trusted local inputs.", result="unknown",
                     service=service, prop="image", observed="unresolved reference", expected="explicit tag or digest")


def order(row):
    location = row["location"] or {}
    return (not location, *(location.get(k, 0) for k in ("line", "column", "endLine", "endColumn")),
            row["domain"], row["rule"] or "", row["check"], json.dumps(row["target"], sort_keys=True))


def report(review):
    rows = sorted(review.findings, key=order)
    # Repeated semantic keys can be navigated but cannot safely identify a
    # persistent exception. Keep every occurrence and flag the ambiguity.
    seen = {}
    for row in rows:
        key = row["rule"], row["check"], json.dumps(row["target"], sort_keys=True)
        if key in seen:
            seen[key]["ambiguous"] = row["target"]["ambiguous"] = True
        else:
            seen[key] = row["target"]
    results = {row["result"] for row in rows}
    counts = dict(errors=sum(r["severity"] == "error" for r in rows),
                  warnings=sum(r["severity"] == "warning" for r in rows),
                  unknown=sum(r["result"] == "unknown" for r in rows), info=0, waived=0)
    if "failed" in results:
        coverage, code = "failed", 2
    elif "invalid" in results:
        coverage, code = "blocked", 1
    elif "unknown" in results:
        coverage, code = "partial", 3
    else:
        coverage, code = "complete", 4 if counts["warnings"] and review.args.strict else 0
    return dict(schema="docker-kit.lint/2", standard=POLICY["standard"], ruleset=POLICY["ruleset"],
                scope=dict(stage="template", files=[review.file], expectedProject=review.args.project,
                           declaredProject=review.project), strict=bool(review.args.strict),
                coverage=dict(source=coverage, native="not_requested", runtime="not_requested"),
                redacted=review.args.redact, findings=rows, summary=counts, exitCode=code)


# Spelling is an authoring hint only. Disclosure never depends on this pattern.
LIKELY = re.compile(r"(?:^|_)(?:PASSWORD|PASSWD|TOKEN|API_KEY|PRIVATE_KEY|CLIENT_SECRET|SECRET_KEY)$", re.I)


def setup_advice(reviews, data, state, plan):
    import disclosure
    import show
    from projects import note

    seen = set()

    def suggest(rule, check, message, action, patch, service=None, location=None, info=False):
        if len(data["findings"]) >= MAX_FINDINGS or (check, message) in seen:
            return
        seen.add((check, message))
        note(data, check, message, result="info" if info else "deviation",
             stage="source" if location or check == "recursive-mode" else "resolved",
             rule=rule, service=service_key(service) if service else None, action=action)
        data["findings"][-1].update(location=location, suggestion={"x-docker-kit":patch})

    specs = state.values.get("environment", {})
    for doc in reviews:
        for node, path, key in show.walk(doc.root):
            if key or not path or path[0] == "x-docker-kit":
                continue
            names = disclosure.references(node.value)
            service = path[1] if path[0] == "services" and len(path) > 1 else None
            if service and len(path) >= 3 and path[2] == "environment":
                if len(path) == 4:
                    names.add(path[-1])
                elif "=" in node.value:
                    names.add(node.value.partition("=")[0])
            for name in sorted(names):
                spec = specs.get(name, {})
                if (LIKELY.search(name) and re.fullmatch(r"[a-zA-Z_]\w{0,127}", name, re.ASCII)
                        and "secret" not in spec and "generate" not in spec and not names & state.classified):
                    suggest("CFG-05", "secret-classification", name + " may contain a secret.",
                            "Declare secret: true to mask this variable, or false for an intentional public value.",
                            {"environment": {name: {"secret":True}}}, service, doc.location(node))

    for name, spec in state.values.get("directories", {}).items():
        for prop in ("file_mode", "directory_mode"):
            if prop in spec and int(spec[prop],8) & 2:
                suggest("SET-03", "recursive-mode", f"Review world-writable {prop} on {name}.",
                        "Limit descendant access to the application identities that need it.",
                        {"directories":{name:{prop:format(int(spec[prop], 8) & ~2, "04o")}}})
    if not plan or not plan.full or {"*", "volumes"} & plan.env.private_fields:
        return
    base = plan.env.base
    declared = {i.resource.path:i.resource for i in plan.fs.items if i.resource}
    markers = plan.fs.markers()
    for service, spec in plan.full["services"].items():
        for mount in spec.get("volumes", []):
            if mount.get("type") != "bind":
                continue
            path = Path(mount["source"])
            if (path in markers or str(path) in ("/etc/localtime","/etc/timezone","/var/run/docker.sock")
                    or any(path.is_relative_to(p) for p in ("/dev","/proc","/run","/sys"))):
                continue
            try:
                local = path.is_relative_to(base)
                name = "./"+str(path.relative_to(base)) if local else str(path)
                if not name.isprintable() or len(name) > 512:
                    continue
                obj = declared.get(path)
                if not obj and path in plan.fs.by_path:
                    continue  # Unresolved metadata already explains this pending resource.
                link = path.is_symlink() or obj and obj.link
                target = obj.target if obj else path.resolve()
                external = not target.is_relative_to(base)
                section = "files" if target.is_file() else "directories"
                if external and not (obj and (obj.mount or obj.canary)):
                    patch = {section:{obj.key if obj else name:{"require_mount":"<mounted filesystem>"}}}
                    suggest("SET-01","external-verification", f"Verify external storage for {name}.",
                            "Declare the actual mount where applicable. Ordinary root-filesystem data may need no mount.",
                            patch, service)
                if external and section == "directories" and not (obj and obj.canary):
                    suggest("SET-01","canary", f"Consider a storage canary for {name}.",
                            "Select a regular file on the intended storage.",
                            {"directories":{obj.key if obj else name:{"canary":".online"}}}, service, info=True)
                if obj or not local:
                    continue
                if link:
                    suggest("SET-01", "symlink", f"Link {name} lacks preparation instructions.",
                            "Confirm the intended target before declaring it.",
                            {section:{name:{"symlink":"<verified target>"}}}, service, info=True)
                elif not path.exists():
                    suggest("SET-01", "missing-source", f"Missing undeclared bind source {name}.",
                            "Confirm file or directory type first. Distribute nonempty configuration with the recipe.",
                            {"directories":{name:{}}}, service)
                elif path.is_dir():
                    suggest("SET-01", "directory", f"Directory {name} lacks preparation instructions.",
                            "Specify ownership and permissions if required.",
                            {"directories":{name:{}}}, service, info=True)
            except (ValueError, OSError, RuntimeError):
                continue


def context(review, rows, names=None, historical=()):
    import disclosure
    review.display = disclosure.source_lines(review, names, historical) if review.args.redact else review.lines
    if names is None and review.args.redact:
        for row in rows:
            if row["check"] == "duplicate-key":
                for mark in [row["location"], *row["related"]]:
                    i = mark["line"] - 1
                    if i < len(review.lines) and re.fullmatch(r" *[a-z_]+", review.lines[i][:mark["endColumn"]-1]):
                        review.display[i] = review.lines[i][:mark["endColumn"]-1] + ": <source withheld>"
    for row in rows:
        loc = row["location"]
        if loc and loc["file"] == review.file and row["domain"] != "settings" and loc["line"] <= len(review.display):
            row["snippet"] = excerpt(review.display[loc["line"]-1])


def annotation(review, row):
    loc = row["location"]
    if not loc or loc["line"] > len(review.lines):
        return []
    marks = [loc, *row.get("related", [])]
    # Include short blocks and a line on either side. For distant references
    # show separate windows rather than dumping the intervening configuration.
    selected = set()
    for mark in marks:
        line = mark["line"]
        stop = review.blocks.get(line, line)
        selected.update(range(max(1, line-1), min(len(review.lines), stop+1)+1))
    insert = loc["line"]
    gap = row["check"].endswith("-gap")
    if gap and row["observed"] == "0":
        while insert > 1 and review.lines[insert-2].lstrip().startswith("#") and row["check"] != "header-gap":
            insert -= 1
        selected.add(insert)
    if max(selected) - min(selected) < 9:
        selected.update(range(min(selected), max(selected)+1))
    digits = max(4, len(str(max(selected))))
    gutter = " " * (digits + 3) + "│ "
    context = []
    previous = None
    for line in sorted(selected):
        if previous and line > previous + 1:
            context.append(gutter + "…")
        previous = line
        raw = review.lines[line-1]
        shown = review.display[line-1]
        targets = [m for m in marks if m["line"] == line]
        if not targets and not raw.strip() and line in (min(selected), max(selected)):
            continue
        if line == insert and gap and row["observed"] == "0":
            context.append(gutter + "+ blank line" + ("s" if row["expected"] == "2" else ""))
        context.append(f"  {line:{digits}} │ {excerpt(shown)}".rstrip())
        for mark in targets:
            if gap and mark is not loc:
                continue
            left = mark["column"] - 1
            end = max(left + 1, mark["endColumn"] - 1)
            # Source coordinates remain authoritative after redaction. Avoid
            # carets when clipping, escapes or display width change the prefix.
            if (line != mark["endLine"] or end > 160 or raw[:end] != shown[:end]
                    or not raw[:end].isascii() or not raw[:end].isprintable()):
                if len(marks) > 1:
                    context.append(gutter + ("primary" if mark is loc else "reference") +
                                   f" at {line}:{left+1}")
                continue
            width = 1 if gap else end-left
            pointer = "^"*width if mark is loc else "~"*width + " reference"
            context.append(gutter + " "*left + pointer)
    return context


def section(row):
    if row["result"] in ("failed", "invalid"):
        return "Configuration and inspection errors"
    if row["result"] == "unknown" or row["check"] == "coverage":
        return "Inspection limitations"
    if "suggestion" in row:
        return "Setup recommendations"
    if row["rule"] == "HEALTH-01":
        return "Health"
    if row["rule"] == "DRIFT-01":
        return "Configuration drift"
    if row.get("blocks") or row["check"] in ("external-bind", "external-link"):
        return "Operational restrictions"
    return "Standards" if row["rule"] else "Inspection notes"


def terminal(review, data):
    color = (not review.args.plain and sys.stdout.isatty() and os.environ.get("TERM", "dumb") not in ("", "dumb")
             and "NO_COLOR" not in os.environ)

    def paint(text, style):
        return f"\033[{style}m{text}\033[0m" if color else text

    verbose = review.args.verbose
    title = paint("Docker Kit · Compose Linter", 1)
    if verbose:
        title += " · Declared secrets masked" if review.args.redact else " · Showing secrets"
    names = {"native": "Resolved", "runtime": "Runtime"}
    layers = ["Source"] + [names[stage] for stage in ("native", "runtime") if data["coverage"][stage] in ("complete", "partial")]
    header = ([paint(review.project, 1)] if review.project else []) + [review.file, " + ".join(layers)]
    lines = [title, "", "  " + " · ".join(header), ""]
    active = [r for r in data["findings"] if r.get("disposition") != "waived"]
    waived = data["summary"]["waived"]
    if data.get("waiversDisabled"):
        lines.append("  Saved waivers disabled for this inspection.")
    if waived and not active:
        lines.append("  " + paint("✓ No active findings", 32) + paint(f" · {waived} waived", 2))
    elif not data["findings"]:
        lines.append("  " + paint("✓ No findings." if layers == ["Source"] else "✓ No findings", 32))
    groups = {title: [] for title in ("Configuration and inspection errors", "Standards", "Setup recommendations", "Health",
                                      "Configuration drift", "Operational restrictions", "Inspection limitations",
                                      "Inspection notes")}
    widths = [0] * 4
    for row in active:
        loc = row["location"]
        line, col = (str(loc["line"]), str(loc["column"])) if loc else ("-", "")
        label, tint = {"warning": ("WARN", 33), "error": ("ERROR", 31), None: ("UNKNOWN", 36), "info": ("INFO", 36)}[row["severity"]]
        code = row["rule"] or names.get(row["domain"], row["domain"]).lower()
        if not row["rule"] or verbose:
            code += "/" + row["check"]
        columns = (line, col, label, code)
        widths = [max(width, len(value)) for width, value in zip(widths, columns)]
        groups[section(row)].append((*columns, tint, row))
    lw, cw, sw, rw = widths
    for title, rows in groups.items():
        if not rows:
            continue
        if lines[-1]:
            lines.append("")
        lines.append("  " + paint(title, 1))
        for line, col, label, code, tint, row in rows:
            loc = row["location"]
            pos = line + (":" + col if col else "")
            if loc and (row["domain"] == "settings" or len(data["scope"]["files"]) > 1):
                pos = loc["file"] + ":" + pos
            blocked = " [blocks " + ", ".join(row["blocks"]) + "]" if row.get("blocks") and row["result"] == "deviation" else ""
            subject = row["target"].get("service") if not loc else None
            if not verbose and subject and row["target"].get("container") and any(
                    s["service"] == subject and s["observed"] > 1 for s in data.get("runtime", {}).get("services", [])):
                subject += " · " + row["target"]["container"]
            description = (subject + " · " if subject else "") + row["message"]
            evidence = []
            if row["rule"] in ("DRIFT-01", "HEALTH-01") and row["expected"] is not None:
                evidence = ["      Expected   " + excerpt(row["expected"]), "      Observed   " + excerpt(row["observed"])]
            if row["check"] == "image" and "facts" in row:
                if "reference" not in row["facts"] and "identity" in row["facts"]:
                    evidence = ["      Declared   " + excerpt(row["imageReference"] or "unknown")]
                if row.get("localId") and row.get("deployedId"):
                    left, right = [row[k].removeprefix("sha256:") for k in ("localId", "deployedId")]
                    width = 64 if verbose or left != right and left[:12] == right[:12] else 12
                    evidence.extend(["      Local      " + left[:width], "      Deployed   " + right[:width]])
            elif row.get("imageReference") and row["check"] == "coverage":
                evidence.append("      Declared   " + excerpt(row["imageReference"]))
            if row["check"] == "live-storage" and row["result"] == "deviation":
                if bind := row.get("bind"):
                    evidence.extend(["      Host       " + excerpt(bind["host"]),
                                     "      Target     " + excerpt(bind["target"])])
                if not verbose:
                    evidence.append("      " + row["action"])
            if not verbose:
                coord = (line.rjust(lw) + ":" + col.ljust(cw)) if col else " " * (lw + cw + 1)
                if loc and (row["domain"] == "settings" or len(data["scope"]["files"]) > 1):
                    coord = pos
                message = description + blocked
                if row["result"] == "failed":
                    message += " " + row["action"]
                lines.append(f"  {paint(coord, 2)}  {paint(label.ljust(sw), tint)}  {code.ljust(rw)}  {message}")
                lines.extend("  " + entry for entry in evidence)
                continue
            position = "  " + paint(pos, 2) if loc else ""
            lines.append(f"  {paint(label, tint)}  {code}{position}  {description}{blocked}")
            if row["target"].get("container"):
                lines.append("      Container  " + row["target"]["container"])
            if row.get("comparison"):
                lines.append("      Comparison  " + row["comparison"].replace("-", " ").replace("_", " "))
            lines.extend(evidence)
            lines.extend(annotation(getattr(review, "contexts", {}).get(loc["file"], review), row) if loc and row["domain"] != "settings" else [])
            if loc:
                lines.append("")
            if row["check"].endswith("-order"):
                lines.append("      Expected order: " + row["expected"])
            if row["why"]:
                lines.append("      " + row["why"])
            if row["check"] == "external-bind":
                lines.append("      Protect the dataset separately or explicitly include a reviewed symlink target.")
            elif row["action"] and row["action"] != "Review the selected project and local deployment inputs.":
                lines.append("      " + row["action"])
            if "suggestion" in row:
                lines.append("      Suggested declaration")
                lines.extend("        " + line for line in yaml.safe_dump(
                    row["suggestion"], sort_keys=False, allow_unicode=True).splitlines())
            if ref := reference(row):
                lines.append("      Docker Kit Compose Standards · " + ref["title"])
            lines.append("")
    if waived and verbose:
        import waivers
        lines.extend(waivers.details(data))
    if "runtime" in data:
        from projects import runtime_text
        if data["findings"] and lines[-1]:
            lines.append("")
        lines.extend(runtime_text(data, verbose))
    if "readiness" in data:
        from projects import readiness_text
        if not lines[-1]:
            lines.pop()
        lines.append(readiness_text(data, verbose))
    if not active:
        return "\n".join(lines)
    if lines[-1]:
        lines.append("")
    counts = []
    for key in ("warnings", "errors", "unknown", "info"):
        n = data["summary"][key]
        if n or key == "errors":
            counts.append(f"{n} {key.removesuffix('s') if n == 1 else key}")
    if waived:
        counts.append(paint(f"{waived} waived", 2))
    if data["coverage"]["source"] != "complete":
        counts.append("Source inspection incomplete.")
    for layer in ("native", "runtime"):
        if data["coverage"][layer] in ("partial", "failed", "blocked", "unavailable"):
            if layer == "runtime" and data.get("limitations") and not data["summary"]["unknown"]:
                counts.append("Limited drift coverage")
            else:
                counts.append(names[layer] + " inspection incomplete.")
    lines.append("  " + " · ".join(counts))
    output = "\n".join(lines)
    if len(output.encode()) > MAX_REPORT:
        prefix = output.encode()[:MAX_REPORT-512].decode(errors="ignore").rsplit("\n", 1)[0]
        return prefix + "\n  … Output abbreviated. Use --json for all findings.\n\n" + lines[-1]
    return output


def read_source(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY)
    with os.fdopen(fd, "rb") as source:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError
        data = source.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise Limit
        return data


def timeout(signum, frame):
    raise Limit


def source_report(args, *, fragment=False, failure=None):
    review = Review(args)
    signal.signal(signal.SIGALRM, timeout)
    signal.alarm(10)
    try:
        if failure:
            review.fail("selection", failure, "Choose an explicit readable file or check /etc/docker-kit.yaml.")
        else:
            review.raw = read_source(args.file)
            review.inspect(review.raw)
            if fragment:
                review.findings = [f for f in review.findings if f["check"] not in
                                   ("filename", "explicit-name", "expected-name") and
                                   not (f["check"] == "unsupported-shape" and
                                        f["target"].get("field") == "services" and
                                        review.root and "services" not in review.root.fields())]
    except OSError:
        review.fail("read", "Cannot read input.", "Select one readable regular Compose file, without a symlink.")
    except (Limit, RecursionError):
        review.fail("limit", "Inspection limit reached.", "Check input size, nesting and diagnostic count.")
    finally:
        signal.alarm(0)
    data = report(review)
    # Reserve room for snippets and standards links independently of presentation.
    fixed = sum(len(json.dumps(dict(row, snippet=None), ensure_ascii=False, indent=2).encode()) +
                (1200 if row["rule"] else 800)
                for row in data["findings"])
    if fixed + 2048 >= MAX_REPORT:
        review.findings.clear()
        review.fail("limit", "Report limit reached.", "Inspect a smaller source file.")
        data = report(review)
    if data["findings"] and (args.verbose or args.format == "json"):
        context(review, data["findings"])
    return review, data


def main():
    from projects import inspect_request
    args = arguments()
    data, output = inspect_request(args, source_report, terminal, identifier)
    if getattr(args, "saved", False):
        args.waive = args.unwaive = False
        data, output = inspect_request(args, source_report, terminal, identifier)
    if args.format == "json":
        for report_data in data.get("stacks", [data]):
            report_data.setdefault("waiversDisabled", args.no_waivers)
            for row in report_data["findings"]:
                row.setdefault("disposition", "active")
                if ref := reference(row):
                    row["reference"] = ref
        output = json.dumps(data, ensure_ascii=False, indent=2)
    print(output, flush=True)
    return data["exitCode"]


if __name__ == "__main__":
    sys.modules["lint"] = sys.modules[__name__]
    try:
        sys.exit(main())
    except (KeyboardInterrupt, EOFError):
        sys.exit("Cancelled.")
    except Exception:
        # Third-party exceptions can carry source values or hostile filenames.
        sys.stderr.write("docker-kit lint: inspection failed unexpectedly.\n")
        sys.exit(2)
