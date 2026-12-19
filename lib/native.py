"""Bounded calls to the local Docker CLI. Never forward native output directly."""
# SPDX-License-Identifier: 0BSD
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
    with tempfile.TemporaryDirectory() as home, selectors.DefaultSelector() as poll:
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
        if network:
            raise Failure("inventory", "Cannot inspect all containers on the local Docker socket.")
        if b"required variable" in errors or b"env file" in errors or b"required value" in errors:
            unavailable("Required deployment inputs are missing. Review the selected environment file.")
        if b"validating " in errors or b"invalid compose project" in errors:
            raise Failure("invalid", "Compose rejected the selected project. Check schema and references.", "invalid")
        raise Failure("compose", "Cannot render Compose. Check CLI, plugin, namespace support and local inputs.")
    return bytes(output), bytes(errors)


def inventory():
    ids = run(["container", "ls", "--all", "--no-trunc", "--format", "{{.ID}}"], network=True)[0].splitlines()
    if len(ids) > 4096 or any(not re.fullmatch(rb"[0-9a-f]{64}", i) for i in ids):
        raise Failure("inventory", "Unexpected or oversized local container inventory.")
    if not ids:
        return []
    rows = json.loads(run(["container", "inspect", *sorted(ids)], network=True)[0])
    if (not isinstance(rows, list) or len(rows) != len(ids) or
            {row["Id"].encode() for row in rows} != set(ids)):
        raise Failure("inventory", "Container inventory changed during inspection.")
    return rows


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


def references(node, root, inputs):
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
                    if not path.is_relative_to(root) or ".." in path.parts or path.resolve() != path:
                        unavailable("Service environment file must be a reviewed local path.")
                    for directory in path.relative_to(root).parents:
                        if not trusted(root/directory, directory=True):
                            unavailable("Check service environment directory permissions.")
                    inputs[path] = read_local(path, optional=True)
            references(v, root, inputs)
    else:
        for child in node.children:
            references(child, root, inputs)


def resolve(reviews, args):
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
        references(review.root, base, inputs)
        command.extend(["--file", str(path)])
        sources.append(review.raw.decode("utf-8-sig"))
    env = Path(args.env_file).absolute() if args.env_file else base/".env"
    if env.resolve() != env:
        unavailable("Review the selected environment file path.")
    inputs[env] = read_local(env, optional=not args.env_file)
    if inputs[env] and re.search(rb"(?m)^\s*(?:export\s+)?(?:DOCKER_|COMPOSE_(?!PROJECT_NAME\b|PROFILES\b))", inputs[env]):
        unavailable("Review Docker or Compose control settings in the environment file.")
    command += ["--env-file", str(env) if inputs[env] is not None else "/dev/null"]

    def render(profiles, variables=None, *, definitions=False):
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
        return model, b"variable is not set" in err

    full, missing = render(["*"], definitions=True)
    for service in full["services"].values():
        for entry in service.get("env_file", []):
            candidate = entry if isinstance(entry, str) else entry["path"]
            if base/candidate not in inputs:
                unavailable("Review the resolved service environment path.")
    try:
        active, _ = render(args.profile) if args.profile or any(
            s.get("profiles") or s.get("env_file") for s in full["services"].values()) else (full, missing)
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
               if re.fullmatch(r"(?:[A-Z0-9]+_)*(TAG|VERSION|PORT|PUID|PGID|TZ)|COMPOSE_PROJECT_NAME|COMPOSE_PROFILES", k)
               and not k.startswith(("DOCKER_", "LD_", "PYTHON", "BASH", "GIT_"))
               and not re.search("TOKEN|PASS|SECRET|KEY|AUTH", k)
               and re.fullmatch("[A-Za-z0-9_.,+-]{1,128}", os.environ[k])}
    notices = []
    if allowed and active is not None:
        try:
            if render(args.profile, allowed)[0] != active:
                notices.append(("ambient", "Shell inputs change the selected model. Reconcile deployment values."))
        except Failure:
            notices.append(("ambient", "Review conflicting shell settings before running Compose."))
    if candidates - allowed.keys():
        notices.append(("ambient-unknown", "Other referenced shell inputs were excluded. Their effect is unknown."))
    if missing:
        notices.append(("unset", "Compose substituted an empty value. Check local deployment inputs."))
    try:
        example = read_local(base/".env.example", optional=True)
        if example is not None:
            example = example.decode()
    except (Failure, OSError, UnicodeError):
        notices.append(("template-unused", "Could not safely inspect .env.example. Review it locally."))
        example = None
    required = set(re.findall(r"(?<!\$)\$\{(\w+):?\?", source))
    if required and example is None:
        notices.append(("template", "Document required deployment inputs in a safe .env.example."))
    if example is not None:
        documented = set(re.findall(r"(?m)^(?:export +)?([A-Za-z_]\w*)=", example))
        if required - documented:
            notices.append(("template-missing", "Document missing required variables in .env.example."))
        if documented - names and not any(s.get("env_file") for s in full["services"].values()):
            notices.append(("template-unused", "Review template entries without visible source references."))
    if any(read_local(path, optional=True) != original for path, original in inputs.items()):
        unavailable("A selected input changed during inspection. Retry with stable files.")
    return full, active, notices, inputs[env] is not None
