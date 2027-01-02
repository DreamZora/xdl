"""Two clock trees, two command paths and one physical AFF, read back from bitread."""
import argparse
from functools import cache
from importlib import import_module
from itertools import product
import json
from pathlib import Path
import struct
import subprocess

from experiments.stage196.harness import Kit, PACK, SOURCE, emit
from experiments.through197.kits.models import check_bundle
from . import artix, xc7_bank as bank, xc7_io as io, xc7_stepdown as step, xc7_transport as packets
from .common import Audit, REVISIONS, check
from .xc7_combined import toggle
from .xray import pads
from .xray.__main__ import compare, tool

HERE = Path(__file__).with_name("xc7-feedback")
db = import_module(".xc7-feedback.readback", __package__)
topology = import_module(".xc7-feedback.topology", __package__)
A5 = "INT_L_X2Y25.IMUX_L9.EE2END0"
SR = "INT_L_X2Y25.BYP_ALT1.EE2END0"
LOOP = "INT_L_X2Y25.IMUX_L0.LOGIC_OUTS_L0"
EVENTS = [(0, 1), (1, 1), (0, 1), (0, 0), (1, 0), (1, 1), (1, 0), (0, 0),
          (1, 0), (0, 0), (0, 1), (1, 1), (1, 0), (0, 0), (1, 0), (0, 1),
          (0, 0), (1, 0), (0, 0), (1, 0), (0, 0)]


def replay(decoded, falling, sync, level, global_clock, pin):
    # Both unknown power-up possibilities must converge at the first sampling
    # edge. A physical INIT never becomes a pre-reset Xumi guarantee.
    bits = int(decoded["table"], 16)
    states = {0, 1}
    expected = last = None
    trace = []
    for i, (clk, command) in enumerate(EVENTS, 1):
        if (last, clk) == (int(falling), int(not falling)):
            expected = level if command else 1 - expected
        if (last, clk) == (int(decoded["falling"]), int(not decoded["falling"])):
            if decoded["sync"] and command:
                states = {decoded["reset"]}
            else:
                states = {bits >> ((q << 2) | (command << 4)) & 1 for q in states}
        observed = next(iter(states)) if len(states) == 1 else None
        check(f"q event {i}", observed, expected)
        last = clk
        trace.append(observed)
    check("feedback sampling", decoded["falling"], falling)
    check("command route", decoded["sync"], sync)
    check("command value", decoded["level"], level)
    check("output", decoded["pin"], pin)
    check("global route", decoded["global_clock"], global_clock)
    return trace


def reconcile(files, report, decoded):
    cells = json.loads(files["circuit.json"])["cells"]
    layout = json.loads(files["layout.json"])
    binding = report["device_bindings"]
    placed = {cell["kind"]: (cell, binding["sites"][n])
              for cell, n in zip(cells, layout["sites"], strict=True)}
    sync, falling, level = decoded["sync"], decoded["falling"], decoded["level"]
    ff = (f"sdff_high_{level}" if sync else "dff") + ("_falling" if falling else "")
    check("placed functions", (len(cells), sorted(placed)), (5, sorted(["lut", ff, "input", "output", "clock"])))
    for kind, pad in (("input", "K17"), ("clock", "L17"), ("output", decoded["pin"])):
        check(kind+" ball", placed[kind][1]["pad"], pad)
    lut, slot = placed["lut"]
    reg, storage = placed[ff]
    check("logic location", slot["name"], io.LOGIC)
    mode = ("preset" if level else "clear") if sync else "plain"
    check("register location", storage["name"], "SLICE_X1Y25.AFF."+mode+("_falling" if falling else "_rising"))
    clk = placed["clock"][0]["outputs"]["O"]
    command = placed["input"][0]["outputs"]["O"]
    q, data = reg["outputs"]["Q"], lut["outputs"]["O"]
    check("AFF inputs", reg["inputs"], dict(CLK=clk, D=data, **({"SRST": command} if sync else {})))
    check("LUT inputs", lut["inputs"], {"I2": q} if sync else {"I2": q, "I4": command})
    check("Q drive", placed["output"][0]["inputs"], {"I": q})
    check("64 physical rows", lut["params"], [int(decoded["table"], 16) >> i & 1 for i in range(64)])

    lookup = {(s["from"], s["index"]): s["name"] for s in binding["switches"]}
    actual = {int(n): sorted(lookup[tuple(hop)] for hop in path)
              for n, path in layout["routes"].items() if path}
    trunk = ["global", "muxed", "BUFGCTRL_X0Y0", "gclk0_return", "gclk0_select"]
    clock_path = trunk if decoded["global_clock"] else ["regional"]
    control = [SR, "INT_L_X2Y25.BYP_ALT4.BYP_BOUNCE1", "INT_L_X2Y25.CTRL_L0.BYP_BOUNCE4"]
    out = ["INT_L_X0Y27.IMUX_L34.NN2END1", "OLOGIC_X0Y27.D1.OQ"] if decoded["pin"] == "M19" else [
        "INT_L_X0Y27.NR1BEG1.NN2END1", "INT_L_X0Y28.IMUX_L34.NR1END1", "OLOGIC_X0Y28.D1.OQ"]
    expected = {
        clk: sorted(["ILOGIC_X0Y26.D.O", "cc_in", *clock_path, "BUFHCE_X0Y8", "leaf",
                     "INT_L_X2Y25.CLK_L0.GCLK_L_B6_WEST"]),
        q: sorted([LOOP, "INT_L_X2Y25.WW2BEG0.LOGIC_OUTS_L0", "INT_L_X0Y25.NN2BEG1.WW2END0", *out]),
        command: sorted(["ILOGIC_X0Y25.D.O", "INT_L_X0Y25.EE2BEG0.LOGIC_OUTS_L18",
                         *(control if sync else [A5])]),
    }
    check("nets and selectors", actual, expected)
    check("timing", report["timing"], "not_verified")
    return dict(clock_switches=len(actual[clk]), command_switches=len(actual[command]),
                q_switches=len(actual[q]), register=ff)


def faults(audit, reader, image, values):
    payload, _ = packets.parse(image)

    def tamper(label, actual, points):
        data = bytes(toggle(reader.inv, payload, *points))
        crc = struct.pack(">I", packets.checksum(data))
        changed = image[:len(packets.HEADER)] + data + image[-24:-20] + crc + image[-16:]
        recovered, _ = packets.parse(changed)
        observed = reader.ones(recovered)
        check("exact data fault", sorted(values ^ observed), sorted(points))

        def verify():
            return replay(reader.decode(observed), False, True, 0, True, "M19")

        audit.reject(label, actual, verify)

    for label, actual, tile, field in [
        ("ZINV_CE", False, db.ROW, db.BUFH+"ZINV_CE"),
        ("ZINV_CE0", False, db.BUFG, db.CTRL+"ZINV_CE0"),
        ("reverse", True, "CLK_BUFG_REBUF_X60Y38",
         "CLK_BUFG_REBUF_R_CK_GCLK0_TOP.CLK_BUFG_REBUF_R_CK_GCLK0_BOT"),
        ("physical INIT", 1, db.SLICE, db.FF+"AFF.ZINI"),
        ("q event 2", None, db.SLICE, db.FF+"CLKINV"),
        ("SLICEL_X1.AFFMUX driver", False, db.SLICE, db.FF+"AFFMUX.O5"),
    ]:
        fields = reader.fields(tile, field)
        tamper(label, actual, {p for p, v in fields.items() if (p in values) != v} or set(fields))

    for mux, replacement in (("IMUX_L0", "EE2END0"), ("WW2BEG0", "LOGIC_OUTS_L8")):
        options = reader.choices(db.INT, mux)
        target = {p for p, v in options[replacement].items() if v}
        old = {p for p, v in options["LOGIC_OUTS_L0"].items() if v}
        tamper(mux+" driver", False, target ^ old)
    tamper("A6LUT[0]", 0, {reader.lut[0]})
    full_column = reader.enables.keys() - values
    check("openXC7 extra enables", len(full_column), 8)
    tamper("REBUF enables", sorted(reader.enables.values()), full_column)


def exercise(kit, work, audit, report):
    @cache
    def read(name):
        return audit.read("xray", "artix7/"+name)

    prior = json.loads((kit.out.parent/"xc7-stepdown/report.json").read_bytes())
    check("previous reader", (prior["revision"], prior["database"], prior["bitread"], prior["status"]),
          (report["revision"], REVISIONS["xray"], step.BITREAD, "pass"))
    part = artix.part_record(read)
    artix.part_id(part)
    grid = json.loads(read("xc7a50t/tilegrid.json"))
    report["io"] = io.topology(audit, read, grid)
    report["clock_and_feedback"] = topology.validate(read, grid)
    reader = db.Decoder(bank.Inventory(bank.addresses(audit)), read, grid)
    owners, other = step.membership(audit, part, reader, read)
    step.adapt(reader, owners)
    source = {SOURCE: (HERE/"device.toml").read_bytes()}
    receipt = report["compile"] = kit.command(kit.out/"compile", source,
                                              "device", "compile", "data", "--out", "out")
    packed = {PACK: (kit.out/"compile/work/out/device.pir.json").read_bytes()}
    reader.inv.records(json.loads(packed[PACK])["device"])
    board = json.loads((HERE/"pins.json").read_bytes())
    check("example exclusions", board["disabled_switches"], ["regional", A5])
    check("example pads", board["pins"], dict(clk="L17", command="K17", q="M19"))
    deliveries = report["deliveries"] = {}
    seen = {}

    def deliver(label, falling=False, sync=True, level=0, global_clock=True, pin="M19", *,
                direct=False, block=(), bad=False):
        folder = kit.out/label
        name = "sync_toggle.xum" if sync else "data_toggle.xum"
        design = (HERE/name).read_text()
        if falling:
            check("clock definition", design.count("rising(clk)"), 1)
            design = design.replace("rising(clk)", "falling(clk)")
        disabled = ["regional" if global_clock else "global", A5 if sync else SR, *block]
        binding = json.dumps(dict(board, pins=dict(board["pins"], q=pin), disabled_switches=disabled))
        parameter = "LEVEL="+str(level)
        inputs = {**(source if direct else packed), name: design, "pins.json": binding}
        reply = kit.command(folder, inputs, "implement", name, "--pins", "pins.json", "--device-data", "data",
                            "--seed", "1", "-P", parameter, "--out", "out", reject=["E_IMPLEMENT"] if bad else [])
        if bad:
            report.setdefault("implementation_errors", {})[label] = reply
            return
        path = folder/"work/out"
        files = {p.name: p.read_bytes() for p in path.iterdir()}
        image = files["image.bit"]
        payload, crc = packets.parse(image)
        tokens = tool(work/"build/bitread", path/"image.bit", work/("feedback-"+label+".frames"))
        record = deliveries[label] = compare(tokens, reader.inv, payload)
        values = reader.ones(pads.from_dump(tokens, reader.inv, payload))
        step.verify_bank(values, owners, other, True)
        decoded = reader.decode(values)
        trace = replay(decoded, falling, sync, level, global_clock, pin)
        stimuli = "".join(json.dumps(dict(inputs=dict(clk=c, command=d)))+"\n" for c, d in EVENTS)
        result = kit.invoke(folder/"events", {name: design, "events.jsonl": stimuli},
                            [name, "-P", parameter, "--events", "events.jsonl", "--engine", kit.engine])
        rows = list(map(json.loads, result.splitlines()))
        check("source execution", rows.pop(), dict(status="ok", events=len(trace), checked=0, engine=kit.engine))
        check("source vs physical", [(r["event"], r["after"]) for r in rows],
              list(enumerate([dict(q=q) for q in trace], 1)))
        check_bundle(reply, files, binding)
        check("exclusions", reply["disabled_switches"], sorted(disabled))
        if not direct:
            check("compiled identity", reply["data_sha256"], receipt["data_sha256"])
        record.update(decoded, trace=trace, bytes=len(image), crc32c=f"{crc:08x}", **reconcile(files, reply, decoded))
        if direct:
            faults(audit, reader, image, values)
        else:
            seen[falling, sync, level, global_clock, pin] = values
        return files

    initial = deliver("example", direct=True)
    for falling, sync, level, global_clock in product((False, True), (True, False), (0, 1), (True, False)):
        name = "-".join(("fall" if falling else "rise", "sr" if sync else "lut", str(level),
                         "global" if global_clock else "regional"))
        deliver(name, falling, sync, level, global_clock)
    deliver("move", pin="M18")
    deliver("no-clock", block=["global"], bad=True)
    deliver("no-feedback", block=[LOOP], bad=True)
    deliver("wrong-output", pin="E18", bad=True)
    restored = deliver("restore")
    for name in ("image.bit", "circuit.json", "layout.json"):
        check("direct/packed restore "+name, restored[name] == initial[name], True)
    check("unique images", len(set(map(frozenset, seen.values()))), 17)
    for sync, level, global_clock in product((True, False), (0, 1), (True, False)):
        rising = seen[False, sync, level, global_clock, "M19"]
        falling = seen[True, sync, level, global_clock, "M19"]
        check("edge edit", sorted(rising ^ falling), sorted(reader.fields(db.SLICE, db.FF+"CLKINV")))
    for falling, sync, global_clock in product((False, True), repeat=3):
        delta = seen[falling, sync, 0, global_clock, "M19"] ^ seen[falling, sync, 1, global_clock, "M19"]
        wanted = (set(reader.fields(db.SLICE, db.FF+"AFF.ZINI", db.FF+"AFF.ZRST")) if sync
                  else {loc for i, loc in enumerate(reader.lut) if i & 16})
        check("command value edit", sorted(delta), sorted(wanted))
    report.update(status="pass", distinct=17, restored=True, start_command=False,
                  board="not_run", timing="not_verified")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("xumi", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("xray", type=Path)
    args = parser.parse_args()
    args.out.mkdir()
    audit = Audit()
    report = dict(revision=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
                  database=REVISIONS["xray"], bitread=step.BITREAD, inputs=audit.inputs,
                  rejections=audit.rejections, status="failed")
    try:
        exercise(Kit(args.xumi, args.out, "interpreter"), args.xray, audit, report)
    except Exception as error:
        report["failure"] = str(error)[:800]
        raise
    finally:
        emit(args.out/"report.json", report)


if __name__ == "__main__":
    main()
