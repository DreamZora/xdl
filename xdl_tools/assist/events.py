"""Backtrack a public IR against supplied clock levels. Never guess a RAM write time."""
from bisect import bisect_right
from collections import defaultdict, deque

from xdl_tools.trace import at, mask, operands


def schedule(domain, rows):
    """Clock history mirrors event semantics. The first level does not create an edge."""
    times, changes = [], []
    previous = remaining = None
    reset = domain["reset"]
    for i, row in enumerate(rows, 1):
        pins = row["inputs"]
        level = pins[domain["clock"]]
        active = (previous is not None and level != previous and
                  domain["edge"] in ("both", "rising" if level else "falling"))
        previous = level
        asserted = reset and pins[reset["signal"]] == reset["active_high"]
        if asserted and (active or reset["mode"] != "sync"):
            remaining = reset["release_stages"]
            action = "reset"
        elif not active:
            continue
        elif remaining:
            remaining -= 1
            action = "release_hold"
        else:
            action = "capture"
        times.append(i)
        changes.append(dict(event=i, edge=active, action=action))
    return times, changes


class EventGraph:
    """Resolve local clock pins through actual control bindings and follow observed events."""

    def __init__(self, ir, rows):
        if ir["format"] == "xdl-ir-v1":
            self.top, units = ir["module"], {ir["module"]: ir}
        elif ir["format"] == "xdl-project-v1":
            self.top, units = ir["top"], ir["definitions"]
        else:
            raise ValueError("unsupported IR format")
        self.count = len(rows)
        self.scopes, self.domains = {}, {}
        clocks = {}
        todo = [(self.top, self.top, {}, ())]
        while todo:
            scope, name, controls, ancestors = todo.pop()
            unit = units[name]
            if name in ancestors or len(self.scopes) >= 20000 or unit["latch"]:
                raise ValueError("recursive, oversized or latch hierarchy")
            self.scopes[scope] = name, unit
            for key, local in unit["domains"].items():
                clock = controls.get(local["clock"], local["clock"])
                reset = local["reset"]
                if reset:
                    pin = reset["signal"]
                    reset = reset | dict(signal=controls.get(pin, pin))
                domain = dict(clock=clock, edge=local["edge"], reset=reset)
                key_clock = (clock, local["edge"], tuple(sorted((reset or {}).items())))
                if key_clock not in clocks:
                    clocks[key_clock] = schedule(domain, rows)
                self.domains[scope, key] = domain, clocks[key_clock]
            for alias, call in unit.get("instances", {}).items():
                bound = {k: controls.get(v, v) for k, v in call["controls"].items()}
                todo.append((scope+"."+alias, call["definition"], bound, ancestors+(name,)))

    def activity(self, event):
        active = []
        for (scope, key), (domain, (times, changes)) in self.domains.items():
            if scope != self.top:
                continue
            i = bisect_right(times, event) - 1
            if i >= 0 and times[i] == event:
                active.append(dict(domain=key, clock=domain["clock"], **changes[i]))
        return active

    def trace(self, path, sample, phase="after", *, bit=None, limit=192, history=1,
              expected=None, actual=None):
        if not 1 <= sample <= self.count or phase not in ("before", "after"):
            raise ValueError("select a supplied event and phase")
        if "." not in path:
            path = self.top+"."+path
        scope, pin = path.rsplit(".", 1)
        width = self.scopes[scope][1]["signals"][pin]["width"]
        selected = mask(width) if None in (expected, actual) else expected ^ actual
        if bit is not None:
            if not 0 <= bit < width:
                raise ValueError("bit outside signal")
            selected = 1 << bit
        queue = deque([(path, sample, phase, selected, 0, None)])
        seen = defaultdict(int)
        rows, stops = [], set()
        while queue:
            node, event, side, bits, depth, parent = queue.popleft()
            key = node, event, side, depth
            bits &= ~seen[key]
            if not bits:
                continue
            seen[key] |= bits
            if len(rows) == limit:
                stops.add("limit")
                break
            scope, pin = node.rsplit(".", 1)
            definition, unit = self.scopes[scope]
            s = unit["signals"][pin]
            role = s["role"]
            row = dict(id=len(rows), parent=parent, path=node, event=event, phase=side,
                       definition=definition, role=role, bits=hex(bits), declaration=at(unit, s["at"]))
            rows.append(row)
            if role == "register":
                domain, (times, changes) = self.domains[scope, s["domain"]]
                row["domain"] = domain
                if event is not None:
                    i = bisect_right(times, event - int(side == "before")) - 1
                    if i < 0:
                        stops.add("initial_state")
                        continue
                    row["update"] = changes[i]
                    if changes[i]["action"] != "capture":
                        row["reset_at"] = at(unit, unit["domains"][s["domain"]]["at"])
                        if "reset_value" in s:
                            row["reset_value"] = unit["nodes"][s["reset_value"]]["value"]
                        continue
                    event, side = times[i], "before"
                if depth > history:
                    stops.add("history")
                    continue
                depth += 1
                kind, index = "next", s["next"]
            elif role == "input":
                if scope == self.top:
                    continue
                scope, alias = scope.rsplit(".", 1)
                unit = self.scopes[scope][1]
                call = unit["instances"][alias]
                if pin in call["controls"]:
                    queue.append((scope+"."+call["controls"][pin], event, side, bits, depth, row["id"]))
                    continue
                kind, index = "connect", call["inputs"][pin]
            elif role == "read_port":
                memory = unit["memories"][s["memory"]]
                write = memory["write"]
                row["boundary"] = dict(memory=s["memory"], mode=memory["read"]["mode"],
                                       read=at(unit, memory["read"]["at"]))
                if memory.get("image"):
                    row["boundary"].update(image=memory["image"], init=at(unit, memory["init_at"]))
                stops.add("memory")
                if not write:
                    continue
                # No address history is available. Only the possible write-data path
                # is useful here. It has no associated event, enable or slot.
                row["boundary"]["write"] = at(unit, write["at"])
                event, side = None, None
                kind, index = "possible_write_data", write["data"]
            elif role == "released":
                stops.add("release_chain")
                continue
            elif role in ("wire", "output"):
                kind = "bind" if role == "wire" else "drive"
                index = s[kind]
            else:
                raise ValueError(f"unsupported event role {role}")
            root = unit["nodes"][index]
            row["driver"] = dict(kind=kind, op=root["op"], **at(unit, root["at"]))
            row["driver_event"] = event
            for ref, steps in operands(unit["nodes"], index):
                value = bits
                for step in steps:
                    value = step.project(value, False)
                if value:
                    queue.append((scope+"."+ref["signal"], event, side, value, depth, row["id"]))
        return dict(path=path, event=sample, phase=phase, active=self.activity(sample),
                    scope="static_candidates", rows=rows, stopped=sorted(stops))


def bit_changes(old, new):
    """Count individual differing bits at identical observation keys."""
    tally = {name: dict(count=0, first=None) for name in ("resolved", "remaining", "introduced")}
    unknown = 0
    for key in dict.fromkeys((*old, *new)):
        a = old.get(key, {}).get("bits", "0x0")
        b = new.get(key, {}).get("bits", "0x0")
        if a is None or b is None:
            unknown += 1
            continue
        a, b = int(a, 16), int(b, 16)
        for group, bits in zip(tally.values(), (a & ~b, a & b, b & ~a)):
            group["count"] += bits.bit_count()
            if bits and group["first"] is None:
                group["first"] = dict(sample=key[0], phase=key[1], signal=key[2], bits=hex(bits))
    return dict(**tally, unknown_observations=unknown)
