"""Build a private matched window. Never mount the target PNL or image here."""
import json
from pathlib import Path
import re
import tomllib

from frames import check, parse
import check as reference
from predict import predictor
import feedback

STAGES = [f"x3y{1+i//2}z{2+i%2}" for i in range(6)]
SELECT = (7, 8, 10, 11, 15, 16, 17, 19, 20, 22)


def physical_rows():
    locate = predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
    fields = json.loads(Path("/fields.json").read_bytes())
    hand, _ = feedback.project(Path("/hand.pnl").read_text(), parse(Path("/hand.bit").read_bytes(), "hand"),
                               locate, fields, "hand")
    chain = feedback.chain(hand)
    check(all(c.xyz[0] != 3 for c in chain), "calibration column")
    check(chain[0].tables != chain[1].tables and all(c.tables == chain[1].tables for c in chain[2:]),
          "increment signature")
    check(not feedback.replay(hand, "phase", "released", [c.tables for c in chain], 0), "calibration")
    origin = locate("x1y56z0")[0]

    def rows(site, key):
        if site[-1] in "01" and key == "F0":
            return locate(site)
        shift = locate(site[:-1]+"0")[0]-origin
        return [p+shift for p in fields[f"z{site[-1]}_{key}"]]

    return rows, [chain[0].tables]+[chain[1].tables]*5


def toml(value):
    if isinstance(value, dict):
        return "{" + ",".join(f"{name}={toml(v)}" for name, v in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ",".join(map(toml, value)) + "]"
    return json.dumps(value)


class Window:
    def __init__(self, rows):
        self.rows = rows
        self.sites = []
        self.modes = {}
        self.bits = set()

    def write(self, site, key, mask):
        indices = self.rows(site, key)
        check(len(indices) == len(set(indices)) == 16 and self.bits.isdisjoint(indices), "field alias")
        self.bits.update(indices)
        return [dict(bit=p, value=bool(mask >> i & 1)) for i, p in enumerate(indices)]

    def cell(self, name, site, mode, pins, writes, extra=()):
        x, y, _ = map(int, re.fullmatch(r"x(\d+)y(\d+)z(\d+)", site).groups())
        self.modes[name] = mode
        self.sites.append(dict(name=name, mode=name, pins=pins, x=x, y=y,
                               resources=[name, *extra], writes=writes))

    def adder(self, patterns, combined):
        start = 0
        for i, site in enumerate(STAGES):
            size = 4 if i else 3
            wires = [f"q{n}" for n in range(start, start+size)]
            outputs = [f"s{n}" if not combined or n in SELECT else f"d{n}" for n in range(start, start+size)]
            a, q = [[prefix+str(k) for k in range(size)] for prefix in ("data", "sum")]
            mode = dict(role="adder", a=a, sum=q)
            pins = dict(zip(a+q, wires+outputs, strict=True))
            settings = [w for key, mask in patterns[i].items() for w in self.write(site, key, mask)]
            if not i:
                mode["initial"] = True
                settings += self.write("x3y2z0", "F1", 0x00ff)  # auxiliary low sum = NOT D
            else:
                mode["carry_in"] = "cin"
                pins["cin"] = f"carry{i}"
            if i < 5:
                mode["carry_out"] = "cout"
                pins["cout"] = f"carry{i+1}"
            self.cell("segment"+str(i), site, mode, pins, settings, ["helper"] if i == 0 else [])
            start += size
        check(start == 23 and len(self.bits) == 400, "physical increment size")

    def gate(self, name, site, lane, inputs, output, physical, function):
        # Project each observed physical row onto the connected pins. Empty
        # address pins must be immaterial; write both halves in that case.
        letters = "abcde" if site[-1] in "23" else "abcd"
        names = [p for p, _ in inputs]
        check(set(names) <= set(letters), "pin")
        pins = dict(inputs, result=output)
        table = "".join(str(int(function(*[(i >> p) & 1 for p in range(len(inputs))])))
                        for i in range(1 << len(inputs)))
        settings = []
        for bank, key in enumerate("FG" if len(letters) == 5 else "F"):
            mask = 0
            for i in range(16):
                row = i+16*bank
                values = [(row >> letters.index(p)) & 1 for p in names]
                # Hardware has A..E order; the normalized mode uses only the
                # active pins, ordered by the nets of the matched expression.
                index = sum(v << j for j, v in enumerate(values))
                actual = int(physical(*[(row >> j) & 1 for j in range(5)]))
                check(int(table[index]) == actual, "equation differs on unconnected pin")
                mask |= actual << i
            settings.extend(self.write(site, key+str(lane), mask))
        self.cell(name, site, dict(role="fixed", inputs=names, output="result", truth=table), pins, settings)

    def feedback(self, table):
        def comparison(name, site, lane, start, target, qualifier=None):
            args = [(p, "q"+str(start+i)) for i, p in enumerate("abcd")]
            if qualifier:
                args.append(("e", qualifier))

            def matches(a, b, c, d, e=1):
                return a+2*b+4*c+8*d == target and (not qualifier or e)

            self.gate(name, site, lane, args, name, matches, matches)

        comparison("nibble", "x3y2z0", 0, 2, 15)
        comparison("ten", "x3y2z1", 0, 10, 3)
        comparison("middle", "x2y2z2", 0, 6, 5, "ten")
        comparison("eighteen", "x2y3z2", 1, 18, 6)
        comparison("upper", "x2y3z2", 0, 14, 14, "eighteen")
        self.gate("bottom", "x2y2z3", 0,
                  list(zip("abcde", ["q0", "q1", "q22", "nibble", "middle"])), "bottom",
                  lambda a, b, c, d, e: a & b & c & d & e, lambda *vs: all(vs))
        self.gate("terminal", "x2y2z3", 1, [("c","bottom"), ("d","upper")], "tick",
                  lambda a, b, c, d, e: c & d, lambda x, y: x & y)
        self.gate("toggle", "x2y2z0", 0, [("d","lit"), ("c","tick")], "lit_next",
                  lambda a, b, c, d, e: c ^ d, lambda x, y: x ^ y)
        self.gate("invert", "x2y1z2", 0, [("d","lit")], "pad_next",
                  lambda a, b, c, d, e: not d, lambda x: not x)
        # Only the reset and clock model supplies the actual Q positions.
        for i in SELECT:
            reg, = [s for s in table["sites"] if s["mode"] == "clear" and s["pins"]["data"] == f"d{i}"]
            site, lane = re.fullmatch(r"(x\d+y\d+z\d)q(\d)_clear", reg["name"]).groups()
            self.gate(f"clear{i}", site, lane, [("d", f"s{i}"), ("c", "tick")], f"d{i}",
                      lambda a, b, c, d, e: d and not c, lambda x, y: x and not y)
        check(len(self.bits) == 816, "table coverage")

    def emit(self, name, table, cases):
        folder = Path("/model", name)
        folder.mkdir()
        controls = {w["bit"] for s in table["sites"] for w in s.get("writes", [])}
        table["sites"].extend(self.sites)
        table["modes"].update(self.modes)
        table["resources"] = sorted({r for site in table["sites"] for r in site["resources"]})
        nodes = {v for s in table["sites"] for v in s["pins"].values()}
        for edge in table.get("switches", []):
            nodes.update((edge["from"], edge["to"]))
            controls.update(w["bit"] for w in edge["writes"])
        check(len(controls) == (120 if name == "divider" else 0) and self.bits.isdisjoint(controls),
              "clock and reset overlap")
        table["wires"] = sorted(nodes)
        table["revision"] = name+"-observation-1"
        table["requires"].append("adder")
        with (folder/"device.toml").open("x") as out:
            for k, value in table.items():
                print(k+"="+toml(value), file=out)
        for case, value in cases.items():
            with (folder/(case+".json")).open("x") as dst:
                json.dump(value, dst)
        return dict(sites=len(table["sites"]), wires=len(nodes), tables=len(self.bits)//16,
                    absolute=len(self.bits)+len(controls), requests=len(cases))


def make():
    rows, signature = physical_rows()
    state = tomllib.loads(Path("/state/device.toml").read_text())
    table = dict(schema=2, part="observed_increment", package="internal_pins", bits=state["bits"],
                 requires=["frames"], recipe=state["recipe"], sites=[],
                 modes={k: state["modes"][k] for k in ("entry", "exit")})
    pads = {}
    for i in range(23):
        for role, label, mode in (("q", "count", "entry"), ("s", "result", "exit")):
            wire = role+str(i)
            pads[f"{label}[{i}]"] = wire
            table["sites"].append(dict(name=wire, mode=mode, pins=dict(p=wire), x=0, y=i,
                                       pad=wire, resources=[wire]))
    first = Window(rows)
    first.adder(signature, False)
    result = dict(increment=first.emit("increment", table, dict(base=dict(
        part=table["part"], package=table["package"], pins=pads))))
    window = Window(rows)
    window.adder(signature, True)
    window.feedback(state)
    state["sites"] = [s for s in state["sites"] if s["name"] not in ("tick", "toggle", "invert")
                      and not re.fullmatch(r"d\d+", s["name"])]
    cases = {}
    for case in ("base", "half", "column", "two", "all", "restore"):
        pins = json.loads(Path("/state", case+".json").read_bytes())
        pins["pins"] = {n: p for n, p in pins["pins"].items() if n != "tick" and not n.startswith("d[")}
        cases[case] = pins
    result["divider"] = window.emit("divider", state, cases)
    return result


if __name__ == "__main__":
    print(json.dumps(make(), indent=2))
