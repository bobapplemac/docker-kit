# File:        lib/backup.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Select stacks and publish one verified backup per eligible destination.
# SPDX-License-Identifier: 0BSD
import argparse
import os
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import backup_policy as policy
import backup_run as run
import backup_status as status
import config
import distribution
import native
from receiver import Refusal, require
import repository as repo
from stack_archive import Inventory


class Parser(argparse.ArgumentParser):
    def error(self, message):
        if not self.add_help:
            raise ValueError("Unsupported scheduled command.")
        self.exit(2, f"{self.prog}: Invalid arguments. See --help.\n")


POINT_ACTIONS = ("protect", "unprotect", "note", "delete")
COMMANDS = (*POINT_ACTIONS, "list", "status", "setup", "verify", "prune", "gc")


def parser(action, *, quiet=False):
    cli = Parser(prog="docker-backup" + ("" if action == "backup" else " "+action),
                 allow_abbrev=False, add_help=not quiet)
    if action == "status":
        cli.description = "Show recorded results and host schedules locally. Use docker-backup list for live inventory."
    if action in POINT_ACTIONS:
        cli.add_argument("manifest", help="One stack manifest in a configured destination")
        if action == "note":
            cli.add_argument("note", help="Public note. Pass an empty string to clear")
        if action == "delete":
            cli.add_argument("-y", "--yes", action="store_true", help="Authorize unattended deletion only")
        return cli
    if action not in ("setup", "backup"):
        cli.add_argument("-v", "--verbose", action="store_true", help="Show details and supporting evidence")
    if action != "gc":
        cli.add_argument("stack", nargs="?", help="Stack or one manifest.json" if action == "verify"
                         else "Stack name, . or explicit directory")
    if action == "backup":
        bulk = cli.add_mutually_exclusive_group()
        bulk.add_argument("--all", action="store_true", help="All enrolled stacks")
        bulk.add_argument("--tag", action="append", default=[], help="Any of these tags on enrolled stacks")
        cli.add_argument("--cold", action="store_true", help="Force cold capture")
        cli.add_argument("--protect", action="store_true", help="Protect this point from pruning")
        cli.add_argument("--note", default="", help="Public metadata. Never include credentials")
        cli.add_argument("--max-size", type=policy.size, help="Per-stack bound, e.g. 50G")
    if action == "setup":
        scope = cli.add_mutually_exclusive_group()
        scope.add_argument("--host", action="store_true")
        scope.add_argument("--cron", action="store_true")
    else:
        cli.add_argument("--target", action="append", help="Select a destination, default or all (repeatable)")
    if action in ("list", "status"):
        cli.add_argument("--json", action="store_true", help="Print the complete machine-readable report")
        if action == "list":
            cli.add_argument("--images", action="store_true")
            cli.add_argument("--all", action="store_true", help="Show points across all stacks")
            cli.add_argument("--plain", action="store_true", help="Use a static listing even on a terminal")
    elif action != "setup":
        cli.add_argument("--dry-run", action="store_true", help="Inspect without changes")
    if action == "prune":
        cli.add_argument("--gc", action="store_true", help="Also remove unreferenced image pairs")
    if action == "verify":
        cli.add_argument("--older-than", type=policy.seconds, help="Skip recent successful checks, e.g. 30d")
    return cli


def capture(stack, args, result, batch):
    for tool in ("/usr/bin/tar", "/usr/bin/nice", "/usr/bin/pigz"):
        require(Path(tool).is_file() and os.access(tool, os.X_OK),
                f"Required producer {tool} is unavailable. Check Debian packages and docker-kit doctor --repair.")
    mode = "cold" if args.cold else stack.policy["mode"]
    hot = mode == "hot"
    if hot:
        result.warn("Hot backup. Writers stay active. Application consistency is not guaranteed.")
    deployment = run.Deployment(stack, result.warn, cold=not hot)
    layout = deployment.layout
    for source in sorted(layout.excluded):
        result.warn(f"Direct external source {source!r} excluded. Verify its mount and separate coverage.")
    for path, entry in sorted(layout.records.items()):
        if entry["type"] != "contents":
            policy_ = "omitted canary" if entry.get("omitted") else entry["backup"]
            print(f"  ./{path.relative_to(stack.base)} · {policy_}")
    print(f"  {mode} · {status.count(len(deployment.running) if not hot else 0, 'container')} to stop")
    batch.preflight(layout)
    initial = Inventory(layout, collect=hot and not args.dry_run)
    limit = initial.authorize(args.max_size or policy.size(stack.policy["max_size"]),
        interactive=not args.dry_run and not args.max_size and sys.stdin.isatty(), confirm=status.confirm)
    batch.plan_images(deployment)
    batch.capacity(initial, before_images=True)
    result.data.update(mode=mode, uncompressed_size=initial.size)
    if args.dry_run:
        deployment.guard("before")
        for item in batch.viable:
            item.result.finish(0)
        print("Dry run only. No write probes, image exports or container changes.")
        return
    with batch.stage.use() as work:
        batch.capacity(initial)
        with deployment.capture(hot):
            inventory = initial
            if not hot:
                inventory = Inventory(layout)
                require(inventory.links == initial.links, "Symlink scope changed during shutdown.")
                inventory.authorize(limit)
                batch.capacity(inventory)
                deployment.guard("cold")
            changed = inventory.capture(work, stack.policy["compression"], hot)
        if changed:
            result.warn("Files changed during hot capture. Review application consistency.")
        stats = inventory.verify(work.path/"stack.tar.gz", limit, hot)
        result.data.update(uncompressed_size=stats["uncompressed_size"], size=stats["size"])
        batch.deliver_images(work, stats["size"])
        batch.publish(work, stats, inventory, deployment, mode)


def one(stack, args):
    print(f"\nBackup · {stack.base.name}", flush=True)
    attempt = status.Attempt("backup", args.dry_run, stack.base.name)
    batch = None
    try:
        batch = distribution.Distribution(stack, args, attempt)
        capture(stack, args, attempt, batch)
        code = batch.close()
        if not args.dry_run:
            attempt.data["data_preserved"] = any(item.result.data.get("data_preserved") for item in batch.targets)
            attempt.data["image_outcomes"] = {item.dest.label:item.result.data["image_coverage"]
                                              for item in batch.targets if item.result.data.get("data_preserved")}
        return attempt.finish(code, "Check destination outcomes." if code else None)
    except BaseException as exc:
        code, why = status.error(exc)
        if batch:
            group = batch.close(exc)
            if group in (0, 3):
                code = 3
        attempt.finish(code, why)
        if not isinstance(exc, Exception):
            args.failure_recorded = not (args.all or args.tag)
            raise
        status.failure(stack.base.name, exc)
        return code


def backups(root, args):
    bulk = args.all or args.tag
    if args.stack and bulk:
        raise ValueError("Choose one explicit stack, --all or a tag selection.")
    if args.note and (len(args.note) > 4096 or not args.note.isprintable()):
        raise ValueError("Use one printable note of at most 4096 characters.")
    if any(not policy.NAME.fullmatch(tag) or len(tag) > 128 for tag in args.tag):
        raise ValueError("Use lowercase kebab-case tags.")
    tags = set(args.tag)
    matches = set()
    results = []
    paths = run.discover(root) if bulk else [run.select(root, args.stack)]
    for base in paths:
        try:
            stack = run.Stack(base)
            if bulk and stack.state.ignored:
                continue
            if not args.stack and not stack.policy["enabled"]:
                if not bulk:
                    raise Refusal("Stack is not enrolled. Use docker-backup . for an explicit one-off backup.")
                continue
            selected = set(stack.policy["tags"]) & tags
            if tags and not selected:
                continue
            matches.update(selected)
        except Exception as exc:
            code = status.failure(base.name, exc)
            status.Attempt("backup", args.dry_run, base.name).finish(code, status.error(exc)[1])
            results.append(code)
            continue
        results.append(one(stack, args))
    if tags - matches:
        status.warn("No enrolled match for: " + ", ".join(sorted(tags-matches)))
        if not matches:
            if not results:
                args.start_failure = "No enrolled stacks match the requested tags."
            results.append(2)
    if not results:
        print("No enrolled stacks.")
    return status.combine(results)


def arguments(argv, *, quiet=False):
    action = argv[0] if argv[:1] and argv[0] in COMMANDS else "backup"
    cli = parser(action,quiet=quiet)
    args = cli.parse_args(argv if action == "backup" else argv[1:])
    args.action = action
    if getattr(args, "target", None) and any(not policy.NAME.fullmatch(k) for k in args.target):
        raise ValueError("Use lowercase kebab-case destination names.")
    return args


def main(argv):
    args = arguments(argv)
    action = args.action
    if action == "backup" and not (args.stack or args.tag or args.all or native.conventional(Path.cwd(), native.BASES)):
        parser(action).print_help()
        return 0
    if os.geteuid():
        raise Refusal("Run as root on the intended Docker host.")
    if action in ("backup","verify","prune","gc") and not args.dry_run:
        return status.invoke(args, execute)
    return execute(Path(config.load()["stack_root"]),args)


def execute(root, args):
    action = args.action
    if action == "status":
        return status.report(root, args)
    if action == "list":
        import backup_inventory
        return backup_inventory.main(root, args)
    if action in POINT_ACTIONS or action == "verify" and (args.stack or "").endswith(".json"):
        import backup_inventory
        return backup_inventory.manage(root, args.stack if action == "verify" else args.manifest, action,
            note=getattr(args, "note", ""), yes=getattr(args, "yes", False), verify_args=args if action == "verify" else None)
    with repo.lock(action):
        if action == "backup":
            return backups(root, args)
        if action == "setup":
            import backup_setup
            return backup_setup.main(root, args)
        import maintenance
        return maintenance.main(root, args)


if __name__ == "__main__":
    run.signals()
    try:
        sys.exit(main(sys.argv[1:]))
    except (Exception, run.Interrupted) as error:
        sys.exit(status.failure("docker-backup", error))
