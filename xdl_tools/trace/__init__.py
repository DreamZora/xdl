"""Bounded static dependency queries over the XDL compiler's public JSON."""
from collections import defaultdict, deque
from dataclasses import dataclass
import re


def mask(width):
    if type(width) is not int or not 1 <= width <= 1_048_576:
        raise ValueError(f"unsupported bit width {width}")
    return (1 << width) - 1


def word(value, width):
    """Accept --sim numbers, --events --known-bits words, or explicit 0b...x bits."""
    full = mask(width)
    if isinstance(value, str) and re.fullmatch("0b[01x]+", value):
        bits = value[2:]
        if len(bits) != width:
            raise ValueError(f"expected exactly {width} binary digits")
        value = dict(value=int(bits.replace("x", "0"), 2),
                     known=int("".join("0" if b == "x" else "1" for b in bits), 2))
    if type(value) is int:
        value = dict(value=value, known=full)
    if (not isinstance(value, dict) or value.keys() != {"value", "known"}
            or any(type(v) is not int or not 0 <= v <= full for v in value.values())
            or value["value"] & ~value["known"]):
        raise ValueError(f"expected a canonical {width}-bit value and known mask")
    return value


def mismatch(message):
    """Read an implicit-sample E_MISMATCH diagnostic, never infer a bit from null."""
    match = re.search(r"\bE_MISMATCH: sample (\d+) phase=(before|after) signal=(\w+) "
                      r"expected=(\d+) actual=(\d+) inputs=", message)
    if not match:
        raise ValueError("expected a numeric --sim E_MISMATCH diagnostic")
    sample, phase, pin, want, got = match.groups()
    return dict(path=pin, sample=int(sample), phase=phase, expected=int(want), actual=int(got))


@dataclass(frozen=True)
class Projection:
    """A single operand's bit relation to the result of an IR operation."""
    kind: str
    operand: int
    result: int
    shift: int = 0

    def project(self, bits, forward):
        width = self.result if forward else self.operand
        if self.kind == "all":  # compare, select or clock/reset
            return mask(width) if bits else 0
        if self.kind == "carry":
            if forward:  # from the lowest selected input up through the carry bit
                return mask(width) & -(bits & -bits)
            return mask(width) & ((1 << bits.bit_length()) - 1)
        shift = self.shift if forward else -self.shift
        return (bits << shift if shift >= 0 else bits >> -shift) & mask(width)


def operands(nodes, root):
    """Walk from an expression root to each ref, preserving each operand position."""
    pending = [(root, ())]
    while pending:
        index, steps = pending.pop()
        node = nodes[index]
        op = node["op"]
        if op == "ref":
            yield node, steps
            continue
        if op == "const":
            continue
        args = node["args"]
        for i in reversed(range(len(args))):
            child = args[i]
            if not 0 <= child < index:
                raise ValueError("expected topologically ordered expression nodes")
            kind, shift = "bits", 0
            if op in ("slice", "bit_at"):
                shift = -node["low"]
            elif op == "cat":
                shift = nodes[args[1]]["width"] if i == 0 else 0
            elif op in ("+%", "-%", "+&", "umul", "smul"):
                # Numeric bit i of a product can depend on either operand's
                # low i+1 bits, including any carries from lower columns.
                kind = "carry"
            elif op in ("==", "!=", "<", "<=", ">", ">=") or (op == "mux" and i == 0):
                kind = "all"
            elif op not in ("mux", "&", "|", "^", "!"):
                raise ValueError(f"unsupported IR operation {op}")
            transfer = Projection(kind, nodes[child]["width"], node["width"], shift)
            pending.append((child, steps + (transfer,)))


@dataclass
class Link:
    source: str
    target: str
    kind: str
    position: dict
    steps: tuple

    def project(self, bits, forward):
        for step in reversed(self.steps) if forward else self.steps:
            bits = step.project(bits, forward)
        return bits


def at(unit, span):
    return dict(file=unit["source"], **span)


class Graph:
    """Canonical names are rooted instance paths. Node numbers stay definition-local."""

    def __init__(self, ir, netmap=None):
        if ir["format"] == "xdl-ir-v1":
            self.top, definitions = ir["module"], {ir["module"]: ir}
        elif ir["format"] == "xdl-project-v1":
            self.top, definitions = ir["top"], ir["definitions"]
        else:
            raise ValueError("expected XDL project or single-definition IR v1")
        self.info = {}
        self._connections = {}
        self.incoming = defaultdict(list)
        self.outgoing = defaultdict(list)
        self.edge = None
        paths = {}
        todo = [(self.top, self.top, ())]
        while todo:
            path, name, parents = todo.pop()
            if name in parents or len(paths) >= 20_000:
                raise ValueError("recursive or oversized hierarchy")
            paths[path] = name
            unit = definitions[name]
            if unit["format"] != "xdl-ir-v1" or unit["latch"] or len(unit["domains"]) > 1:
                raise ValueError("expected combinational or single-clock synchronous IR v1")
            for domain in unit["domains"].values():
                edge = domain["edge"]
                if (edge not in ("rising", "falling") or self.edge not in (None, edge)
                        or (domain["reset"] and domain["reset"]["mode"] != "sync")):
                    raise ValueError("requires a single edge and synchronous or absent reset")
                self.edge = edge
            mapped = netmap["definitions"][name] if netmap is not None else None
            self._unit(path, name, unit, mapped)
            for alias, child in unit.get("instances", {}).items():
                todo.append((f"{path}.{alias}", child["definition"], parents + (name,)))
        if netmap is not None and (netmap["format"] != "xdl-netmap-v1" or netmap["top"] != self.top
                                   or netmap["paths"] != paths or netmap["definitions"].keys() != definitions.keys()):
            raise ValueError("netmap hierarchy differs from IR")
        for key, connection in self._connections.items():
            self.info[key]["driver"] = connection
        if not (self.incoming.keys() | self.outgoing.keys()) <= self.info.keys():
            raise ValueError("unresolved IR connection")

    def _link(self, source, target, kind, position, steps=()):
        arc = Link(source, target, kind, position, steps)
        self.incoming[target].append(arc)
        self.outgoing[source].append(arc)

    def _unit(self, path, name, unit, mapped):
        signals, nodes = unit["signals"], unit["nodes"]
        if mapped is not None and (any(unit[k] != mapped[k] for k in ("source", "module", "parameters"))
                                   or signals.keys() != mapped["signals"].keys()):
            raise ValueError(f"netmap definition differs at {path}")

        def driver(key, kind, index, check):
            node = nodes[index]
            refs = []
            for ref, steps in operands(nodes, index):
                refs.append(ref["signal"])
                self._link(f"{path}.{ref['signal']}", key, kind, at(unit, ref["at"]), steps)
            if check is not None:
                if check.get("actual", check["source"]) != node["at"] or check["references"] != refs:
                    raise ValueError(f"netmap driver differs at {key}")
            return dict(kind=kind, op=node["op"], **at(unit, node["at"]))

        for pin, signal in signals.items():
            if signal["role"] == "instance_output":
                continue  # the child's output already has this path
            key = f"{path}.{pin}"
            info = dict(definition=name, role=signal["role"], width=signal["width"],
                        declaration=at(unit, signal["at"]))
            self.info[key] = info
            meta = mapped["signals"][pin] if mapped is not None else None
            if meta is not None:
                if (meta["lsb"], meta["msb"], meta["source"]) != (0, signal["width"] - 1, signal["at"]):
                    raise ValueError(f"netmap signal differs at {key}")
                info["gates"] = meta["gates"]
            for kind in ("drive", "bind", "next"):
                if kind in signal:
                    check = meta["drivers"][kind] if meta else None
                    info["driver"] = driver(key, kind, signal[kind], check)
            if signal["role"] == "register":
                domain = unit["domains"][signal["domain"]]
                reset = domain["reset"]
                controls = dict(clock=domain["clock"])
                if reset:
                    controls["reset"] = reset["signal"]
                    info["reset"] = dict(active_high=reset["active_high"],
                                         value=nodes[signal["reset_value"]]["value"])
                for kind, control in controls.items():
                    self._link(f"{path}.{control}", key, kind, at(unit, domain["at"]),
                               (Projection("all", 1, signal["width"]),))
            elif signal["role"] == "read_port":
                memory = unit["memories"][signal["memory"]]
                read = memory["read"]
                info["boundary"] = dict(memory=signal["memory"], mode=read["mode"],
                                        read=at(unit, read["at"]), init=memory["initial_sha256"])
                if memory["write"]:
                    info["boundary"]["write"] = at(unit, memory["write"]["at"])
            elif signal["role"] not in ("input", "output", "wire"):
                raise ValueError(f"unsupported role {signal['role']} at {key}")

        for alias, child in unit.get("instances", {}).items():
            for pin, index in child["inputs"].items():
                key = f"{path}.{alias}.{pin}"
                check = mapped["instances"][alias]["pins"][pin] if mapped else None
                self._connections[key] = driver(key, "connect", index, check)
            for pin, control in child["controls"].items():
                key = f"{path}.{alias}.{pin}"
                position = at(unit, child["at"])
                self._link(f"{path}.{control}", key, "control", position)
                self._connections[key] = dict(kind="control", **position)

    def trace(self, path, sample, phase="after", *, expected=None, actual=None, bit=None,
              direction="upstream", history=1, limit=48, edge=None):
        """BFS reports one witness per reached bit and sampling point, not every path."""
        if "." not in path:
            path = f"{self.top}.{path}"
        if path not in self.info:
            raise ValueError(f"unknown signal {path}")
        if direction not in ("upstream", "downstream") or phase not in ("before", "after"):
            raise ValueError("invalid direction or phase")
        if not 1 <= limit <= 4096 or not 0 <= history <= 32 or sample < 1:
            raise ValueError("require limit 1..4096, history 0..32 and positive sample")
        if edge is not None and self.edge != edge:
            raise ValueError(f"expected edge {edge}, IR edge is {self.edge}")
        if self.edge is None and phase == "before":
            raise ValueError("no before-edge sample in a combinational design")
        width = self.info[path]["width"]
        selected = mask(width)
        query = dict(path=path, phase=phase, sample=sample, edge=self.edge)
        if expected is not None or actual is not None:
            want, got = word(expected, width), word(actual, width)
            known = want["known"] ^ got["known"]
            data = (want["value"] ^ got["value"]) & want["known"] & got["known"]
            selected = data | known
            query.update(expected=want, actual=got, data_diff=hex(data), known_diff=hex(known))
            if not selected:
                raise ValueError("no differing bits")
        if bit is not None:
            if not 0 <= bit < width or not selected & (1 << bit):
                raise ValueError(f"bit {bit} is out of range or unchanged")
            selected = 1 << bit
        query["bits"] = hex(selected)
        rows = []
        pending = deque()
        seen = defaultdict(int)
        stops = set()
        forward = direction == "downstream"
        links = self.outgoing if forward else self.incoming

        def visit(name, index, side, bits, parent=None, via=None, reference=None):
            key = (name, index, side)
            bits &= ~seen[key]
            if not bits:
                return
            if index < 1:
                stops.add("initial_state")
                return
            if abs(index - sample) > history:
                stops.add("history")
                return
            if len(rows) >= limit:
                stops.add("limit")
                return
            seen[key] |= bits
            info = self.info[name]
            row = dict(id=len(rows), path=name, sample=index, phase=side, bits=hex(bits),
                       parent=parent, via=via, **info)
            if reference:
                row["reference"] = reference
            if "boundary" in info:
                stops.add("memory")
            if info["role"] == "register" and side == "before":
                row.pop("driver")
                row.pop("reset", None)
                row["state"] = "old"
            rows.append(row)
            pending.append((row, bits))

        visit(path, sample, phase, selected)
        while pending:
            row, bits = pending.popleft()
            name, index, side = row["path"], row["sample"], row["phase"]
            if row["role"] == "register":
                # Only Q survives between samples. Inputs and combinational nodes may change.
                if forward and side == "after":
                    visit(name, index + 1, "before", bits, row["id"], "old")
                if not forward and side == "before":
                    visit(name, index - 1, "after", bits, row["id"], "old")
                    continue
            for link in links.get(name, ()):
                next_side = side
                if self.info[link.target]["role"] == "register":
                    # D and all synchronous controls sample at the same pre-edge instant.
                    if forward and side != "before":
                        continue
                    next_side = "after" if forward else "before"
                other = link.target if forward else link.source
                visit(other, index, next_side, link.project(bits, forward),
                      row["id"], link.kind, link.position)
        return dict(query=query, direction=direction, scope="static_candidates", rows=rows,
                    stopped=sorted(stops))
