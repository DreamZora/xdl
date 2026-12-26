"""Pin-only AXI4-Lite safety checks for the R4a one-slot interfaces."""
from collections import defaultdict, deque
import re


PAYLOAD = {
    "aw": {"awaddr": 32, "awprot": 3},
    "w": {"wdata": 32, "wstrb": 4},
    "b": {"bresp": 2},
    "ar": {"araddr": 32, "arprot": 3},
    "r": {"rdata": 32, "rresp": 2},
}
NEEDS = {"b": ("aw", "w"), "r": ("ar",)}


def _order(aw, w):
    return "aw_first" if aw < w else "w_first" if w < aw else "together"


def _pin(pins, name, n, width=1):
    value = pins.get(name)
    if not isinstance(value, int) or not 0 <= value < 1 << width:
        raise ValueError(f"sample {n} {name}: expected {width} known bits, got {value}")
    return value


def check(rows, *, single=False, allow_exokay=False):
    """Count pre-edge transfers on a complete trace. Progress has no time bound.

    Each direction accepts one transaction at a time, with no same-edge
    replacement. The bridge further restricts this to one across both directions.
    A stalled offer for the next transaction can precede the current response.
    """
    transfers = dict.fromkeys(PAYLOAD, 0)
    stalls = transfers.copy()
    longest = transfers.copy()
    offers = dict.fromkeys(("aw_first", "w_first", "together"), 0)
    pairs = offers.copy()
    responses = {ch: dict.fromkeys(("00", "01", "10", "11"), 0) for ch in NEEDS}
    cancelled = dict(read=0, write=0)
    held = {}  # channel -> (first VALID sample, stable payload)
    accepted = {}  # request channel -> (first VALID sample, handshake sample)
    resets = n = 0
    for n, (inputs, after, before) in enumerate(rows, 1):
        if _pin(inputs, "rst", n):
            # Synchronous reset wins even over a possible response handshake.
            # Only the DUT drives outputs in 'after'. Peers can inject noise.
            for ch in PAYLOAD:
                pin = ch + "valid"
                if pin not in inputs and _pin(after, pin, n):
                    raise ValueError(f"sample {n} {pin}: remains asserted after reset")
            resets += 1
            cancelled["read"] += int("ar" in accepted)
            cancelled["write"] += int("aw" in accepted or "w" in accepted)
            held.clear()
            accepted.clear()
            continue
        if not resets or before is None:
            raise ValueError(f"sample {n} rst: missing initial reset or pre-edge observation")
        pins = inputs | before
        fires = {}
        for ch, fields in PAYLOAD.items():
            valid, ready = ch + "valid", ch + "ready"
            v, r = _pin(pins, valid, n), _pin(pins, ready, n)
            if not v:
                if ch in held:
                    raise ValueError(f"sample {n} {valid}: withdrawn since sample {held[ch][0]}")
                continue
            payload = {p: _pin(pins, p, n, width) for p, width in fields.items()}
            start, old = held.get(ch, (n, payload))
            for p in fields:
                if payload[p] != old[p]:
                    raise ValueError(f"sample {n} {p}: changed under stall since sample {start}")
            # Check VALID itself against the previous edge, including when
            # READY is low or a missing request beat arrives on this edge.
            if ch in NEEDS:
                for req in NEEDS[ch]:
                    if req not in accepted:
                        raise ValueError(f"sample {n} {valid}: no prior {req} handshake")
                if payload[ch + "resp"] == 1 and not allow_exokay:
                    raise ValueError(f"sample {n} {ch}resp: EXOKAY is unsupported")
            if not r:
                stalls[ch] += 1
                longest[ch] = max(longest[ch], n - start + 1)
                held[ch] = start, payload
            else:
                held.pop(ch, None)
                transfers[ch] += 1
                fires[ch] = start, n

        for ch in ("aw", "w", "ar"):
            if ch not in fires:
                continue
            if ch in accepted:
                raise ValueError(f"sample {n} {ch}valid: repeated {ch} before response")
            if single and accepted and (("ar" in accepted) != (ch == "ar")):
                raise ValueError(f"sample {n} {ch}valid: overlapping read and write")
            accepted[ch] = fires[ch]
            if ch != "ar" and "aw" in accepted and "w" in accepted:
                aw, w = accepted["aw"], accepted["w"]
                offers[_order(aw[0], w[0])] += 1
                pairs[_order(aw[1], w[1])] += 1
        for ch, requests in NEEDS.items():
            if ch in fires:
                for req in requests:
                    del accepted[req]
                responses[ch][f"{pins[ch + 'resp']:02b}"] += 1

    if not resets:
        raise ValueError("sample 1 rst: empty trace")
    if held or accepted:
        pending = sorted(set(held) | set(accepted))
        raise ValueError(f"sample {n} {','.join(pending)}: unfinished at end of trace")
    return dict(samples=n, resets=resets, cancelled=cancelled, handshakes=transfers,
                stalls=stalls, longest_stall=longest, responses=responses,
                first_valid_order=offers, handshake_order=pairs)


# Only cut clocked elements with no asynchronous controls. Other cells are
# conservatively treated as combinational from every input to every output.
_REGISTER = re.compile(r"\$_(DFF_[PN]|DFFE_[PN]{2}|SDFF_[PN]{2}[01]|SDFFC?E_[PN]{2}[01][PN])_")


def structural(module, *, master):
    """Check every AXI input bit against every AXI output in a flat Yosys netlist."""
    return structural_ports(module, {"": master})


def _pins(interfaces):
    for prefix, master in interfaces.items():
        for ch, fields in PAYLOAD.items():
            for pin, width in {**fields, ch + "valid": 1, ch + "ready": 1}.items():
                outgoing = ((ch not in NEEDS) == master) != pin.endswith("ready")
                yield prefix + pin, width, outgoing


def structural_ports(module, interfaces):
    """A prefix maps to True for a master. Also check paths between interfaces."""
    sources, sinks = [], []
    output_bits = 0
    for pin, width, outgoing in _pins(interfaces):
        expected = "output" if outgoing else "input"
        port = module["ports"].get(pin, {})
        if port.get("direction") != expected or len(port.get("bits", [])) != width:
            raise ValueError(f"{pin}: expected {expected} width {width}")
        if outgoing:
            output_bits += width
        for i, bit in enumerate(port["bits"]):
            if isinstance(bit, int):
                (sinks if outgoing else sources).append((bit, f"{pin}[{i}]"))
            elif not outgoing or bit not in ("0", "1"):
                raise ValueError(f"{pin}[{i}]: unexpected net {bit}")

    edges = defaultdict(set)
    registers = 0
    for name, cell in module["cells"].items():
        if _REGISTER.fullmatch(cell["type"]):
            registers += 1
            continue
        pins = {"input": [], "output": []}
        for p, bits in cell["connections"].items():
            direction = cell.get("port_directions", {}).get(p)
            if direction not in pins:
                raise ValueError(f"{name}.{p}: missing or ambiguous cell direction")
            pins[direction].extend(b for b in bits if isinstance(b, int))
        for src in pins["input"]:
            edges[src].update(pins["output"])

    # Multi-source traversal also catches direct aliases with no cells.
    origins = dict(sources)
    queue = deque(origins)
    while queue:
        bit = queue.popleft()
        for dest in sorted(edges.get(bit, ())):
            if dest not in origins:
                origins[dest] = origins[bit]
                queue.append(dest)
    for bit, name in sinks:
        if bit in origins:
            raise ValueError(f"AXI combinational path: {origins[bit]} -> {name}")
    return dict(axi_input_bits=len(sources), axi_output_bits=output_bits,
                registers=registers, paths=0)
