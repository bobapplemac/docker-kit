# File:        lib/restore_compose.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Select exact recovered images without reformatting Compose sources.
# SPDX-License-Identifier: 0BSD
"""Only edit direct service fields. Validate withheld files with Compose before activation."""
from collections import defaultdict
import difflib
import re
from types import SimpleNamespace

import lint
import native
from receiver import require
import show


def fields(node):
    require(node.mapping and not node.opaque and not node.event.anchor and all(
        k.value and k.value != "<<" and not k.opaque for k,_ in node.pairs()),
        "An alias, merge or indirect mapping prevents a safe edit.")
    return node.fields()


def scalar(item, key):
    node = item.fields()[key]
    start, end = node.event.start_mark, node.end
    require(node.value and not node.opaque and not node.event.anchor and start.line == end.line,
            "Use a direct, single-line image or pull policy.")
    return start.index, end.index, node.event.style or ""


def change(layers, service, ident, patches):
    owners = {}
    for path, doc in layers.items():
        top = fields(doc.root)
        require("include" not in top, "Compose includes require manual reconciliation.")
        if "services" not in top:
            continue
        item = fields(top["services"]).get(service)
        if item:
            props = fields(item)
            require("extends" not in props, "Extended services require manual reconciliation.")
            for key in ("image", "build", "pull_policy"):
                if key in props:
                    owners[key] = path, item
    require("image" in owners or "build" in owners, "No direct service image or build definition.")
    path, item = owners.get("image") or owners["build"]
    text = layers[path].text
    flow = item.event.flow_style
    newline = "\r\n" if "\r\n" in text else "\n"
    first = next(k for k,_ in item.pairs() if k.value == ("image" if "image" in owners else "build"))
    start = first.event.start_mark
    indent = " "*start.column
    require(flow or text[start.index-start.column:start.index] == indent,
            "Cannot place the recovered image safely.")
    if "image" in owners:
        a,b,quote = scalar(item,"image")
        new = quote+ident+quote
        if "pull_policy" not in owners:
            if flow:
                new += ", pull_policy: never"
            else:
                pos = text.find("\n",b)
                if pos < 0:
                    patches[path].append((len(text),len(text),newline+indent+"pull_policy: never"))
                else:
                    patches[path].append((pos+1,pos+1,indent+"pull_policy: never"+newline))
        patches[path].append((a,b,new))
    else:
        join = ", " if flow else newline+indent
        properties = ["image: "+ident]
        if "pull_policy" not in owners:
            properties.append("pull_policy: never")
        patches[path].append((start.index,start.index,join.join(properties)+join))
    if "pull_policy" in owners:
        path, item = owners["pull_policy"]
        a,b,quote = scalar(item,"pull_policy")
        patches[path].append((a,b,quote+"never"+quote))


def plan(tree, pins):
    if not pins:
        return {}
    require(tree.sources.keys() == set(tree.files), "Review large, linked or missing Compose sources manually.")
    layers = {p:show.read_document(p,tree.sources[p].decode()) for p in tree.files}
    edits, patches = {}, defaultdict(list)
    for service, ident in sorted(pins.items()):
        change(layers,service,ident,patches)
    for path, actions in patches.items():
        new = layers[path].text
        for a,b,text in sorted(actions, reverse=True):
            new = new[:a]+text+new[b:]
        if layers[path].text == new:
            continue
        require(path not in tree.uneditable, f"Cannot edit {path} safely. Check hardlinks and existing .original files.")
        require(len(new.encode()) <= lint.MAX_BYTES, "Edited Compose file exceeds inspection limit.")
        show.read_document(path,new)
        edits[path] = new.encode()
    return edits


def preview(tree):
    """Zero context avoids unrelated secrets. Withhold comments, defaults and adjacent flow fields."""
    if tree.edits:
        print("\n  Compose changes · original files retained with .original suffix")
    for path,new in tree.edits.items():
        old = tree.sources[path].decode().splitlines()
        for line in difflib.unified_diff(old,new.decode().splitlines(),fromfile=str(path)+".original",
                                         tofile=str(path),n=0,lineterm=""):
            if line.startswith(("-","+")) and not line.startswith(("--- ","+++ ")):
                content = line[1:].partition("#")[0].rstrip()
                if not re.fullmatch(r"""\s*(?:image|pull_policy):\s*["']?(?:[\w./:@+-]|\$\{\w+\}|\$\w+)+["']?""",
                                    content):
                    refs = re.findall(r"(?:image:\s*['\"]?sha256:[0-9a-f]{64}|pull_policy:\s*never)",content)
                    content = "  … " + ", ".join(refs) + " [other fields withheld]"
                line = line[0]+content
            print(lint.safe(line))


def check_model(full, recovery):
    expected_services = {name for name,record in recovery.data["services"].items()
                         if not record.get("historical_only")}
    require(full["name"] == recovery.data["compose"]["project"] and full["services"].keys() == expected_services,
            "Recovered project or service set differs from the recorded Compose definition.")
    for name, ident in recovery.chosen.items():
        service = full["services"].get(name)
        require(service, f"Missing recovered service {name}.")
        if platform := service.get("platform"):
            captured = recovery.data["images"][ident].get("platform","")
            require(captured == platform or platform.count("/") == 1 and captured.startswith(platform+"/"),
                    f"{name} · declared platform differs from the recovered image.")
        ref = service.get("image") or (full["name"]+"-"+name if "build" in service else None)
        expected = recovery.pins.get(name) or recovery.reference(name)
        require(ref == expected, f"{name} · resolved image differs from the recovery plan.")
        if name in recovery.pins:
            require(service.get("pull_policy") == "never" and ref == ident,
                    f"{name} · cannot establish exact local image selection.")


def validate(tree, recovery):
    """Resolve exactly the staged sources, never a generated model or the live source deployment."""
    tree.check()
    base = tree.root.path
    files = [base/(str(p)+".incomplete") for p in tree.files]
    docs = [show.read_document(p) for p in files]
    command, inputs, _, _ = native.prepare(docs, SimpleNamespace(file=files[0],env_file=None))
    for source, path in zip(tree.files, files):
        if source in tree.sources:
            require(inputs[path] == tree.edits.get(source, tree.sources[source]),
                    "Recovered file differs from the approved Compose source.")
        if source in tree.edits:
            inputs[base/(str(source)+".original")] = tree.sources[source]
    full, missing = native.render(base,command,["*"],definitions=True)
    native.verify_paths(full,inputs,base)
    require(not missing, "Check missing interpolation inputs.")
    check_model(full, recovery)
    require(all(native.read_local(p,True) == raw for p,raw in inputs.items()), "Restored inputs changed during review.")
    tree.reviewed = inputs
    recovery.check_refs()
