"""Audit native deliveries from actual configuration bits, without the router."""

from binascii import crc_hqx
from collections import Counter, defaultdict
from hashlib import sha256
import json
from mmap import ACCESS_READ, mmap
from pathlib import Path
import re
from shutil import copyfile
from struct import Struct, unpack_from
from tempfile import TemporaryDirectory


def require(ok, problem):
    if not ok:
        raise ValueError(problem)


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate JSON key")
    return obj


def load(data, delivery, part, package, pins, seed):
    report = json.loads((delivery / "report.json").read_bytes(), object_pairs_hook=unique)
    image = (delivery / "image.bit").read_bytes()
    require(sha256(image).hexdigest() == report["image_sha256"], "image_sha256 mismatch")
    for stem in ("circuit", "layout"):
        key = f"{stem}_sha256"
        require(sha256((delivery / f"{stem}.json").read_bytes()).hexdigest() == report[key],
                f"{key} mismatch")
    identity = report["data_sha256"]
    require(identity.keys() == {"device.json", "switches.bin"}, "data_sha256 file set mismatch")
    metadata = (data / "device.json").read_bytes()
    require(sha256(metadata).hexdigest() == identity["device.json"], "data_sha256 device.json mismatch")
    with (data / "switches.bin").open("rb") as stream, mmap(stream.fileno(), 0, access=ACCESS_READ) as edges:
        require(sha256(edges).hexdigest() == identity["switches.bin"], "data_sha256 switches.bin mismatch")
    device = json.loads(metadata)
    expected = dict(schema=1, part=part, package=package)
    for key, value in expected.items():
        require(device[key] == value, f"device {key} mismatch")
    expected.update(image_bytes=len(image), seed=seed, pins=pins, revision=device["revision"],
                    status="ok", implementation="native", board="not_run", timing="not_verified")
    for key, value in expected.items():
        require(report[key] == value, f"report {key} mismatch")
    return device, report, image


def reject_bindings(data: Path, delivery: Path, part: str, package: str,
                    pins: dict[str, str], seed: int) -> dict:
    """Change one binding per disposable copy, keeping image and report intact."""
    rejected = {}
    cells = json.loads((delivery / "circuit.json").read_bytes())["cells"]
    i, j = [k for k, cell in enumerate(cells) if cell["kind"] == "dff"][:2]
    for name, expected in (
        ("circuit.json", "circuit_sha256 mismatch"),
        ("layout.json", "layout_sha256 mismatch"),
        ("device.json", "data_sha256 device.json mismatch"),
        ("switches.bin", "data_sha256 switches.bin mismatch"),
    ):
        with TemporaryDirectory() as tmp:
            inputs, outputs = Path(tmp) / "data", Path(tmp) / "delivery"
            inputs.mkdir()
            outputs.mkdir()
            for filename in ("device.json", "switches.bin"):
                copyfile(data / filename, inputs / filename)
            for filename in ("circuit.json", "layout.json", "report.json", "image.bit"):
                copyfile(delivery / filename, outputs / filename)

            if name in ("device.json", "switches.bin"):
                original, target = data / name, inputs / name
            else:
                original, target = delivery / name, outputs / name
            if name == "switches.bin":
                # Change only a delay bit in the first complete switch record.
                with target.open("r+b") as stream:
                    stream.seek(8)
                    delay = stream.read(1)[0]
                    stream.seek(8)
                    stream.write(bytes([delay ^ 1]))
            else:
                obj = json.loads(target.read_bytes())
                if name == "circuit.json":
                    obj["cells"][i]["name"] += "_renamed"
                elif name == "layout.json":
                    sites = obj["sites"]
                    sites[i], sites[j] = sites[j], sites[i]
                else:
                    obj["revision"] += "-changed"
                target.write_text(json.dumps(obj, separators=(",", ":")))
            try:
                load(inputs, outputs, part, package, pins, seed)
            except ValueError as error:
                require(str(error) == expected, f"{name}: unexpected rejection: {error}")
                rejected[name] = str(error)
            else:
                raise ValueError(f"accepted changed {name}")
            copyfile(original, target)
            load(inputs, outputs, part, package, pins, seed)
    return dict(rejected=rejected, recovered=True)


def ice_bits(device, image):
    """Check command framing, payload coverage and CRC, including unused rows."""
    recipe = device["recipe"]
    require((recipe["order"], recipe["crc"]) == ("msb", "ccitt_false"), "unexpected iCE40 format")
    expand = [bytes((b >> shift) & 1 for shift in range(7, -1, -1)) for b in range(256)]
    payload = bytearray()
    cursor = 0
    reset = None
    checksums = 0

    def consume(expected):
        nonlocal cursor
        require(image.startswith(expected, cursor), f"bad frame at byte {cursor}")
        cursor += len(expected)

    for frame in recipe["frames"]:
        if frame.get("reset"):
            reset = cursor
        consume(bytes(frame.get("prefix", [])))
        if "source" in frame:
            start, size = frame["source"]
            require(start == len(payload) and cursor + size <= len(image), "bad frame range")
            payload.extend(b"".join(expand[b] for b in image[cursor:cursor + size]))
            cursor += size
        if frame.get("checksum"):
            require(reset is not None, "CRC without reset")
            consume(crc_hqx(image[reset:cursor], 0xffff).to_bytes(2, "big"))
            checksums += 1
        consume(bytes(frame.get("suffix", [])))
    require(checksums == 1 and cursor == len(image) and len(payload) == device["bits"],
            "incomplete or excess iCE40 image")
    return payload


def bus(prefix, width):
    return {f"{prefix}{i}" for i in range(width)}


# Independent logical port directions and parameter widths from the fabric contract.
PORTS = {
    "input": (set(), {"O"}, 0),
    "clock": (set(), {"O"}, 0),
    "output": ({"I"}, set(), 0),
    "dff": ({"D", "CLK"}, {"Q"}, 0),
    "umul_8x8": (bus("A", 8) | bus("B", 8), bus("Q", 16), 0),
    "ram_fall_256x16": ({"RCLK", "WCLK", "RE", "WE"} | bus("R", 8) | bus("W", 8)
                        | bus("D", 16) | bus("N", 16), bus("Q", 16), 4096),
    "ram_hold_2048x10": ({"CLK", "EN", "WE"} | bus("A", 11) | bus("D", 10)
                         | bus("M", 10), bus("Q", 10), 20480),
}


def check_cell(cell, site, width, assign):
    kind, name, params = cell["kind"], cell["name"], cell["params"]
    if kind == "lut":
        arity = len(cell["inputs"])
        require(arity <= width, f"{name}: too many LUT inputs")
        inputs, outputs, size = bus("I", arity), {"O"}, 1 << width
        require(params == params[:1 << arity] * (1 << (width - arity)), f"{name}: floating LUT input")
    else:
        inputs, outputs, size = PORTS[kind]
    require(inputs == cell["inputs"].keys() and outputs == cell["outputs"].keys(),
            f"{name}: unexpected logical ports")
    fields = site.get("params", [])
    require(site["kind"] == kind and len(params) == size == len(fields), f"{name}: incompatible site")
    for write in site.get("writes", []):
        assign(write)
    for bit, field in zip(params, fields, strict=True):
        require(bit in (0, 1) and field, f"{name}: invalid parameter")
        for write in field:
            assign(write if bit else write ^ 1)


def placement(device, cells, indices, pins, assign):
    placed, drivers, sinks = [], {}, []
    bound, occupied, producers = {}, set(), {}
    pending = []
    for i, (cell, index) in enumerate(zip(cells, indices, strict=True)):
        require(0 <= index < len(device["sites"]), f"invalid site {index}")
        site = device["sites"][index]
        placed.append(site)
        check_cell(cell, site, device["lut_inputs"], assign)
        require(site["resources"], f"{site['name']}: empty resource set")
        for resource in site["resources"]:
            require(resource not in occupied, f"resource {resource} occupied twice")
            occupied.add(resource)
        if cell["kind"] in ("input", "output", "clock"):
            require(cell["name"] not in bound, f"duplicate port {cell['name']}")
            bound[cell["name"]] = site["pad"]
            pending.append(i)
        else:
            require(site.get("pad") is None, f"unexpected pad {site['name']}")
        for port, net in cell["outputs"].items():
            require(net not in drivers, f"net {net} has multiple drivers")
            drivers[net] = site["pins"][port]
            producers[net] = i
        for port, net in cell["inputs"].items():
            sinks.append((net, site["pins"][port]))
    require(bound == pins and len(set(bound.values())) == len(pins), "pad assignment mismatch")
    require(all(net in drivers for net, _ in sinks), "missing logical driver")
    live = set()
    while pending:
        i = pending.pop()
        if i not in live:
            live.add(i)
            pending.extend(producers[net] for net in cells[i]["inputs"].values())
    unused = [site["name"] for i, site in enumerate(placed) if i not in live]
    require(not unused, f"unused logic: {unused}")
    return placed, drivers, sinks, len(occupied)


def switches(path, routes, wires, config, assign):
    """Read only settings used by the routes or feeding a used conductor.

    Every non-leaf in a valid tree is a listed source; leaves are actual sinks.
    A default mux or a bidirectional switch may also enable an unlisted arc.
    """
    requested = defaultdict(dict)
    for key, edges in routes.items():
        for source, index in edges:
            require(index not in requested[source], f"repeated switch {source}:{index}")
            requested[source][index] = int(key)
            wires.add(source)

    previous, active = {}, []
    ordinal = Counter()
    header = Struct("<4I")
    records = unknown_delay = offset = 0
    with path.open("rb") as stream, mmap(stream.fileno(), 0, access=ACCESS_READ) as data:
        while offset < len(data):
            source, dest, flags, count = header.unpack_from(data, offset)
            start = offset + header.size
            offset = start + 4 * count
            records += 1
            net = None
            if source in requested:
                net = requested[source].pop(ordinal[source], None)
                ordinal[source] += 1
            if net is None and dest not in wires:
                continue
            writes = unpack_from(f"<{count}I", data, start)
            invert = flags >> 31
            if net is None:
                if all(config[w >> 1] == (w & 1) for w in writes):
                    active.append((source, dest, invert))
            else:
                require(dest not in previous, f"wire {dest} has multiple selected drivers")
                previous[dest] = net, source, invert
                unknown_delay += (flags & 0x7fffffff) == 0
                for write in writes:
                    assign(write)
        require(offset == len(data), "truncated switch record")
    require(not any(requested.values()), "nonexistent switch")
    return previous, active, records, unknown_delay


def routing(path, routes, drivers, sinks, config, assign, wire_count):
    require(set(routes) == {str(net) for net in drivers}, "route set differs from driven nets")
    wires = set(drivers.values()) | {wire for _, wire in sinks}
    previous, active, records, missing_delay = switches(path, routes, wires, config, assign)
    require(all(0 <= wire < wire_count for wire in wires), "wire out of range")
    # Trace *backwards* from each physical sink. A valid shared prefix must
    # have the same signal AND phase no matter which sink reached it first.
    owner = {wire: (net, 0) for net, wire in drivers.items()}
    require(len(owner) == len(drivers) and owner.keys().isdisjoint(previous), "shorted driver")
    for net, wire in sinks:
        phase = 0
        branch = {}
        while wire not in owner:
            require(wire not in branch, f"net {net}: cycle through wire {wire}")
            require(wire in previous, f"net {net}: disconnected wire {wire}")
            routed, source, invert = previous[wire]
            require(routed == net, f"net {net}: wrong driver at {wire}")
            branch[wire] = net, phase
            wire, phase = source, phase ^ invert
        require(owner[wire] == (net, phase), f"net {net}: short or inversion at {wire}")
        owner.update(branch)
    require(previous.keys() <= owner.keys(), "unconsumed switch")
    for source, dest, invert in active:
        net, phase = owner[dest]
        require(owner.get(source) == (net, phase ^ invert), f"unintended drive {source} -> {dest}")
    return dict(wires=len(owner), switches=len(previous), records=records, sinks=len(sinks),
                other_active_inputs=len(active), switches_without_delay=missing_delay)


def check_graph(data, delivery, device, report, config):
    cells = json.loads((delivery / "circuit.json").read_bytes(), object_pairs_hook=unique)["cells"]
    layout = json.loads((delivery / "layout.json").read_bytes(), object_pairs_hook=unique)
    resources = dict(Counter(cell["kind"] for cell in cells))
    require(resources == report["resources"], "resource count mismatch")
    expect = bytearray(device["bits"])
    require(len(config) == len(expect), "wrong configuration size")
    for address in device["ones"]:
        expect[address] = 1
    assigned = set()

    def assign(write):
        address, bit = divmod(write, 2)
        require(0 <= address < len(expect), f"invalid bit {address}")
        require(address not in assigned or expect[address] == bit, f"conflicting writes at bit {address}")
        expect[address] = bit
        assigned.add(address)

    placed, drivers, sinks, occupied = placement(device, cells, layout["sites"], report["pins"], assign)
    paths = routing(data / "switches.bin", layout["routes"], drivers, sinks, config, assign, device["wires"])
    if expect != config:
        bad = next(i for i, bit in enumerate(config) if bit != expect[i])
        raise ValueError(f"image configuration mismatch at bit {bad}")
    return placed, dict(resources=resources, occupied=occupied, paths=paths, bits=len(expect),
                        explicit_bits=len(assigned), image_bytes=report["image_bytes"],
                        image_sha256=report["image_sha256"])


def audit_graph(data: Path, delivery: Path, part: str, package: str, pins: dict[str, str],
                seed: int, config: bytearray) -> tuple[list[dict], dict]:
    """For other decoders: config[global_bit_address] is 0 or 1 from the image."""
    device, report, _ = load(data, delivery, part, package, pins, seed)
    return check_graph(data, delivery, device, report, config)


def audit(data: Path, delivery: Path, part: str, package: str, pins: dict[str, str],
          seed: int, decoded: dict) -> dict:
    device, report, image = load(data, delivery, part, package, pins, seed)
    placed, summary = check_graph(data, delivery, device, report, ice_bits(device, image))
    logic, registers = [], []
    for site in placed:
        kind = site["kind"]
        if kind in ("lut", "dff"):
            match = re.fullmatch(rf"X{site['x']}Y{site['y']}/{kind}(\d+)", site["name"])
            require(match, f"unexpected LC name {site['name']}")
            pos = [site["x"], site["y"], int(match[1])]
            logic.append(pos)
            if kind == "dff":
                registers.append(pos)
    for role, positions in (("lut", logic), ("dff", registers)):
        require(sorted(positions) == sorted(decoded[role]),
                f"{role}: placed {sorted(positions)}, decoded {decoded[role]}")
    for role, kind in (("ram", "ram_fall_256x16"), ("dsp", "umul_8x8")):
        names = [site["name"] for site in placed if site["kind"] == kind]
        require(names == ([] if decoded[role] is None else [decoded[role]]),
                f"{role}: placed {names}, decoded {decoded[role]}")
    return dict(summary, crc="checked", readback_sites="checked")
