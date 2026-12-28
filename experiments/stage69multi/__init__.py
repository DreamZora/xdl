"""Independent bit layout, cold-start oracle and physical-port expectations for 69."""
from pathlib import Path
import json
import subprocess

from ..stage57sta.reference import digest, require
from ..stage64flow import DUT, reference
from ..stage64sta import endpoints

HERE = Path(__file__).resolve().parent
BASE = Path("examples/stage64")
TOP = "BufferedMeter"
DESIGN = [Path("experiments/stage69multi/BufferedMeter.xdl"), "--lib", BASE/"EventQueue.xdl",
          "--lib", Path("examples/stage61/Toggle.xdl"), "--timing", Path("experiments/stage69multi/budgets.xdlt")]
LAYOUTS = {1: ("marker", "q0", "q1", "one"), 2: ("zero", "marker", "one", "q0", "q1")}
PKG = Path("extensions/ihp/sg13g2_v13")
PREVIOUS = PKG.with_name("sg13g2")


def word(layout, count):
    known = value = 0
    for bit, name in enumerate(LAYOUTS[layout]):
        if name in ("zero", "one") or count is not None:
            known |= 1 << bit
            if name == "one" or name.startswith("q") and count & (1 << int(name[1])):
                value |= 1 << bit
    return dict(known=known, value=value)


def simulate(compiler, out, layout):
    events, _ = reference()
    vectors = out/f"layout{layout}.jsonl"
    vectors.write_text("".join(json.dumps(dict(inputs=i | {"spare": n % (1 << (layout+1))})) + "\n"
                               for n, (i, _) in enumerate(events)))
    task = [compiler, *DESIGN, "-P", f"LAYOUT={layout}", "--events", vectors,
            "--known-bits", "--batch-size", "47"]
    output = out/f"layout{layout}.observed"
    with output.open("wb") as stream:
        subprocess.run(task, stdout=stream, check=True, timeout=120)
    lines = output.read_text().splitlines()
    require(json.loads(lines.pop()) == dict(status="ok", events=len(events), checked=0, engine="interpreter"),
            "interpreter did not run to completion")
    counts = set()
    for n, ((_, expected), line) in enumerate(zip(events, lines, strict=True), 1):
        wanted = {name: dict(value=value or 0, known=0 if value is None else (1 << DUT.outputs[name])-1)
                  for name, value in expected.items() if name != "queued"}
        count = expected["queued"]
        counts.add(count)
        wanted["queued"] = word(layout, count)
        require(json.loads(line) == dict(event=n, after=wanted), f"layout {layout} event {n}")
    require(counts == {None, 0, 1, 2, 3}, "missing queue state")
    return dict(events=len(events), cold=word(layout, None), first_reset=word(layout, 0),
                vectors=digest(vectors), outputs=digest(output))


def constants(layout):
    return {f"queued[{i}]": (int(name == "one"), "after_reset" if name == "marker" else "always")
            for i, name in enumerate(LAYOUTS[layout]) if not name.startswith("q")}


def logical(layout, resources, module=None):
    """Apply only the prescribed port permutation to the 64 independent support oracle."""
    pins = {f"queued[{LAYOUTS[layout].index(f'q{bit}')}]": f"queued[{bit}]" for bit in (0, 1)}

    def remap(end):
        if end.startswith("queued["):
            require(end in pins, f"timed padding {end}")
            return pins[end]
        return end

    renamed = [[a, remap(b)] for a, b in resources["pairs"]]
    return endpoints.verify(resources | {"pairs": renamed}, module)


def validate(layout, module, inventory):
    bits = LAYOUTS[layout]
    counts = module["netnames"]["queue.count"]["bits"]
    actual = module["ports"]["queued"]["bits"]
    expect = dict(q0=counts[0], q1=counts[1], marker="0", one="1", zero="0")
    require(actual == [expect[bit] for bit in bits], "wrong queue output bit")
    require(module["netnames"]["marker"]["bits"] == ["0"], "wrong marker")
    unused = set(endpoints.bus("spare", layout+1))
    static = constants(layout)
    meta = inventory["ports"]
    require(inventory["counts"] == dict(timed=14, constant=len(static), unused=len(unused), missing=0),
            "unexpected bit inventory")
    active = {name: clk for clk, names in endpoints.PORTS.items() for name in names
              if not name.startswith("queued[")}
    for index, bit in enumerate(bits):
        if bit.startswith("q"):
            active[f"queued[{index}]"] = "tx_clk"
    require(meta.keys() == active.keys() | unused | static.keys(), "unexpected port bits")
    for label, row in meta.items():
        name, _, index = label.rstrip("]").partition("[")
        bit = int(index or 0)
        port = module["ports"][name]
        status = "constant" if label in static else "unused" if label in unused else "timed"
        value, valid = static.get(label, (None, "not_connected" if label in unused else "always"))
        require((row["clock"], row["direction"], row["bit"], row["status"], row["value"], row["valid_from"])
                == (active.get(label, "tx_clk"), port["direction"], bit, status, value, valid)
                and row["proof"]["net"] == port["bits"][bit], label)
    marker, = inventory["removed_registers"].items()
    name, row = marker
    require(name == "BufferedMeter.marker[0]" and row["value"] == 0 and row["clock"] == "tx_clk"
            and row["reset"] == "tx_rst" and row["active_high"] and row["initial"] == "unknown"
            and row["valid_from"] == "after_reset"
            and meta[f"queued[{bits.index('marker')}]"]["proof"]["register"] == name,
            "wrong reset assumption")
    for port in unused:
        item = meta[port]["proof"]
        require(item["ir_live_uses"] == item["physical_connections"] == 0, port)
