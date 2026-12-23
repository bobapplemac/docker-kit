# File:        lib/restore.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Plan and execute one deliberate manifest-driven restoration.
# SPDX-License-Identifier: 0BSD
"""Preflight source, mappings and images. Keep partial data on failure. Never deploy."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import backup
import backup_policy as policy
import backup_run as run
import backup_status as status
import config
import manifests as meta
import receiver as fs
from receiver import require
import repository as repo
from restore_images import Recovery
from restore_tree import Tree, external, safe_target, PIN
from stack_archive import iec


class Source:
    def __init__(self, address):
        alias, separator, path = address.partition(":")
        if separator and "/" not in alias:
            require(policy.SSH.fullmatch(alias) and policy.literal(path), "Use SSH-ALIAS:/absolute/path.json.")
            self.host, self.path = alias, Path(path)
        else:
            self.host, self.path = "", Path(address).absolute()
        require(meta.text(address) and self.path.suffix == ".json" and ".." not in self.path.parts,
                "Select a portable JSON manifest. Legacy tarballs require manual review.")
        info = repo.call(self.host, dict(op="read", path=str(self.path)))
        self.data, self.token = info["data"], info["sha256"]
        meta.validate(self.data)
        require(self.data["schema"] == meta.STACK, "Select a stack manifest, not an image manifest.")
        self.archive = self.path.with_name(self.data["archive"]["filename"])
        self.stamp = repo.call(self.host, dict(op="stat", path=str(self.archive)))["stamp"]
        require(self.stamp[-1] == self.data["archive"]["size"], "Unexpected stack archive size.")
        directory = self.path.parent
        self.library = ((directory.parent.parent if directory.parent.name == "stacks" else directory)/"images")

    def stream(self):
        return repo.stream(self.host, self.archive, self.stamp)


def selection(args, data):
    original = Path(data["stack_path"])
    path = Path(args.destination).absolute() if args.destination else original
    if not args.destination:
        require(original == Path(config.load()["stack_root"])/data["stack"],
                "Recorded path is outside the configured stack identity. Supply an explicit new destination.")
    safe_target(path)
    print(f"Restore · {data['stack']} · {data['hostname']} · {meta.local(data['started'])} · {data['mode']}")
    print(f"  {original} → {path}")
    if data.get("note"):
        print("  Note ·", data["note"])
    if path != original:
        status.warn("Relocation keeps the original project, paths and environment. Review identity and data sources.")
    if data.get("protected"):
        print("  Protected recovery point")
    if data.get("verification", {}).get("reason") or data.get("verification", {}).get("result") == "failed":
        status.warn("This archive failed verification previously. Check the source and reverify before use.")
    if data["mode"] == "hot":
        status.warn("Hot capture. Check application and database consistency before use.")
    if data["compose"]["drift"] is not False:
        status.warn("Configuration drift was detected or could not be ruled out. Review before deployment.")
    for location in data.get("excluded_binds", []):
        status.warn(f"Direct external source {location!r} was not archived. Verify separate recovery.")
    for key, item in sorted(data["storage"].items()):
        print(f"  {key} · {item['backup']} · {iec(item['size'])} · {item.get('target',item.get('source',original/key))}")
        if item.get("canary") or item.get("require_mount") or item.get("omitted") or item["backup"] == "mountpoint":
            status.warn(f"{key} · verify storage, mount and canary requirements independently.")
    mappings = {}
    for mapping in args.map:
        key, sep, target = mapping.partition("=")
        if not sep or not key.startswith("./") or not meta.relative(key[2:]) or not policy.literal(target):
            raise ValueError("Specify --map ./resource=/absolute/target for each external dataset.")
        if Path(key) in mappings:
            raise ValueError("Duplicate resource mapping.")
        mappings[Path(key)] = Path(target)
    needed = external(data)
    missing = needed.keys()-mappings.keys()
    if missing and not args.local:
        suggested = ["docker-restore", args.manifest, str(path), "--dry-run"]
        for key, item in sorted(needed.items()):
            source = mappings.get(key, item.get("target") or item.get("source"))
            if source and policy.literal(str(source)):
                try:
                    safe_target(Path(source))
                except fs.Refusal:
                    continue
                if not Path(source).is_relative_to(path) and not os.path.lexists(source):
                    suggested.extend(["--map", f"./{key}={source}"])
        print("  Review destinations ·", shlex.join([*suggested, "--local"]))
        raise fs.Refusal("Choose --map or explicitly use --local for all other included external data.")
    for key in sorted(needed):
        print(f"  ./{key} → {mappings.get(key, path/key)}")
        if key in mappings and needed[key]["type"] == "mountpoint":
            status.warn(f"Manually mount {mappings[key]} at {path/key} after restoration.")
    return path, mappings


def postcheck(tree, recovery, pins):
    data, path = tree.data, tree.root.path
    print(f"Restored {path}. No containers started.")
    command = ["/usr/bin/python3", "-I", "-B", str(Path(__file__).with_name("lint.py")),
               "--source" if recovery.args.no_images else "--resolved", "--json", str(path/tree.files[0])]
    for override in [*tree.files[1:], *([PIN] if pins else [])]:
        command.extend(["--override", str(path/override)])
    try:
        check = subprocess.run(command, cwd="/", stdin=subprocess.DEVNULL, capture_output=True,
                               timeout=90, env=dict(PATH="/usr/bin:/bin", LC_ALL="C"))
        report = json.loads(check.stdout)
        print("  Read-only lint ·", check.returncode, "·", len(report["findings"]), "finding(s)")
        ready = (not check.returncode and report.get("readiness", {}).get("restore") == "ready"
                 and report["readiness"].get("setup") in (None, "verified", "complete", "not_applicable"))
    except (ValueError, TypeError, OSError, KeyError, subprocess.TimeoutExpired):
        status.warn("Post-restore lint unavailable.")
        ready = False
    print(f"  Review {shlex.join(['docker-kit','lint',str(path)])} and docker-kit setup --check before use.")
    if (not ready or recovery.manual or str(path) != data["stack_path"] or data["compose"]["project"] != path.name
            or tree.warnings or data.get("excluded_binds") or data["compose"]["drift"] is not False
            or data["mode"] == "hot" or any(x["type"] != "contents" for x in tree.storage.values())):
        status.warn("Manual reconciliation required. Recheck storage, profiles and service identity.")
        return
    options = ["docker","compose"]
    for name in [*tree.files, *([PIN] if pins else [])]:
        options.extend(["-f",str(path/name)])
    print("  After verifying prerequisites ·", shlex.join([*options,"up","-d","--pull","never","--no-build"]))
    print("  Later ordinary Compose runs may select different images.")


def restore(args):
    source = Source(args.manifest)
    path, mappings = selection(args, source.data)
    tree = Tree(source.data, path, mappings, allow_loss=args.allow_metadata_loss)
    recovery = Recovery(source.data, source.host, source.library, args)
    tree.capacity(recovery.space())
    pins = recovery.choose()
    if args.dry_run and not args.verify:
        print("Dry run · contents, metadata support and exact image recovery require verification.")
        return 0
    print("Checking stack archive integrity and extraction paths.", flush=True)
    with source.stream() as stream:
        held = tree.inspect(stream)
    require(not pins or PIN not in held, "Existing recovery file. Use --no-images and reconcile pins manually.")
    if args.dry_run:
        print("Dry run · stack verified. No files, images or tags changed.")
        return 0
    require(args.yes or status.confirm("Proceed with restoration?"),
            "Restoration cancelled. Noninteractive restore requires --yes.")
    current = Source(args.manifest)
    require(current.token == source.token and current.stamp == source.stamp,
            "Recovery inputs changed since preflight.")
    fresh = Tree(source.data, path, mappings, allow_loss=args.allow_metadata_loss)
    for key, target in fresh.targets.items():
        require(target.before["identity"] == tree.targets[key].before["identity"] and
                target.new == tree.targets[key].new, "Destination storage changed since preflight.")
    fresh.capacity(recovery.space())
    recovery.unchanged()
    try:
        with tree.reserve(held | ({PIN} if pins else set()), source.token):
            with source.stream() as stream:
                require(tree.inspect(stream, write=True) == held, "Deployment file set changed.")
            recovery.apply()
            tree.finish(held, pins)
    except BaseException:
        if tree.started:
            status.warn("Restoration interrupted. Partial paths and image changes have been retained.")
            for target in tree.targets.values():
                status.warn(f"Review {target.path}")
            for item in recovery.changed:
                status.warn("Check "+item)
            if tree.published:
                status.warn("Deployment files are visible and marker removed. Verify durability and storage before use.")
            else:
                status.warn(f"Do not deploy. Check {path/run.MARKER} and .incomplete files. "
                            "Resolve storage and image issues. Retry only at clean new paths.")
        raise
    postcheck(tree, recovery, pins)
    return 0


def main(argv):
    if argv[:1] == ["list"]:
        return backup.main(argv)
    cli = backup.Parser(prog="docker-restore", allow_abbrev=False)
    cli.add_argument("manifest")
    cli.add_argument("destination", nargs="?")
    cli.add_argument("--local", action="store_true")
    cli.add_argument("--map", action="append", default=[])
    cli.add_argument("--dry-run", action="store_true")
    cli.add_argument("--verify", action="store_true")
    cli.add_argument("--allow-metadata-loss", action="store_true")
    cli.add_argument("--offline", action="store_true")
    cli.add_argument("--no-images", action="store_true")
    cli.add_argument("--replace-tags", action="store_true")
    cli.add_argument("-y","--yes", action="store_true")
    args = cli.parse_args(argv)
    if args.no_images and args.replace_tags:
        raise ValueError("--replace-tags requires image recovery.")
    require(not os.geteuid(), "Run on the recovery host as root.")
    with repo.lock("restore"):
        return restore(args)


if __name__ == "__main__":
    run.signals()
    try:
        sys.exit(main(sys.argv[1:]))
    except (Exception, run.Interrupted) as exc:
        sys.exit(status.failure("docker-restore", exc))
