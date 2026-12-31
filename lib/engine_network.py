# File:        lib/engine_network.py
# Author:      Andrew J. Moore
# Repository:  https://github.com/bobapplemac/docker-kit/
# Description: Review and record an explicit shared bridge without deleting or readdressing it.
# SPDX-License-Identifier: 0BSD
"""The host YAML holds the assignment. A separate protected record proves acceptance of a network ID."""
import ipaddress
import json
import re

import engine_safety as safety
import install
import native
from receiver import Refusal, require

NAME = "docker-internal"
RECORD = install.STATE/"network.json"
MTU = "com.docker.network.driver.mtu"
BRIDGE = "com.docker.network.bridge.name"
PREFERRED = ipaddress.IPv4Network("172.23.10.0/24")
POOL = ipaddress.IPv4Network("172.16.0.0/12")
PRIVATE = [ipaddress.IPv4Network(s) for s in ("10.0.0.0/8", "192.168.0.0/16")] + [POOL]
REVIEW = ("Use docker network inspect docker-internal and docker ps -a. "
          "Plan any replacement manually, including stopped containers and static addresses.")


def subnet(text):
    try:
        net = ipaddress.IPv4Network(text)
    except (ValueError, TypeError):
        raise Refusal("Use a canonical IPv4 network address and prefix for the shared subnet.") from None
    require(str(net) == text and net.prefixlen <= 29 and any(net.subnet_of(p) for p in PRIVATE),
            "Use a private IPv4 subnet with room for a gateway and endpoints.")
    return net


def ownership():
    install.directory(RECORD.parent)
    raw = safety.regular(RECORD, optional=True, private=True)
    if raw is None:
        return None
    data = safety.fs.decode(raw)
    require(isinstance(data, dict) and set(data) == {"id", "subnet", "standard", "settings"}
            and type(data["standard"]) is bool and all(isinstance(data[k], str) and
            re.fullmatch("[a-f0-9]{64}", data[k]) for k in ("id", "settings")),
            "Invalid shared network record. Verify the original network and restore its receipt.")
    subnet(data["subnet"])
    return data


def assignment():
    import config
    data = config.host_data()[0]
    if "network" not in data:
        return ""
    obj = data["network"]
    require(isinstance(obj, dict) and set(obj) == {"subnet"},
            "Set network.subnet in /etc/docker-kit.yaml or omit the network section.")
    return str(subnet(obj["subnet"]))


def add_assignment(raw, cidr):
    """Only append an absent top-level block. Preserve every byte of the operator's file."""
    import config
    import yaml
    text = raw.decode("utf-8")
    before = yaml.load(text, Loader=config.Strict) if text.strip() else None
    sep = b"\r\n" if b"\r\n" in raw else b"\n"
    result = raw + (sep if raw else b"") + b"network:" + sep + b"  subnet: " + cidr.encode() + sep
    require(len(result) <= config.MAX_BYTES, "Recording network.subnet would exceed 256 KiB. Review host YAML.")
    try:
        updated = list(yaml.load_all(result, Loader=config.Strict))
    except (yaml.YAMLError, ValueError):
        updated = []
    require(updated == [dict(before or {}, network={"subnet":cidr})],
            "Cannot append the subnet without changing other settings. Set network.subnet manually and retry.")
    return result


def inventory():
    raw = native.run(["network", "ls", "-q", "--no-trunc"], network=True)[0]
    ids = raw.decode().splitlines()
    require(0 < len(ids) <= 1024 and len(set(ids)) == len(ids) and all(
        re.fullmatch(r"[a-f0-9]{64}", i) for i in ids), "Cannot establish a complete local network list.")
    rows = safety.fs.decode(native.run(["network", "inspect", *ids], network=True)[0])
    require(isinstance(rows, list) and len(rows) == len(ids) and {r["Id"] for r in rows} == set(ids),
            "Network inventory changed. Review it again.")
    return rows


def ranges(addresses, routes, networks, own=None):
    """Skip only the existing bridge's own IPAM and attributable local kernel routes."""
    ours, device, pool, gw = own or (None, None, None, None)
    for link in addresses:
        dev = link["ifname"]
        for addr in link["addr_info"]:
            if addr["family"] != "inet":
                continue
            net = ipaddress.IPv4Network((addr["local"], addr["prefixlen"]), strict=False)
            if dev == device and net == pool and addr["local"] == gw:
                continue
            yield net, f"interface {dev!a}"
            if "address" in addr and addr["address"] != addr["local"]:
                yield ipaddress.IPv4Network((addr["address"], addr["prefixlen"]), strict=False), f"peer {dev!a}"
    for row in routes:
        for hop in [row, *row.get("nexthops", [])]:
            if hop.get("gateway"):
                yield ipaddress.IPv4Network(hop["gateway"]), "route gateway"
            require(not hop.get("nhid") or hop.get("gateway") or hop.get("nexthops"),
                    "Unresolved route next-hop group. Review host routing before automatic allocation.")
        dst = row["dst"]
        if dst in ("default", "0.0.0.0/0"):
            require(row.get("table", "main") == "main" or own,
                    "Policy routing or a VPN has another default route. Provision and review a suitable bridge manually.")
            continue
        net = ipaddress.IPv4Network(dst)
        if (device and row.get("dev") == device and row.get("protocol") == "kernel"
                and ((net == pool and row.get("table", "main") == "main" and row.get("scope") == "link")
                     or (row.get("table") == "local" and row.get("type") in ("local", "broadcast")
                         and dst in (gw, str(pool.network_address), str(pool.broadcast_address))))):
            continue
        yield net, f"route in table {row.get('table','main')!a}"
    for row in networks:
        if row["Id"] == ours:
            continue
        for entry in row["IPAM"]["Config"] or ():
            net = ipaddress.ip_network(entry["Subnet"])
            if net.version == 4:
                yield net, f"Docker network {row['Name']!a}"


def choose(explicit, occupied):
    def conflict(candidate):
        return next((f"{name} {net}" for net, name in occupied if candidate.overlaps(net)), None)
    wanted = subnet(explicit) if explicit else PREFERRED
    reason = conflict(wanted)
    if reason is None:
        return str(wanted), None
    if explicit:
        raise Refusal(f"Selected subnet {wanted} overlaps {reason}. Review routes and allocations. No readdressing.")
    for candidate in POOL.subnets(new_prefix=24):
        if not conflict(candidate):
            return str(candidate), f"{PREFERRED} overlaps {reason}."
    raise Refusal(f"Cannot find a free /24 in {POOL}. {PREFERRED} overlaps {reason}. "
                  "Review VPN and network policy, then provision and review a suitable bridge manually.")


def bridge(row, addresses):
    name, ident = row["Name"], row["Id"]
    require(row["Driver"] == "bridge" and row["Scope"] == "local" and row["Internal"] is False and
            not row.get("ConfigOnly") and not (row.get("ConfigFrom") or {}).get("Network") and
            row.get("EnableIPv4", True) is True and row["EnableIPv6"] is False and
            row["IPAM"]["Driver"] == "default" and len(row["IPAM"]["Config"] or []) == 1,
            f"{name} {ident} must be a local, non-internal IPv4 bridge with one default IPAM allocation. {REVIEW}")
    allocation = row["IPAM"]["Config"][0]
    net = subnet(allocation.get("Subnet"))
    gw = allocation.get("Gateway")
    options = row["Options"] or {}
    device = options.get(BRIDGE, "br-" + ident[:12])
    links = [a for a in addresses if a["ifname"] == device]
    require(len(links) == 1 and links[0].get("linkinfo", {}).get("info_kind") == "bridge" and
            links[0]["mtu"] == 1500 and options.get(MTU, "1500") == "1500" and
            gw == str(net.network_address + 1) and any(a["local"] == gw and a["prefixlen"] == net.prefixlen
            for a in links[0]["addr_info"] if a["family"] == "inet"),
            f"{name} {ident} · Check bridge {device!a}, MTU 1500 and first usable gateway for {net}. {REVIEW}")
    require(options.get("com.docker.network.bridge.enable_icc", "true") == "true" and
            options.get("com.docker.network.bridge.inhibit_ipv4", "false") == "false",
            f"{name} has incompatible endpoint settings. {REVIEW}")
    # Don't publish arbitrary option or label values in plans or diagnostics.
    stable = {k:row.get(k) for k in ("Options", "IPAM", "Labels", "ConfigOnly", "ConfigFrom", "Attachable")}
    standard = (set(options) <= {MTU} and not row.get("Attachable") and not row["IPAM"].get("Options")
                and set(allocation) <= {"Subnet", "Gateway"} and not row.get("Labels"))
    receipt = dict(id=ident, subnet=str(net), standard=standard,
                   settings=safety.digest(json.dumps(stable, sort_keys=True).encode()))
    return receipt, (ident, device, net, gw)


def references(rows, ids):
    refs = []
    for row in rows:
        mode = row["HostConfig"]["NetworkMode"]
        networks = row["NetworkSettings"]["Networks"] or {}
        if (mode == NAME or mode in ids or NAME in networks or
                any((v or {}).get("NetworkID") in ids for v in networks.values())):
            refs.append(f"{row['Name'].lstrip('/')!a} ({row['State']['Status']})")
    return sorted(refs)


def review(request="", *, fresh=False, standalone=False):
    saved = None if standalone else ownership()
    configured = "" if standalone else assignment()
    require(not saved or configured, f"Restore network.subnet to {saved and saved['subnet']} before repair.")
    require(not (request and configured and request != configured),
            "The request differs from network.subnet. Review the intended assignment before continuing.")
    selected = request or configured
    notes = []
    if not (fresh or standalone or configured):
        old = safety.regular(safety.HOST/"identity", private=True, optional=True)
        fields = old.decode().splitlines() if old else []
        if len(fields) == 3 and fields[2]:
            legacy = str(subnet(fields[2]))
            require(not request or request == legacy,
                    f"Earlier Engine assignment {legacy}. After manual review, record any replacement in network.subnet.")
            selected = legacy
            notes.append(f"Preserving earlier Engine assignment {legacy}.")
    rows = [] if fresh else inventory()
    matches = [r for r in rows if r["Name"] == NAME]
    require(len(matches) <= 1, f"Multiple networks named {NAME}. {REVIEW}")
    require(fresh or any(r["Name"] == "bridge" and r["Driver"] == "bridge" for r in rows),
            "No default bridge. Review networkless restrictions before provisioning shared networking.")
    addresses = json.loads(safety.command("ip", "-j", "-d", "-4", "address", "show"))
    routes = json.loads(safety.command("ip", "-j", "-4", "route", "show", "table", "all"))
    require(addresses and routes, "Missing host addresses or route evidence.")
    ids = {r["Id"] for r in matches}
    if saved:
        ids.add(saved["id"])
    refs = [] if fresh else references(native.inventory(defaults=False), ids)
    consumers = "Referenced by " + ", ".join(refs[:20]) + (" and others" if len(refs) > 20 else "")
    current = own = None
    try:
        if matches:
            current, own = bridge(matches[0], addresses)
            if selected and selected != current["subnet"]:
                raise Refusal(f"Existing {NAME} uses {current['subnet']}, requested {selected}. {REVIEW}")
            selected = current["subnet"]
            if (matches[0]["Labels"] or {}).get("com.docker.compose.project"):
                notes.append("Compose labels present. Review the original project's teardown policy before adoption.")
        elif saved:
            require(saved["subnet"] == selected, "Assignment changed. Provision manually and accept the new ID.")
            require(saved["standard"], "Missing customized or labelled bridge. Recreate manually and review the new ID.")
        elif refs and not selected:
            raise Refusal("Missing bridge with existing consumers. Verify the original allocation and specify --subnet.")
        cidr, fallback = choose(selected, list(ranges(addresses, routes, rows, own)))
    except Refusal as error:
        context = [f"Network ID {i}." for i in sorted(ids) if i not in str(error)]
        if refs:
            context.append(consumers)
        raise Refusal(" ".join([str(error), *context])) from None
    if fallback:
        notes.append(fallback)
    if not current:
        action = "create"
        notes.append(f"Gateway {subnet(cidr).network_address + 1}, MTU 1500, IPv6 off. Check offline VPNs and remote routes.")
    else:
        action = "keep" if saved == current else "adopt"
        notes.append(f"Network ID {current['id']}")
        if not current["standard"]:
            notes.append("Custom settings or labels. Review docker network inspect. Recreation will require manual work.")
        if saved and action == "adopt":
            notes.append(f"Identity or settings changed since approval of {saved['id']}.")
    if refs:
        notes.append(consumers)
        if action != "keep":
            notes.append("A replacement gets a new ID. Check stopped consumers and static addresses before startup.")
    write = not standalone and not configured
    if write:
        old = install.read(install.CONFIG)
        safety.editable(install.CONFIG)
        add_assignment(old or b"", cidr)
        notes.append(f"Record network.subnet in {install.CONFIG}.")
    return dict(action=action, subnet=cidr, previous=saved, current=current, standalone=standalone,
                write=write, refs=safety.digest(json.dumps(refs).encode()), notes=notes)


def apply(plan):
    """Recheck at use, verify the returned ID and never roll back by deleting a network."""
    standalone = plan["standalone"]
    def observe():
        return review(plan["subnet"], standalone=standalone)
    check = observe()
    compare = {"action", "subnet", "previous", "current", "write"}
    if plan["action"] != "keep":
        compare.add("refs")
    require(all(plan[k] == check[k] for k in compare),
            "The shared bridge, assignment or affected workloads changed. Review again.")
    if plan["action"] == "keep":
        return
    if plan["action"] == "create":
        cidr = plan["subnet"]
        gw = str(subnet(cidr).network_address + 1)
        raw, _ = native.run(["network", "create", "--driver", "bridge", "--subnet", cidr, "--gateway", gw,
                            "--ipv6=false", "--opt", MTU+"=1500", NAME], network=True)
        check = observe()
        require(check["current"] and check["current"]["id"] == raw.decode().strip() and check["current"]["standard"]
                and check["previous"] == plan["previous"],
                "Unexpected bridge ID or options. Inspect it manually and review before accepting it.")
    if standalone:
        return
    if plan["write"]:
        content = install.read(install.CONFIG)
        require(not assignment(), "Host settings changed. Review the bridge again.")
        safety.replace(install.CONFIG, content, add_assignment(content or b"", plan["subnet"]))
    final = observe()
    require(final["previous"] == plan["previous"] and not final["write"] and final["current"] == check["current"],
            "Network records changed. Inspect the new ID and settings before acceptance.")
    install.atomic(RECORD, json.dumps(check["current"], sort_keys=True).encode()+b"\n", 0o600)
    require(ownership() == check["current"], "Check the shared network receipt before maintenance.")
