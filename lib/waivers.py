# File:        lib/waivers.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Standards dispositions and interactive local exceptions.
# SPDX-License-Identifier: 0BSD
"""Waiver matching happens after inspection. Operational consumers never import this module."""
import fcntl
import os
from pathlib import Path
import readline
import stat
import sys
import tempfile

import lint
import native
import settings
from settings import LOCAL, describe, origin


def candidates(rule, check=None, service=None):
    for suffix in (["@" + service, ""] if service else [""]):
        if check:
            yield rule + "/" + check + suffix
        yield rule + suffix


def specificity(key):
    return 2 * ("@" in key) + ("/" in key)


def remaining(selected, values):
    rule, check, service = settings.SELECTOR.fullmatch(selected).groups()
    for other, value in values.items():
        r, c, s = settings.SELECTOR.fullmatch(other).groups()
        if not value or r != rule or specificity(other) <= specificity(selected):
            continue
        if (check and c and c != check) or (service and s and s != service):
            continue
        winner = next(k for k in candidates(rule, check or c, service or s) if k in values)
        if winner == other:
            yield other


def eligible(row):
    # Some conventions also block operations. Their independent evidence and
    # practical consequences must remain visible, even when the warning is waived.
    if row["domain"] != "standard" or row["result"] != "deviation":
        return False
    if row["rule"] == "HEALTH-01":
        return row["check"] == "healthcheck"
    return row["evidence"] == "source" or row["check"] in (
        "shared-alias", "external-link", "external-bind", "mount-type", "volumes-from",
        "networkless", "expectation")


def matches(row):
    return candidates(row["rule"], row["check"], row["target"].get("service"))


def apply(data, state, args):
    from projects import note
    report = state.report(args.redact)
    data["settings"] = report
    data["waiversDisabled"] = args.no_waivers
    for problem in state.problems:
        note(data, "configuration", problem["message"], stage="settings", result=problem["result"],
             action="Review the declaration with docker-kit show --settings --verbose.")
        row = data["findings"][-1]
        if problem["line"]:
            row["location"] = dict(file=problem["file"], line=problem["line"], column=problem["column"],
                                   endLine=problem["line"], endColumn=problem["column"]+1)
        else:
            row["message"] = problem["file"] + " · " + row["message"]
    for row in data["findings"]:
        row["disposition"] = "active"
        if not state.valid or not eligible(row):
            continue
        selector = next((s for s in matches(row) if s in state.waivers), None)
        if selector:
            value = report["effective"]["lint"]["waivers"][selector]
            row["waiver"] = dict(selector=selector, value=value,
                                 origin=state.winner(("lint", "waivers", selector)))
            if value is not False and not args.no_waivers:
                row["disposition"] = "waived"
                data["summary"]["waived"] += 1


def details(data):
    lines = ["", "  Waived findings"]
    for row in data["findings"]:
        if row["disposition"] != "waived":
            continue
        waiver = row["waiver"]
        where = origin(row["location"]) if row["location"] else row["evidence"]
        lines.append(f"    {next(matches(row))} · {where} · {row['message']}")
        lines.append(f"      {waiver['selector']} · {origin(waiver['origin'])}")
        if isinstance(waiver["value"], str):
            lines.append("      " + lint.safe(waiver["value"]))
    return lines


def listing(state, args):
    lines = ["Docker Kit · Lint Waivers" + (" · REDACTED" if args.redact else " · UNREDACTED"), ""]
    values = state.report(args.redact)["effective"]["lint"]["waivers"]
    groups = {}
    for selector, value in sorted(values.items()):
        entry = state.winner(("lint", "waivers", selector))
        group = entry["source"].capitalize() + " (" + entry["file"] + ")"
        label = "Enforce" if value is False else "Waive"
        why = " · " + lint.safe(value) if isinstance(value, str) else ""
        groups.setdefault(group, []).append(f"    {label}  {selector}{why}")
    for group, entries in groups.items():
        lines.extend(["  " + group, *entries, ""])
    if not groups:
        lines.append("  No effective waivers.")
    if args.verbose:
        lines.extend(["  Configuration history", *settings.history(state, args.redact)])
    return "\n".join(lines)


def selection(count):
    while True:
        answer = input("Selection [1,3-5] or Enter to cancel: ").strip()
        if not answer:
            return []
        try:
            chosen = set()
            for item in answer.split(","):
                first, dash, last = item.partition("-")
                start, stop = int(first), int(last if dash else first)
                if not 1 <= start <= stop <= count:
                    raise ValueError
                chosen.update(range(start-1, stop))
            return sorted(chosen)
        except ValueError:
            print("Choose listed numbers or ascending ranges.")


def explain(selector):
    suggestion = {"NET-04/explicit-protocol": "Intentionally relying on the default TCP protocol.",
                  "HEALTH-01/healthcheck": "Process supervision is sufficient for this service.",
                  "IMG-01/explicit-tag": "Intentionally using the implicit image tag.",
                  "FMT-05/property-order": "Preserve the authored property order."}.get(
                      selector.split("@")[0], "Keep this deliberate exception to " + selector.split("@")[0] + ".")
    print("  Suggested: " + suggestion)
    while True:
        choice = input("[Enter] Accept  [E] Edit  [N] No explanation: ").lower().strip()
        if not choice:
            return suggestion
        if choice == "n":
            return True
        if choice == "e":
            readline.set_startup_hook(lambda: readline.insert_text(suggestion))
            try:
                text = input("Explanation: ").strip()
            finally:
                readline.set_startup_hook(None)
            if text and "$" not in text and text.isprintable() and len(text) <= 2048:
                return text
            print("Use printable literal text without dollar signs, up to 2048 characters.")


def patch(state, path, changes):
    """Edit simple block mappings only. Keep unrelated source bytes verbatim."""
    raw = state.inputs[path] or b""
    text = raw.decode()
    if "\r" in text or "\ufeff" in text or any(c in text for c in "\x85\u2028\u2029"):
        raise ValueError
    lines = text.splitlines(True)
    if any(line.startswith(("---", "...", "%")) for line in lines):
        raise ValueError
    node = state.local
    prefix = []
    at = len(lines)
    column = 0
    for name in ("lint", "waivers"):
        if node:
            if (not node.mapping or node.event.flow_style or "inherit" in node.fields()
                    or node.event.start_mark.column != column):
                raise ValueError
            at = node.last_line()
            if at is None:
                raise ValueError
            at += 1
            node = node.fields().get(name)
        if not node:
            prefix.append(" " * column + name + ":\n")
        column += 2
    remaining = dict(changes)
    if node and node.mapping and not node.children and node.event.flow_style:
        line = node.event.start_mark.line
        if lines[line].strip() != "{}":
            raise ValueError
        lines[line] = ""
        at = line
        node = None
    if node:
        if not node.mapping or node.event.flow_style or "inherit" in node.fields():
            raise ValueError
        for key, value in node.pairs():
            start, end = value.event.start_mark, value.end
            line = key.event.start_mark.line
            if (not value.value or key.event.start_mark.column != column or
                    start.line != line or end.line != line or lines[line][:column] != " "*column):
                raise ValueError
            at = line+1
            if key.value not in remaining:
                continue
            change = remaining.pop(key.value)
            tail = lines[line][end.column:]
            if change is None:
                lines[line] = " "*column + tail.lstrip() if tail.strip() else ""
            else:
                lines[line] = lines[line][:start.column] + describe(change) + tail
        if not remaining and all(k.value in changes and changes[k.value] is None for k, _ in node.pairs()):
            prefix.append(" "*column + "{}\n")
    if prefix or remaining:
        if at and lines[at-1] and not lines[at-1].endswith("\n"):
            lines[at-1] += "\n"
        lines[at:at] = prefix + ["    " + key + ": " + describe(value) + "\n"
                                 for key, value in remaining.items()]
    return "".join(lines).encode()


def publish(state, path, raw):
    if path.parent.resolve() != path.parent or not native.trusted(path.parent, directory=True):
        raise ValueError
    fd = os.open(path.parent, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete_on_close=False) as f:
            if state.inputs[path] is not None:
                info = path.lstat()
                if (info.st_nlink != 1 or not native.trusted(path) or os.listxattr(path, follow_symlinks=False)
                        or info.st_ctime_ns != state.identity.st_ctime_ns or not os.path.samestat(info, state.identity)):
                    raise ValueError
                os.fchown(f.fileno(), -1, info.st_gid)
                os.fchmod(f.fileno(), stat.S_IMODE(info.st_mode) & 0o644)
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
            f.close()
            for source, before in state.inputs.items():
                if before is None:
                    if os.path.lexists(source):
                        raise ValueError
                elif lint.read_source(source) != before:
                    raise ValueError
            if not os.path.samestat(os.fstat(fd), path.parent.lstat()):
                raise ValueError
            if state.inputs[path] is None:
                os.link(f.name, path)
            else:
                if path.lstat().st_ctime_ns != state.identity.st_ctime_ns:
                    raise ValueError
                os.replace(f.name, path)
            os.fsync(fd)
    finally:
        os.close(fd)


def manage(docs, data, state, args):
    path = Path(args.file).parent/LOCAL
    if (not state.trusted or path in [Path(d.args.file) for d in docs] or
            args.env_file and path == Path(args.env_file).absolute()):
        print("Unsafe input ownership or path. Review .docker-kit.yaml manually.", file=sys.stderr)
        raise SystemExit(2)
    groups = {}
    print("Docker Kit · " + ("Waiver Management" if args.waive else "Remove Waivers"))
    print("\n  " + (docs[0].project or lint.identifier(path.parent.name)) + " · " + docs[0].file)
    for row in data["findings"]:
        if eligible(row) and row["disposition"] == "active":
            key = next(matches(row))
            if settings.selector_error(key):
                continue
            groups.setdefault(key, []).append(row)
    options = sorted(groups if args.waive else [s for s, v in state.waivers.items() if v is not False])
    if not options:
        print("No applicable waivers.")
        return False
    print("Changes apply to every current and future match in this stack.")
    for index, key in enumerate(options, 1):
        label = (f"{groups[key][0]['message']} ×{len(groups[key])}" if args.waive else
                 origin(state.winner(("lint", "waivers", key))))
        print(f"  [{index}] {key} · {label}")
    if args.waive:
        print(f"  {sum(map(len, groups.values()))} active · {len(groups)} selectable")
    selected = [options[i] for i in selection(len(options))]
    if not selected:
        return False
    changes = {}
    try:
        if args.waive:
            for index, key in enumerate(selected, 1):
                print(f"[{index}/{len(selected)}] {key}")
                changes[key] = explain(key)
        else:
            for key in selected:
                local = state.winner(("lint", "waivers", key))["source"] == "local"
                changes[key] = None if local else False
            # Test removal against the inherited map, including less specific
            # matches that could immediately reinstate the suppression.
            trial = settings.resolve(docs, args, replacement=patch(state, path, changes))
            for key in sorted(selected, key=specificity):
                rule, check, service = settings.SELECTOR.fullmatch(key).groups()
                # A service-wide selector outranks even a rule/subcheck.
                checks = {check}
                if service and not check:
                    checks.update(m[2] for s in trial.waivers
                                  if (m := settings.SELECTOR.fullmatch(s))[1] == rule and not m[3])
                for subcheck in checks:
                    order = list(candidates(rule, subcheck, service))
                    winner = next((s for s in order if s in trial.waivers), None)
                    if winner and trial.waivers[winner] and order.index(winner) >= order.index(key):
                        changes[key] = False
                        trial.waivers[key] = False
                        break
        raw = patch(state, path, changes)
        proposed = settings.resolve(docs, args, replacement=raw)
        if not proposed.clean or len(raw) > lint.MAX_BYTES:
            raise ValueError
        if proposed.values["ignore"] != state.values["ignore"] or any(
                state.waivers.get(s) != proposed.waivers.get(s)
                for s in state.waivers.keys() | proposed.waivers.keys() if s not in changes):
            raise ValueError
        for key in selected:
            rule, check, service = settings.SELECTOR.fullmatch(key).groups()
            winning = next((s for s in candidates(rule, check, service) if s in proposed.waivers), None)
            if args.waive and proposed.waivers.get(key) != changes[key]:
                raise ValueError
            if bool(winning and proposed.waivers[winning]) != args.waive:
                raise ValueError
            if args.unwaive:
                for other in remaining(key, proposed.waivers):
                    print("  Still waived where more specific: " + other)
        print("\n" + LOCAL + "\nlint:\n  waivers:")
        for key, value in changes.items():
            print(f"    {key}: {describe(value)}" if value is not None else f"    # Remove {key}")
        if args.waive:
            total = sum(len(groups[k]) for k in selected)
            print(f"Current warnings to suppress: {total}")
        if input("Save changes? [y/N] ").strip().lower() not in ("y", "yes"):
            return False
        publish(state, path, raw)
        print("Saved " + LOCAL)
        return True
    except (ValueError, OSError, lint.Limit):
        print("Cannot safely edit .docker-kit.yaml. Review changes and edit lint.waivers manually "
              "using a two-space block mapping.", file=sys.stderr)
        raise SystemExit(2) from None
