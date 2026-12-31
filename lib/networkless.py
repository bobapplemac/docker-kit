# File:        lib/networkless.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Docker authorization and startup checks for a clean networkless Engine.
# SPDX-License-Identifier: 0BSD
"""Standalone after toolkit removal. Never call Docker from an authorization callback."""
import base64
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import re
import socket
import socketserver
import stat
import subprocess
import sys
import threading
import tomllib
from urllib.parse import parse_qs, unquote


NAME = "docker-kit-networkless"
SOCKET = Path("/run/docker/plugins") / (NAME + ".sock")
PROGRAM = Path("/usr/local/libexec") / (NAME + ".py")
STATE = Path("/var/lib") / NAME
RECORD = STATE / "installation.json"
PENDING = STATE / "pending.json"
SUMS = STATE / "SHA256SUMS"
SYSTEM = Path("/etc/systemd/system")
SERVICE = SYSTEM / (NAME + ".service")
LISTENER = SYSTEM / (NAME + ".socket")
INTEGRITY = SYSTEM / "docker.service.d/10-docker-kit-integrity.conf"
HOOK = SYSTEM / "docker.service.d/20-docker-kit-networkless.conf"
ASSETS = (PROGRAM, SERVICE, LISTENER, INTEGRITY, HOOK)
VERIFY = f"/usr/bin/sha256sum --status --strict -c {SUMS}"
CHECK = f"/usr/bin/python3 -IB {PROGRAM} --preflight"
RELOAD = "/bin/kill -s HUP $MAINPID"
DAEMON = Path("/etc/docker/daemon.json")
ROOTS = (Path("/var/lib/docker"), Path("/var/lib/containerd"))
RESTRICTED = {"bridge": "none", "iptables": False, "ip6tables": False,
              "ip-forward": False, "ip-masq": False, "userland-proxy": False}
POLICY = {**RESTRICTED, "authorization-plugins": [NAME]}
PROBE = "Networkless probe reached authorization."
CHOOSE = " Specify --network host or --network none (Compose: network_mode: host or none)."
UNKNOWN = "Operation not supported on a networkless Engine."
MALFORMED = "Cannot verify networkless policy. Use a standard Docker request with explicit networking."
LIFECYCLE = re.compile(r"/containers/[^/]+/(start|stop|restart|kill|update|rename|pause|unpause|exec|attach|resize|wait)")
ORDINARY = re.compile(r"/(images/.+/(push|tag)|exec/[^/]+/(start|resize)|networks/[^/]+/disconnect)")
POSTS = {"/auth", "/commit", "/containers/prune", "/volumes/create", "/volumes/prune",
         "/images/create", "/images/load", "/images/prune", "/networks/prune", "/build/prune",
         "/build/cancel", "/grpc", "/session"}  # BuildKit transports, not per-step decisions.


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON property.")
    return obj


def invalid(_):
    raise ValueError("Invalid JSON constant.")


def decode(data):
    return json.loads(data, object_pairs_hook=unique, parse_constant=invalid)


def field(obj, name):
    # The Engine's JSON decoder also accepts case-insensitive field names.
    if not isinstance(obj, dict) or any(k != name and k.casefold() == name.casefold() for k in obj):
        raise ValueError
    return obj.get(name)


def media_type(headers):
    return field(headers, "Content-Type").partition(";")[0].strip().lower()


def creation(request):
    if media_type(request["RequestHeaders"]) != "application/json":
        return MALFORMED
    body = base64.b64decode(request["RequestBody"], validate=True)
    spec = decode(body.decode())
    host = field(spec, "HostConfig")
    if host is None or field(host, "NetworkMode") not in ("host", "none"):
        return "Implicit or managed Docker networking is disabled." + CHOOSE
    net = field(spec, "NetworkingConfig")
    endpoints = field(net, "EndpointsConfig") if net is not None else None
    if endpoints not in (None, {}) or field(host, "Links") not in (None, []):
        return "Network attachments and links are disabled." + CHOOSE
    publish = field(host, "PublishAllPorts")
    if field(host, "PortBindings") not in (None, {}) or (publish is not None and publish is not False):
        return "Networkless Docker cannot publish ports. Remove ports, -p or -P."
    return ""


def decision(request):
    """Return a fixed denial or the empty string. Only identified mutations are allowed."""
    method = request["RequestMethod"]
    raw, _, query = request["RequestUri"].partition("?")
    path = re.sub(r"^/v[0-9]+\.[0-9]+(?=/)", "", unquote(raw, errors="strict"))
    if method == "GET" and path == "/networks/":  # Also registered with a trailing slash.
        return ""
    if (not path.startswith("/") or not path.isprintable() or any(c in path for c in ("%", "\\", "#", "?"))
            or any(part in ("", ".", "..") for part in path.split("/")[1:])):
        return MALFORMED
    headers = request.get("RequestHeaders", {})
    if method in ("HEAD", "GET"):
        if method == "GET" and path == "/version" and headers.get("X-Networkless-Probe") == "1":
            return PROBE
        return ""
    if method == "POST":
        if path == "/containers/create":
            return creation(request)
        if path == "/networks/create":
            return "Network creation is disabled by the networkless profile." + CHOOSE
        if path.startswith("/networks/") and path.endswith("/connect"):
            return "Network attachment is disabled." + CHOOSE
        if path.startswith(("/swarm/", "/services/", "/nodes/")):
            return "Swarm changes are disabled by the networkless profile."
        if path == "/build":
            opts = parse_qs(query, keep_blank_values=True, max_num_fields=128)
            if (media_type(headers) not in ("application/x-tar", "application/tar")
                    or opts.get("networkmode") not in (["host"], ["none"])):
                return "Use a tar build with --network host or --network none, or integrated BuildKit."
            return ""
        lifecycle = LIFECYCLE.fullmatch(path)
        if lifecycle:
            if lifecycle[1] == "start" and query:
                return "Use an ordinary container start without checkpoint imports."
            return ""
        if path in POSTS or ORDINARY.fullmatch(path):
            return ""
    if method == "DELETE" and re.fullmatch(r"/(images/.+|(containers|networks|volumes)/[^/]+)", path):
        return ""
    if method == "PUT" and re.fullmatch(r"/containers/[^/]+/archive", path):
        return ""
    return UNKNOWN


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # Request data can contain credentials.

    def do_POST(self):
        error = MALFORMED
        try:
            size = int(self.headers["Content-Length"])
            if size < 0 or self.headers.get("Transfer-Encoding"):
                raise ValueError
            if self.path == "/AuthZPlugin.AuthZRes":
                # The operation already happened. Drain without decoding or vetoing it.
                while size:
                    part = self.rfile.read(min(65536, size))
                    if not part:
                        raise ValueError
                    size -= len(part)
                return self.reply({"Allow": True})
            if size > 8 * 1024 * 1024:
                raise ValueError
            data = self.rfile.read(size)
            if len(data) != size:
                raise ValueError
            if self.path == "/Plugin.Activate":
                return self.reply({"Implements": ["authz"]})
            if self.path == "/AuthZPlugin.AuthZReq":
                error = decision(decode(data))
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            pass
        self.reply({"Allow": not error, "Msg": error})

    def reply(self, result):
        data = json.dumps(result).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/vnd.docker.plugins.v1.2+json")
        self.send_header("X-Networkless-Program", self.server.digest)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    slots = threading.BoundedSemaphore(16)
    daemon_threads = True
    block_on_close = False

    def process_request(self, request, client_address):
        request.settimeout(8)
        self.slots.acquire()
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        print("Networkless authorization transport error.", flush=True)


def serve():
    if os.getenv("LISTEN_PID") != str(os.getpid()) or os.getenv("LISTEN_FDS") != "1":
        raise SystemExit("Expected one socket from systemd.")
    with Server(None, Handler, bind_and_activate=False) as server:
        server.digest = checksum(Path(__file__).read_bytes())
        server.socket.close()
        server.socket = socket.socket(fileno=3)
        if server.socket.family != socket.AF_UNIX or not server.socket.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN):
            raise SystemExit("Expected a listening Unix socket.")
        server.serve_forever()


# Invoked by root on the host only, never from a plugin request.
class Review(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise Review(message)


def regular(path, mode=None):
    for parent in reversed(path.parents):
        info = parent.lstat()
        require(stat.S_ISDIR(info.st_mode) and not info.st_uid and not info.st_mode & 0o022,
                f"Check permissions on {parent}.")
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and not info.st_uid and info.st_nlink == 1
            and not info.st_mode & 0o7022 and info.st_size <= 1 << 20
            and (mode is None or stat.S_IMODE(info.st_mode) == mode),
            f"Review ownership, mode and links on {path}.")
    return path.read_bytes()


def mount_id(path):
    # A bind mount can share the parent's device. Read the kernel mount ID.
    fd = os.open(path, os.O_PATH | os.O_NOFOLLOW | os.O_DIRECTORY)
    try:
        for line in Path(f"/proc/self/fdinfo/{fd}").read_text().splitlines():
            if line.startswith("mnt_id:"):
                return int(line.split()[1])
    finally:
        os.close(fd)
    raise Review("Cannot inspect Docker metadata storage.")


def roots():
    # Device numbers can change across reboot. Compare the local filesystem ID
    # and root directory identity, never a container's changing contents.
    result = {}
    for path in ROOTS:
        info = path.lstat()
        fsid = os.statvfs(path).f_fsid
        require(stat.S_ISDIR(info.st_mode) and not info.st_uid and not info.st_mode & 0o022 and fsid,
                f"Cannot confirm storage at {path}.")
        result[str(path)] = [fsid, info.st_ino]
    # Inspect only daemon metadata boundaries. Workload bind mounts and active
    # snapshotter filesystems are expected elsewhere under these roots.
    origin = mount_id(ROOTS[0])
    for name in ("containers", "network", "network/files", "swarm", "plugins"):
        path = ROOTS[0]/name
        try:
            require(mount_id(path) == origin, f"Unexpected mount at {path}. Review restored Engine state.")
        except FileNotFoundError:
            pass
    require(not os.path.lexists(ROOTS[0]/"swarm/docker-state.json"), "Review unexpected Swarm state.")
    return result


def checksum(data):
    return hashlib.sha256(data).hexdigest()


def sums(raw):
    record = decode(raw)
    require(record["roots"] == roots(), "Docker or containerd root changed. Verify mounts before recovery.")
    files = record["files"]
    require(set(files) == set(map(str, ASSETS)) and all(re.fullmatch("[a-f0-9]{64}", v) for v in files.values())
            and re.fullmatch("r[1-9][0-9]*", record["revision"]), "Review the networkless installation record.")
    return "".join(f"{files[str(p)]}  {p}\n" for p in ASSETS).encode() + f"{checksum(raw)}  {RECORD}\n".encode()


def installed(*, publishing=False):
    require(publishing or not os.path.lexists(PENDING),
            "Networkless maintenance interrupted. Run the bootstrap with --repair-networkless.")
    raw = regular(RECORD, 0o644)
    require(regular(SUMS, 0o644) == sums(raw), "Verify networkless checksums and installation records.")
    record = json.loads(raw)
    for path in ASSETS:
        require(checksum(regular(path, 0o644)) == record["files"][str(path)],
                f"Networkless component changed at {path}. Review and repair before activation.")
    return record


def daemon_settings(config):
    require(isinstance(config, dict) and all(type(config.get(k)) is type(v) and config[k] == v
            for k, v in POLICY.items()), "Keep the networkless settings and authorization plugin in daemon.json.")
    features = config.get("features", {})
    require(isinstance(features, dict) and not features.get("embedded-containerd")
            and not features.get("containerd-migration") and "containerd-snapshotter" not in features
            and all(k.isascii() and k == k.lower() for k in config)
            and config.get("firewall-backend", "iptables") == "iptables"
            and config.get("data-root", str(ROOTS[0])) == str(ROOTS[0])
            and not set(config).intersection(("bip", "bip6", "fixed-cidr", "fixed-cidr-v6", "ipv6", "hosts",
                                              "exec-root", "userns-remap", "containerd", "containerd-namespace",
                                              "containerd-plugins-namespace", "storage-driver", "storage-opts")),
            "Review conflicting Docker networking, storage or startup settings.")


def systemd(unit, *keys):
    result = subprocess.check_output(["/usr/bin/systemctl", "show", unit, "-p", ",".join(keys)],
                                     timeout=5, stderr=subprocess.DEVNULL).decode()
    values = {}
    for line in result.splitlines():
        key, value = line.split("=", 1)
        values[key] = values.get(key, "") + value
    return values


def reserved():
    require("docker0" not in os.listdir("/sys/class/net"), "An existing docker0 requires administrator review.")
    for folder in ("/etc/docker/plugins", "/usr/lib/docker/plugins"):
        require(not any(os.path.lexists(Path(folder)/(NAME+ext)) for ext in (".spec", ".json")),
                "Review competing networkless plugin registrations.")


def supervision(first=False):
    """Validate before starting or restarting the worker, even with Docker stopped."""
    hosts = {"docker.service", "docker.socket", "containerd.service"}
    workers = {LISTENER.name, SERVICE.name}
    coupled = ("Requires", "Requisite", "Conflicts", "PartOf", "BindsTo", "StopPropagatedFrom")
    for unit in sorted(hosts | workers):
        data = systemd(unit, *coupled, "Wants", "After", "Listen", "Triggers", "DropInPaths", "FragmentPath",
                       "NeedDaemonReload", "ExecStartPre", "ExecStart")
        related = set(" ".join(data.get(key, "") for key in coupled).split())
        if unit in hosts:
            require(not related.intersection(workers), f"Separate {unit} from authorization worker shutdown.")
            if unit == "docker.service" and not first:
                require(all(LISTENER.name in data[k].split() for k in ("Wants", "After")),
                        "Review Docker authorization socket startup ordering.")
            continue
        require(data["NeedDaemonReload"] == "no" and not data.get("DropInPaths")
                and data["FragmentPath"] == str(SYSTEM/unit)
                and not (related | set(data.get("Wants", "").split())).intersection(hosts),
                f"Review {unit} overrides and dependencies before recovery.")
        if unit == LISTENER.name:
            require(data["Triggers"] == SERVICE.name and data["Listen"] == f"{SOCKET} (Stream)",
                    "Unexpected authorization socket configuration.")
        else:
            require(f"argv[]={VERIFY} ; ignore_errors=no ;" in data["ExecStartPre"]
                    and f"argv[]=/usr/bin/python3 -IB {PROGRAM} ;" in data["ExecStart"],
                    "Review authorization service commands.")


def startup():
    daemon_settings(decode(regular(DAEMON)))
    reserved()
    supervision()
    config = Path("/etc/containerd/config.toml")
    if os.path.lexists(config):
        options = tomllib.loads(regular(config).decode())
        require(options.get("root", str(ROOTS[1])) == str(ROOTS[1]) and not options.get("imports")
                and options.get("state", "/run/containerd") == "/run/containerd" and not options.get("proxy_plugins")
                and not any(p.get("root_path") for p in options.get("plugins", {}).values()),
                "Review custom containerd storage before activation.")
    args = {"docker.service": ("/usr/bin/dockerd -H fd:// --containerd=/run/containerd/containerd.sock",
                               "/usr/bin/dockerd -H fd:// --containerd=/var/run/containerd/containerd.sock"),
            "containerd.service": ("/usr/bin/containerd",)}
    for unit, allowed in args.items():
        keys = ("RootDirectory", "RootImage", "BindPaths", "BindReadOnlyPaths", "TemporaryFileSystem", "EnvironmentFiles")
        data = systemd(unit, "ExecStart", "ExecStartPre", "ExecReload", "NeedDaemonReload", "FragmentPath",
                       "Environment", "PassEnvironment", *keys)
        start = data["ExecStart"]
        require(data["NeedDaemonReload"] == "no" and not any(data.get(k) for k in keys)
                and data["FragmentPath"] == str(Path("/usr/lib/systemd/system")/unit)
                and start.count("argv[]=") == 1 and any(f"argv[]={v} ;" in start for v in allowed)
                and not any(k in data.get(env, "") for k in ("DOCKER_", "XDG_", "ROOTLESS", "CONTAINERD_")
                            for env in ("PassEnvironment", "Environment")), f"Review startup overrides on {unit}.")
        if unit == "docker.service":
            for key in ("ExecStartPre", "ExecReload"):
                value = data.get(key, "")
                expected = [VERIFY, CHECK] + ([RELOAD] if key == "ExecReload" else [])
                require(re.findall(r"argv\[\]=(.*?) ; ignore_errors=no ;", value) == expected
                        and value.count("argv[]=") == len(expected),
                        f"Networkless {key} protection is missing. Check docker.service drop-ins.")


def probe(method, uri, body=None):
    """Send synthetic write decisions directly to the plugin socket, never to Docker."""
    headers = {"Content-Type": "application/json"}
    request = {"RequestMethod": method, "RequestUri": "/v1.40" + uri, "RequestHeaders": headers}
    if body is not None:
        request["RequestBody"] = base64.b64encode(json.dumps(body).encode()).decode()
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(3)
        client.connect(str(SOCKET))
        conn = http.client.HTTPConnection("localhost", timeout=3)
        conn.sock = client
        conn.request("POST", "/AuthZPlugin.AuthZReq", json.dumps(request), headers)
        result = conn.getresponse()
        require(result.status == 200 and result.getheader("X-Networkless-Program") == checksum(regular(PROGRAM)),
                "Networkless worker unavailable or stale. Review the component and restart the worker.")
        return json.loads(result.read(1024))["Allow"]


def responsive():
    node = SOCKET.lstat()
    require(not node.st_uid and stat.S_ISSOCK(node.st_mode) and stat.S_IMODE(node.st_mode) == 0o600,
            "Verify the networkless authorization socket.")
    require(probe("POST", "/networks/create") is False and probe("POST", "/containers/create", {}) is False
            and all(probe("POST", "/containers/create", {"HostConfig": {"NetworkMode": v}}) is True
                    for v in ("host", "none")), "Unexpected networkless authorization responses.")


def preflight():
    installed()
    startup()
    responsive()


ERRORS = (ValueError, OSError, TypeError, KeyError, AttributeError, RecursionError,
          http.client.HTTPException, subprocess.SubprocessError)

if __name__ == "__main__":
    if sys.argv[1:] == ["--preflight"]:
        try:
            preflight()
        except ERRORS as exc:
            sys.exit(str(exc) if isinstance(exc, Review) else
                     "Networkless preflight failed. Check stores, daemon settings, systemd and authorization.")
    elif len(sys.argv) == 1:
        serve()
    else:
        sys.exit("Expected socket activation or --preflight.")
