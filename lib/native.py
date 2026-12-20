# File:        lib/native.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Bounded calls to the local Docker CLI.
# SPDX-License-Identifier: 0BSD
"""Bounded calls to the local Docker CLI. Never forward native output directly."""
import hashlib
import sys
import json
import os
from pathlib import Path
import re
import selectors
import signal
import stat
import subprocess
import tempfile
import time


BASES = ("compose.yaml", "compose.yml", "docker-compose.yaml", "docker-compose.yml")
OVERRIDES = ("compose.override.yaml", "compose.override.yml", "docker-compose.override.yaml",
             "docker-compose.override.yml")
# Compose reads its own control settings even in a clean process environment.
CONTROLS = set("""
DOCKER_HOST DOCKER_CONTEXT DOCKER_CONFIG DOCKER_API_VERSION DOCKER_CERT_PATH DOCKER_TLS
DOCKER_TLS_VERIFY DOCKER_CONTENT_TRUST DOCKER_CLI_PLUGIN_EXTRA_DIRS DOCKER_DEFAULT_PLATFORM
DOCKER_AUTH_CONFIG DOCKER_CUSTOM_HEADERS DOCKER_CLI_EXPERIMENTAL DOCKER_BUILDKIT
COMPOSE_FILE COMPOSE_PATH_SEPARATOR COMPOSE_ENV_FILES COMPOSE_DISABLE_ENV_FILE COMPOSE_CONVERT_WINDOWS_PATHS
COMPOSE_IGNORE_ORPHANS COMPOSE_REMOVE_ORPHANS COMPOSE_PARALLEL_LIMIT COMPOSE_ANSI COMPOSE_PROGRESS
COMPOSE_STATUS_STDOUT COMPOSE_MENU COMPOSE_EXPERIMENTAL COMPOSE_COMPATIBILITY COMPOSE_BAKE
COMPOSE_DOCKER_CLI_BUILD COMPOSE_INTERACTIVE_NO_CLI COMPOSE_PROFILES_FILE
LD_PRELOAD LD_LIBRARY_PATH BASH_ENV ENV PYTHONPATH PATH HOME
""".split())


def conventional(root, names):
    found = []
    for name in names:
        try:
            (root/name).lstat()
            found.append(root/name)
        except FileNotFoundError:
            continue
    return found


def operational_files(root):
    bases, overrides = conventional(root, BASES), conventional(root, OVERRIDES)
    if bases != [root/"compose.yaml"] or len(overrides) > 1:
        unavailable("Use one compose.yaml and at most one conventional override.")
    return bases + overrides


class Failure(Exception):
    def __init__(self, check, message, result="failed"):
        super().__init__(message)
        self.check, self.result = check, result


def unavailable(message):
    raise Failure("inputs", message, "unknown")


def run(args, *, cwd="/", network=False, variables=None):
    """Keep stdout and stderr private. Bound wall time and both streams."""
    isolation = ["/usr/bin/unshare"]
    if os.geteuid() != 0:
        isolation += ["--user", "--map-root-user"]
    isolation += ["--net", "--"]
    cmd = ["/usr/bin/docker", "--host", "unix:///var/run/docker.sock" if network else "unix:///dev/null"]
    if not network:
        cmd = isolation + cmd
    with tempfile.TemporaryDirectory(dir="/tmp") as home, selectors.DefaultSelector() as poll:
        env = dict(HOME=home, PATH="/usr/bin:/bin", LC_ALL="C", DOCKER_CONFIG=home)
        env.update(variables or {})
        with subprocess.Popen(cmd + args, cwd=cwd, env=env, start_new_session=True,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as proc:
            output = bytearray()
            errors = bytearray()
            poll.register(proc.stdout, selectors.EVENT_READ, (output, 8 << 20))
            poll.register(proc.stderr, selectors.EVENT_READ, (errors, 65536))
            deadline = time.monotonic() + 30
            try:
                while poll.get_map():
                    if time.monotonic() >= deadline:
                        raise Failure("timeout", "Docker inspection timed out.")
                    for key, _ in poll.select(0.5):
                        chunk = os.read(key.fd, 65536)
                        buf, limit = key.data
                        buf.extend(chunk)
                        if len(buf) > limit:
                            raise Failure("limit", "Docker inspection exceeded its output limit.")
                        if not chunk:
                            poll.unregister(key.fd)
                proc.wait(timeout=max(0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                raise Failure("timeout", "Docker inspection timed out.") from None
            finally:
                if proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGKILL)
    if proc.returncode:
        # A missing image makes the whole batch exit 1, but the CLI still
        # returns JSON for found IDs. Only accept exact matches in attach_images.
        if network and args[:2] == ["image", "inspect"] and proc.returncode == 1:
            return bytes(output), bytes(errors)
        if network:
            raise Failure("inventory", "Cannot inspect all containers on the local Docker socket.")
        if b"env file" in errors and b"required variable" not in errors and b"required value" not in errors:
            unavailable("Review the required service environment file and its permissions.")
        if b"required variable" in errors or b"required value" in errors:
            unavailable("Required deployment inputs are missing. Review the selected environment file.")
        if b"validating " in errors or b"invalid compose project" in errors:
            raise Failure("invalid", "Compose rejected the selected project. Check schema and references.", "invalid")
        raise Failure("compose", "Cannot render Compose. Check CLI, plugin, namespace support and local inputs.")
    return bytes(output), bytes(errors)


def inventory(project=None):
    filters = ["--filter", "label=com.docker.compose.project=" + project] if project else []
    ids = run(["container", "ls", "--all", "--no-trunc", *filters, "--format", "{{.ID}}"],
              network=True)[0].splitlines()
    if len(ids) > 4096 or any(not re.fullmatch(rb"[0-9a-f]{64}", i) for i in ids):
        raise Failure("inventory", "Unexpected or oversized local container inventory.")
    if not ids:
        return []
    rows = json.loads(run(["container", "inspect", *sorted(ids)], network=True)[0])
    if (not isinstance(rows, list) or len(rows) != len(ids) or
            {row["Id"].encode() for row in rows} != set(ids)):
        raise Failure("inventory", "Container inventory changed during inspection.")
    attach_images(rows)
    return rows


def attach_images(rows):
    # Image defaults are supplemental evidence. Only local immutable IDs, never pull.
    ids = sorted({r["Image"] for r in rows if re.fullmatch("sha256:[a-f0-9]{64}", r.get("Image", ""))})
    if not ids:
        return
    try:
        images = json.loads(run(["image", "inspect", *ids], network=True)[0])
        configs = {i["Id"]: i["Config"] for i in images if isinstance(i, dict) and isinstance(i.get("Config"), dict)}
        for row in rows:
            if row.get("Image") in configs:
                row["ImageConfig"] = configs[row["Image"]]
    except (Failure, OSError, ValueError, TypeError, KeyError):
        return


def trusted(path, *, directory=False):
    info = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    return (kind(info.st_mode) and info.st_uid == os.geteuid() and not info.st_mode & 0o022
            and (directory or info.st_size <= 2 << 20))


def read_local(path, optional=False):
    try:
        if not trusted(path):
            unavailable("Check ownership, type, size and permissions of local Compose inputs.")
        return path.read_bytes()
    except FileNotFoundError:
        if optional:
            return None
        unavailable("A selected input is missing. Check deployment configuration.")


def references(node, root, inputs, destination):
    """Decline unsupported file loads before invoking Compose, including under merges."""
    if node.mapping:
        for k, v in node.pairs():
            if k.opaque or k.value in ("include", "extends", "provider", "label_file"):
                unavailable("Review unsupported composition or external input before resolution.")
            if k.value == "env_file":
                for entry in ([v] if v.mapping or v.value is not None else v.children or [v]):
                    item = entry.fields().get("path") if entry.mapping else entry
                    if not item or not item.value or "$" in item.value or item.opaque:
                        unavailable("Cannot verify a dynamic service environment path.")
                    path = root/item.value
                    if destination and path.is_relative_to(destination):
                        path = root/path.relative_to(destination)
                    if not path.is_relative_to(root) or ".." in path.parts or path.resolve() != path:
                        unavailable("Service environment file must be a reviewed local path.")
                    for directory in path.relative_to(root).parents:
                        if not trusted(root/directory, directory=True):
                            unavailable("Check service environment directory permissions.")
                    inputs[path] = read_local(path, optional=True)
            references(v, root, inputs, destination)
    else:
        for child in node.children:
            references(child, root, inputs, destination)


def selected_environment(base, args, inputs):
    env = Path(args.env_file).absolute() if args.env_file else base/".env"
    if env.resolve() != env:
        unavailable("Review the selected environment file path.")
    inputs[env] = read_local(env, optional=not args.env_file)
    if inputs[env]:
        keys = re.findall(r"""(?m)^\s*(?:export\s+)?["']?([\w.]+)["']?\s*(?:[=:]|$)""",
                          inputs[env].decode("utf-8-sig"))
        if CONTROLS.intersection(keys):
            unavailable("Remove Docker, Compose or process control settings from the environment file.")
    return env


def prepare(reviews, args, destination=None):
    base = Path(args.file).parent
    if not trusted(base, directory=True) or base.resolve() != base:
        unavailable("Check the stack directory owner, permissions and symbolic links.")
    inputs = {}
    sources = []
    command = ["compose", "--project-directory", str(base)]
    for review in reviews:
        path = Path(review.args.file)
        if not review.root or not review.root.mapping or path.resolve() != path:
            unavailable("Cannot identify trusted Compose mappings.")
        if read_local(path) != review.raw:
            unavailable("Compose source changed. Inspect again.")
        inputs[path] = review.raw
        references(review.root, base, inputs, destination)
        command.extend(["--file", str(path)])
        sources.append(review.raw.decode("utf-8-sig"))
    env = selected_environment(base, args, inputs)
    if any(raw and re.search(rb"(?<!\$)\$\{?(?:HOME|DOCKER_CONFIG)\b", raw) for raw in inputs.values()):
        unavailable("Use explicit deployment paths instead of private HOME or DOCKER_CONFIG interpolation.")
    command += ["--env-file", str(env) if inputs[env] is not None else "/dev/null"]
    return command, inputs, sources, env


def preview_values(base, project, env, names, files):
    """Ask Compose for selected values without evaluating the application source.

    One inert service probes presence separately from value. Each additional
    service resolves one reviewed service env_file. Keep Compose's doubled
    dollars so the preview can be parsed without interpolating them again.
    """
    if len(names) > 2048 or len(files) > 64:
        unavailable("Too many preview inputs.")
    names = sorted(names)
    probe = {}
    for i, key in enumerate(names):
        probe[f"V{i}"] = "${" + key + "-}"
        probe[f"P{i}"] = "${" + key + "+yes}"
    services = {"probe": {"image": "scratch", "environment": probe}}
    with tempfile.TemporaryDirectory(dir="/tmp") as work:
        root = Path(work)
        # Absolute private copies avoid a second lookup through untrusted links.
        (root/"variables").write_bytes(env or b"")
        for i, sources in enumerate(files.values()):
            paths = []
            for j, raw in enumerate(sources):
                path = root/f"vars{i}-{j}"
                path.write_bytes(raw)
                paths.append(str(path))
            services[f"file{i}"] = {"image": "scratch", "env_file": paths}
        model = {"services": services}
        if project:
            model["name"] = project
        path = root/"probe.yaml"
        path.write_text(json.dumps(model))
        command = ["compose", "--project-directory", str(base), "-f", str(path),
                   "--env-file", str(root/"variables")]
        result, missing = render(base, command, [])
    if missing:
        unavailable("Unresolved variables inside an environment file.")
    services = result["services"]
    values = services["probe"].get("environment", {})
    selected = {key: values[f"V{i}"] for i, key in enumerate(names) if values[f"P{i}"] == "yes"}
    expanded = {name: services[f"file{i}"].get("environment", {}) for i, name in enumerate(files)}
    return selected, expanded


def render(base, command, profiles, variables=None, *, definitions=False):
    flags = [flag for p in profiles for flag in ("--profile", p)]
    if definitions:
        options = ["--no-env-resolution"]
    else:
        options = []
    out, err = run(command + flags + ["config", *options, "--format", "json"],
                   cwd=base, variables=variables)
    model = json.loads(out)
    if not isinstance(model, dict) or not isinstance(model.get("services"), dict) or not model.get("name"):
        raise Failure("model", "Compose returned an incomplete project model.")
    # Compose JSON escapes literal dollars for replay. Filesystem consumers
    # require the actual path Docker mounts, not a replayable Compose scalar.
    for service in model["services"].values():
        for mount in service.get("volumes", []):
            for key in ("source", "target"):
                if key in mount:
                    mount[key] = mount[key].replace("$$", "$")
    return model, b"variable is not set" in err


def verify_paths(full, inputs, base, destination=None):
    for service in full["services"].values():
        for entry in service.get("env_file", []):
            candidate = base/(entry if isinstance(entry, str) else entry["path"])
            if destination and candidate.is_relative_to(destination):
                candidate = base/candidate.relative_to(destination)
            if candidate not in inputs:
                unavailable("Review the resolved service environment path.")


def expand_profiles(full, active, base, command):
    """Keep file references for storage checks and use resolved values for optional members."""
    if any(spec.get("env_file") and name not in active["services"] for name, spec in full["services"].items()):
        resolved, missing = render(base, command, ["*"])
        if missing:
            unavailable("Review service environment files in optional profiles.")
        for name, spec in full["services"].items():
            if name not in active["services"] and spec.get("env_file"):
                spec["environment"] = resolved["services"][name].get("environment", {})
                spec["_resolved_env"] = True


def resolve(reviews, args):
    base = Path(args.file).parent
    command, inputs, sources, env = prepare(reviews, args)
    full, missing = render(base, command, ["*"], definitions=True)
    verify_paths(full, inputs, base)
    try:
        active, active_missing = render(base, command, args.profile) if args.profile or any(
            s.get("profiles") or s.get("env_file") for s in full["services"].values()) else (full, missing)
        missing = missing or active_missing
        expand_profiles(full, active, base, command)
    except Failure as error:
        if error.result != "unknown":
            raise
        active = None  # Keep independent storage results. Monitor must fail closed.
    # Only compare deployment-shaped shell settings in a second isolated render.
    # Other ambient inputs are reported as candidates, never copied into the process.
    source = "\n".join(sources)
    names = set(re.findall(r"(?<!\$)\$\{?([A-Za-z_][A-Za-z_0-9]*)", source))
    candidates = (names | {"COMPOSE_PROJECT_NAME", "COMPOSE_PROFILES"}) & os.environ.keys()
    allowed = {k: os.environ[k] for k in candidates
               if re.fullmatch(r"(?:[A-Z0-9]+_)*(TAG|VERSION|PORT|PUID|PGID|TZ)|COMPOSE_PROJECT_NAME|COMPOSE_PROFILES|DOCKER_HOSTNAME", k)
               and k not in CONTROLS and not k.startswith(("LD_", "PYTHON", "BASH", "GIT_"))
               and not re.search("TOKEN|PASS|SECRET|KEY|AUTH", k)
               and re.fullmatch("[A-Za-z0-9_.,+-]{1,128}", os.environ[k])}
    notices = []
    if allowed and active is not None:
        try:
            if render(base, command, args.profile, allowed)[0] != active:
                notices.append(("ambient", "Shell inputs change the selected model. Reconcile deployment values."))
        except Failure:
            notices.append(("ambient", "Review conflicting shell settings before running Compose."))
    if candidates - allowed.keys():
        notices.append(("ambient-unknown", "Other referenced shell inputs were excluded. Their effect is unknown."))
    if missing:
        notices.append(("unset", "Compose substituted an empty value. Check local deployment inputs."))
    if any(read_local(path, optional=True) != original for path, original in inputs.items()):
        unavailable("A selected input changed during inspection. Retry with stable files.")
    return full, active, notices, inputs[env] is not None


def operation(action, base, work, destination=None):
    """Use the same source and control checks, without running any standards rules."""
    from argparse import Namespace
    import lint
    files = operational_files(base)
    reviews = []
    for path in files:
        review = lint.Review(Namespace(file=str(path)))
        review.raw = read_local(path)
        review.root = review.parse(review.raw.decode("utf-8-sig"))
        reviews.append(review)
    command, inputs, _, _ = prepare(reviews, Namespace(file=files[0], env_file=None), destination)
    if action == "images":
        out, err = run(command + ["--profile", "*", "config", "--no-env-resolution", "--images"], cwd=base)
        if err or not out.strip():
            unavailable("Cannot protect every image. Check Compose warnings.")
        sys.stdout.buffer.write(out)
        return
    # Fingerprint logical input names and bytes across prompts, shutdown and staging.
    digest = hashlib.sha256()
    for path, raw in sorted(inputs.items()):
        digest.update(os.fsencode(path.relative_to(base)) + b"\0")
        digest.update(hashlib.sha256(raw).digest() if raw is not None else bytes(32))
    if action in ("backup", "verify", "stage", "published", "start"):
        import config
        import localfiles
        localfiles.private_directory(base)
        for path in (base/localfiles.LOCAL, config.HOST):
            raw = localfiles.read(path)
            digest.update(hashlib.sha256(raw).digest() if raw is not None else bytes(32))
    signature = work/"inputs.sha256"
    if action in ("verify", "start", "published"):
        if signature.read_bytes() != digest.digest():
            unavailable("Compose inputs changed. Review the project and retry.")
        if action in ("verify", "start"):
            import filesystem
            current = filesystem.operational_storage(base, json.loads((work/"compose.json").read_bytes()))
            if json.dumps(current) != (work/"storage.json").read_text():
                unavailable("Declared storage identity changed. Review before resuming.")
        if action == "start":
            with tempfile.TemporaryDirectory() as home:
                env = dict(HOME=home, PATH="/usr/bin:/bin", LC_ALL="C", DOCKER_CONFIG=home)
                launch = ["/usr/bin/docker", "--host", "unix:///var/run/docker.sock", *command,
                          "up", "--pull", "never", "--no-build", "--wait", "--wait-timeout", "120"]
                subprocess.run(launch, check=True, cwd=base, env=env, stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        if action == "verify":
            return
    else:
        signature.write_bytes(digest.digest())

    full, missing = render(base, command, ["*"], definitions=True)
    verify_paths(full, inputs, base, destination)
    active, active_missing = render(base, command, [], definitions=action == "stage")
    if missing or active_missing:
        unavailable("Resolve unset deployment variables before proceeding.")
    if action == "backup":
        expand_profiles(full, active, base, command)
    if action == "monitor":
        (work/"definitions.json").write_text(json.dumps(full))
    (work/"compose.json").write_text(json.dumps(active if action == "monitor" else full))
    (work/"active.json").write_text(json.dumps(active))
    if files != operational_files(base) or any(read_local(path, True) != raw for path, raw in inputs.items()):
        unavailable("Compose inputs changed during resolution.")


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        operation(sys.argv[1], *map(Path, sys.argv[2:]))
    except Failure as error:
        sys.exit(f"docker-kit: {error}")
    except Exception:
        sys.exit("docker-kit: Cannot verify Compose inputs. Check syntax, permissions and local settings.")
