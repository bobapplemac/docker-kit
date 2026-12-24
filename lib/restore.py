# File:        lib/restore.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Plan and execute one deliberate manifest-driven restoration.
# SPDX-License-Identifier: 0BSD
"""Preflight source, mappings and images. Keep partial data on failure. Never deploy."""
from datetime import datetime
import os
from pathlib import Path
import shlex
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import backup
import backup_policy as policy
import backup_run as run
import backup_status as status
import checks
import config
import disclosure
import environment
import filesystem
import lint
import native
import restore_compose
import setup
import show
import manifests as meta
import receiver as fs
from receiver import require
import repository as repo
from restore_images import Recovery
from restore_tree import Tree, external, safe_target


class Source:
    def __init__(self, address):
        self.host, self.path = repo.manifest_address(address)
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


def suggestions(args, data, path, supplied):
    """Offer two distinct strategies, never infer consent for a mixed restore."""
    base = ["docker-restore",args.manifest,str(path),"--dry-run"]
    for flag in ("offline","no_images","allow_metadata_loss","verify","verbose"):
        if getattr(args, flag, False):
            base.append("--"+flag.replace("_","-"))
    original = dict(supplied)
    for key, item in sorted(external(data).items()):
        if key not in original:
            source = item.get("target") or item.get("source")
            if not source or not policy.literal(source):
                break
            original[key] = Path(source)
    if original.keys() == external(data).keys():
        try:
            Tree(data,path,original)
        except (OSError, ValueError) as error:
            status.warn("Original locations unavailable. "+status.error(error)[1])
        else:
            print("\n  Restore to eligible external locations")
            flags = [v for key,target in sorted(original.items()) for v in ("--map",f"./{key}={target}")]
            print("    "+shlex.join(base+flags))
    print("\n  Materialize all included data inside the stack" + (" instead of the supplied mappings" if supplied else ""))
    print("    "+shlex.join(base+["--local"]))


def selection(args, data):
    original = Path(data["stack_path"])
    path = Path(args.destination).absolute() if args.destination else original
    if not args.destination:
        require(original == Path(config.load()["stack_root"])/data["stack"],
                "Recorded path is outside the configured stack identity. Supply an explicit new destination.")
    safe_target(path)
    created = datetime.fromisoformat(data["started_local"]).isoformat(sep=" ",timespec="seconds")
    print("Docker Kit · Restore\n\n  Recovery point",flush=True)
    print(f"    Stack          {data['stack']}\n    Created        {created[:-6]} UTC{created[-6:]}")
    print(f"    Mode           {data['mode'].capitalize()}\n    Protected      {'Yes' if data['protected'] else 'No'}")
    if data.get("note"):
        print(f"    Note           {data['note']}")
    if getattr(args,"verbose",False):
        print(f"    UTC            {data['started']} to {data['completed']}")
        print(f"    Origin         {data['timezone']} · Docker Kit r{data['docker_kit_revision']}")
        print(f"    Manifest       {args.manifest}\n    SHA-256        {data['archive']['sha256']}")
        print(f"    Project        {data['compose']['project']} · {', '.join(data['compose']['files'])}")
        print(f"    Profiles       {', '.join(data['compose']['profiles']) or 'Default'}")
    print(f"\n  Restoration\n    Source         {data['hostname']}:{original}")
    print(f"    Destination    {repo.SYSTEM}:{path}")
    if path != original:
        status.warn("Relocation keeps the original project, paths and environment. Review identity and data sources.")
    verification = data.get("verification") or {}
    if verification.get("reason") or verification.get("result") == "failed":
        status.warn("Previous verification failed. Check the source and reverify before use.")
    if data["mode"] == "hot":
        status.warn("Hot capture. Check application and database consistency before use.")
    if data["compose"]["drift"] is not False:
        status.warn("Configuration drift detected." if data["compose"]["drift"] else "Configuration drift evidence unavailable.")
    groups = {}
    for key,item in sorted(data["storage"].items()):
        label = {"symlink":"Links only · recover targets separately", "mountpoint":"Mountpoints · supply storage"}\
                .get(item["backup"], "Included external data" if item["type"] != "contents" else "Stack data")
        if label != "Stack data" or getattr(args,"verbose",False) or item.get("require_mount") or item.get("canary"):
            groups.setdefault(label,[]).append(
                f"{key} · {status.size(item['size'])} · {item.get('target', item.get('source',original/key))}")
        if item.get("require_mount") or item.get("canary") or item.get("omitted"):
            requirements = []
            if required := item.get("require_mount"):
                requirements.append("mount "+(key if required is True else required))
            if item.get("canary"):
                requirements.append("canary "+item["canary"])
            if item.get("omitted"):
                requirements.append("not archived")
            groups.setdefault("Verify mounts and canaries",[]).append(" · ".join([key,*requirements]))
    if data.get("excluded_binds"):
        groups["Direct external binds · not archived"] = data["excluded_binds"]
    for label,rows in groups.items():
        print(f"\n  {label}")
        for row in rows:
            print("    "+row)
    mappings = {}
    needed = external(data)
    for mapping in args.map:
        # '=' is legal in both paths. Select exactly one recorded resource.
        keys = [key for key in needed if mapping.startswith(f"./{key}=/")]
        if len(keys) != 1:
            raise ValueError("Specify one unambiguous included resource in --map ./resource=/absolute/target.")
        key, = keys
        target = mapping.removeprefix(f"./{key}=")
        if not policy.literal(target):
            raise ValueError("Specify --map ./resource=/absolute/target for each external dataset.")
        if key in mappings:
            raise ValueError("Duplicate resource mapping.")
        mappings[key] = Path(target)
    missing = needed.keys()-mappings.keys()
    if missing and not args.local:
        suggestions(args,data,path,mappings)
        raise fs.Refusal("Choose --map or explicitly use --local for all other included external data.")
    for key in sorted(needed):
        print(f"  ./{key} → {mappings.get(key, path/key)}")
        if key in mappings and needed[key]["type"] == "mountpoint":
            status.warn(f"Manually mount {mappings[key]} at {path/key} after restoration.")
    return path, mappings


def recorded_storage(tree, full):
    """Host defaults may differ after a move. Never discard the captured requirements."""
    resources = []
    for key, item in tree.data["storage"].items():
        spec = {k:item[k] for k in ("require_mount","canary") if k in item}
        if spec:
            group = "directories" if item.get("kind") == "directory" else "files"
            if item["type"] == "symlink":
                spec["symlink"] = item["target"]
            resources.append(filesystem.resource(tree.root.path,group,key,spec,full))
    return filesystem.storage_identity(resources)


def prerequisites(tree, recovery):
    """Current operational evidence only. Never authorize startup from lint, waivers or a saved report."""
    path = tree.root.path
    stack = run.Stack(path)
    require(stack.files == [path/f for f in tree.files], "Reconcile the active Compose file set.")
    full, active = stack.models()
    restore_compose.check_model(full,recovery)
    require(active.get("services") and active["name"] == full["name"]
            and stack.profiles() == tree.data["compose"]["profiles"],
            "Review active services and profiles.")
    running = {name for name,spec in tree.data["services"].items()
               if any(r["source"] == "container" and r["state"] == "running" for r in spec["replicas"])}
    require(running <= active["services"].keys(),
            "Review profiles. The current selection omits services running at capture.")
    require(active["services"].keys() <= recovery.chosen.keys(), "Review services without proven image identities.")
    for name,service in active["services"].items():
        require(all(service.get(key) == full["services"][name].get(key)
                    for key in ("image","build","platform","pull_policy")),
                f"{name} · active image selection differs from the reviewed model.")
    storage = recorded_storage(tree,full)
    rows = checks.inspect(full,path.name,path,active_model=active,phase="restore-start",
                          files=stack.files,preferences=stack.state,networkless=checks.host_profile()=="networkless")
    problems = [row["message"] for row in rows if row["status"] != "pass" and "restore" in row["required_by"]]
    require(checks.outcome(rows,{"restore-start"}) == "ready",
            " ".join(problems[:3]) or "Review unresolved restore prerequisites.")
    env = environment.Environment(stack.docs,stack.state,stack.args)
    controls = {key for key in native.CONTROLS if key.startswith(("DOCKER_", "COMPOSE_")) and os.getenv(key)}
    # The suggested command runs in the operator's shell, after cd. Include
    # indirect dotenv inputs and variables excluded from setup questions.
    for _, value in disclosure.assignments(env.raw):
        if not value.startswith("'"):
            controls.update(disclosure.references(value) & (os.environ.keys() | environment.SYSTEM))
    for text in env.texts:
        controls.update(disclosure.references(text) & environment.SYSTEM)
    for _,_,refs in env.service_texts:
        controls.update(refs & environment.SYSTEM)
    controls.update(set(env.passthrough) & environment.SYSTEM)
    require(not env.conflicts and not controls,
            "Review shell overrides before deployment: "+", ".join(sorted(controls.union(env.conflicts))))
    plan = setup.Inspection(env,setup.Progress(path),full,active)
    require(not plan.issues, "Review outstanding setup requirements with docker-kit setup --check.")
    require(not native.inventory(path.name,defaults=False), "Review existing containers in this project.")
    recovery.check_refs()
    stack.check()
    require(recorded_storage(tree,full) == storage, "Recorded storage changed during review.")


def postcheck(tree, recovery):
    data, path = tree.data, tree.root.path
    issues = []
    if recovery.args.no_images:
        issues.append("Files only. Supply and verify the intended images.")
    else:
        try:
            prerequisites(tree,recovery)
            print("  ✓ Compose, storage, setup and local image checks passed.")
        except Exception as error:
            issues.append(status.error(error)[1])
        if recovery.manual:
            issues.append("Review unobserved or historical images, profiles and builds.")
    if str(path) != data["stack_path"] or data["compose"]["project"] != path.name:
        issues.append("Review the relocated project name, paths and interpolation.")
    if tree.warnings:
        issues.append("Resolve the filesystem notices above.")
    if data.get("excluded_binds") or any(x["type"] != "contents" for x in tree.storage.values()):
        issues.append("Review external storage, links and mounts before starting.")
    if data["compose"]["drift"] is not False or data["mode"] == "hot":
        issues.append("Check the capture warnings and application consistency.")
    print("\n  Restoration complete"+(" with outstanding requirements" if issues else ""))
    print(f"    Restored {path}. No containers started.")
    print("    "+shlex.join(["cd",str(path)]))
    for name in tree.edits:
        print("    "+shlex.join(["diff","-u",str(name)+".original",str(name)]))
    if issues:
        for issue in issues:
            print("    ! "+status.safe(issue))
        print("    Review docker-kit lint and docker-kit setup --check before deployment.")
        return
    options = ["docker","compose"]
    if len(tree.files)>1 or tree.files[0].name != "compose.yaml":
        for name in tree.files:
            options.extend(["-f",str(name)])
    for profile in data["compose"]["profiles"]:
        options.extend(["--profile",profile])
    print("    "+shlex.join([*options,"up","-d","--pull","never","--no-build"]))


def incomplete(tree, recovery):
    print("\n  Restoration incomplete",file=sys.stderr)
    for reason in recovery.blockers:
        status.warn(reason)
    for target in tree.targets.values():
        status.warn(f"Review {target.path}")
    for item in recovery.changed:
        status.warn("Check "+item)
    if tree.published:
        status.warn("Deployment files are visible. Verify durability and storage before use.")
    else:
        status.warn(f"Do not deploy. Review {tree.root.path/run.MARKER} and the .incomplete inputs.")
        status.warn("Match each service to its recorded image ID and verify storage and Compose manually. "
                    "Retry only at clean new paths.")
        if recovery.pins or recovery.blockers:
            for service,record in tree.data["services"].items():
                ids = sorted({r["image_id"] for r in record["replicas"]})
                if ids:
                    status.warn(f"{service} · {', '.join(ids)}")


def protect(tree, recovery):
    """An interrupted recovery may be outside the stack root. Protect exact IDs before loading."""
    if recovery.args.no_images or not tree.data["images"]:
        return
    path = str(tree.root.path)
    receipt = repo.STATE/"pending"/(repo.key(path)+".json")
    evidence = dict(path=path,images=sorted(tree.data["images"]),manifest=tree.marker["manifest_sha256"])
    with fs.folder(receipt.parent,secure=True,create=True) as (fd,_):
        fs.write(fd,receipt.name,evidence,guard=tree.root.check)
    return receipt,evidence


def release(pending):
    if pending:
        receipt,evidence = pending
        with fs.folder(receipt.parent,secure=True) as (fd,_):
            require(fs.metadata(fd,receipt.name)["data"] == evidence, "Image hold changed. Inspect pending recovery.")
            os.unlink(receipt.name,dir_fd=fd)
            os.fsync(fd)


def discoverable(tree):
    path = tree.root.path
    try:
        return (path.parent == Path(config.load()["stack_root"])
                and native.operational_files(path) == [path/f for f in tree.files])
    except (OSError,ValueError,native.Failure):
        return False


def restore(args):
    source = Source(args.manifest)
    path, mappings = selection(args, source.data)
    tree = Tree(source.data, path, mappings, allow_loss=args.allow_metadata_loss)
    recovery = Recovery(source.data, source.host, source.library, args)
    full = not args.dry_run or args.verify or bool(recovery.pins)
    if full:
        with source.stream() as stream:
            held = tree.inspect(stream)
        if not recovery.blockers:
            try:
                tree.edits = restore_compose.plan(tree,recovery.pins)
            except (show.Invalid, lint.Limit, ValueError, RecursionError):
                recovery.blockers.append("Cannot pin exact images safely. Review service definitions, "
                                         "aliases and existing .original files.")
    recovery.display()
    restore_compose.preview(tree)
    extra = recovery.space()
    tree.capacity(extra)
    print("\n  Verification")
    if full:
        print("    ✓ Stack archive integrity\n    ✓ Archive extraction paths")
    else:
        print("    ○ Metadata preview. Use --verify to check archive bytes and extraction paths.")
    print("    ✓ Destination storage\n    ✓ Available capacity")
    if recovery.verified:
        print(f"    ✓ Verified {status.count(len(recovery.verified),'image archive')} in advance")
    elif recovery.paths.keys() - recovery.local:
        print("    ○ Image archives needed for loading will be verified during recovery.")
    elif recovery.local:
        print("    ✓ Exact local images available. Unused library payloads not checked.")
    for reason in recovery.blockers:
        status.warn(reason+" Deployment inputs will stay withheld.")
    print("\n  Containers will not be started automatically.", flush=True)
    if args.dry_run:
        print("  Dry run · no files, images or tags changed.")
        return 5 if recovery.blockers else 0
    require(args.yes or status.confirm("Proceed with restoration?"),
            "Restoration cancelled. Noninteractive restore requires --yes.")
    current = Source(args.manifest)
    require(current.token == source.token and current.stamp == source.stamp,
            "Recovery inputs changed since preflight.")
    fresh = Tree(source.data, path, mappings, allow_loss=args.allow_metadata_loss)
    for key, target in fresh.targets.items():
        require(target.before["identity"] == tree.targets[key].before["identity"] and
                target.new == tree.targets[key].new, "Destination storage changed since preflight.")
    fresh.edits = tree.edits
    current_space = recovery.space()
    require(current_space == extra, "Docker storage changed since preflight. Inspect and retry.")
    fresh.capacity(current_space,show=False)
    recovery.unchanged()
    pending = None
    try:
        with tree.reserve(held,source.token):
            with source.stream() as stream:
                require(tree.inspect(stream, write=True) == held, "Deployment file set changed.")
            tree.check()
            pending = protect(tree,recovery)
            recovery.apply()
            if recovery.chosen and not recovery.blockers:
                try:
                    restore_compose.validate(tree,recovery)
                except (OSError,ValueError,show.Invalid,lint.Limit,native.Failure,RecursionError) as error:
                    recovery.blockers.append("Cannot verify recovered Compose image selection. "+status.error(error)[1])
            tree.finish(held,publish=not recovery.blockers)
            if recovery.blockers:
                incomplete(tree,recovery)
                if pending:
                    status.warn(f"Image hold retained. Review {pending[0]} after reconciliation.")
                return 5
            if pending and not discoverable(tree):
                status.warn(f"Stack outside normal cleanup discovery. Review image hold {pending[0]} after deployment.")
            else:
                release(pending)
    except BaseException:
        if tree.started:
            incomplete(tree,recovery)
            if pending:
                status.warn(f"Check image hold {pending[0]} after reconciliation.")
        raise
    postcheck(tree,recovery)
    return 0


def main(argv):
    if argv[:1] == ["list"]:
        raise ValueError("Use docker-backup list to browse recovery points.")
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
    cli.add_argument("-v","--verbose", action="store_true")
    cli.add_argument("-y","--yes", action="store_true")
    args = cli.parse_args(argv)
    require(not os.geteuid(), "Run on the recovery host as root.")
    with repo.lock("restore"):
        return restore(args)


if __name__ == "__main__":
    run.signals()
    try:
        sys.exit(main(sys.argv[1:]))
    except (Exception, run.Interrupted) as exc:
        sys.exit(status.failure("docker-restore", exc))
