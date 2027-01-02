"""Exercise public physical features on both extracted kits, using only explicit inputs."""
from argparse import ArgumentParser
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import traceback

from experiments.evidence_output import new_report, save_report
from experiments.stage133bind.sandbox import isolate
from experiments.stage175.native.verify import require
from experiments.stage187.adder.check import adders
from experiments.stage187.adder_entry.check import adder_entry
from experiments.stage188.reachable.check import reachable
from experiments.stage189.edges.check import edges
from experiments.stage189.egress import egress
from experiments.stage190.reset.controls.check import register_controls
from experiments.stage190.reset.mixed.check import mixed_controls
from experiments.stage190.reset.output_shadow.check import output_shadow
from .constants import constant_exits
from .models import DEMO, EXPERIMENTS, check_bundle, invoke

DEVICE = "data/device.toml"


def inputs(folder, top, *, part="device.toml", pins="pins.json", extra=()):
    return {DEVICE: (folder / part).read_bytes(), "pins.json": (folder / pins).read_bytes(),
            **{Path(p).name: (folder / p).read_bytes() for p in (top, *extra)}}


def changed(files, key, before, after, count=1):
    original = files[key]
    require(before in original and before != after, (key, before))
    return {**files, key: original.replace(before, after, count)}


def build(exe, files, *flags, error=None):
    (top,) = [name for name in files if name.endswith(".xum")]
    result = invoke(exe, files, "implement", top, "--device-data", "data", "--pins", "pins.json",
                    *flags, "--out", "out", error=error)
    if error:
        return result
    receipt, products = result
    check_bundle(receipt, products, files["pins.json"])
    if "--opt" in flags:
        require(receipt["optimization"]["opt"] == flags[flags.index("--opt") + 1]
                and receipt["timing_analysis"]["scenarios"]["status"] == "met", top)
    return receipt, products


def scarce(exe):
    d = EXPERIMENTS / "stage187/logic/scarce"
    test = inputs(d, "compare.xum")
    first = None
    cases = []
    for key in (3, 0, 2, 1, 4, 3):
        report, files = build(exe, test, "-P", f"KEY={key}", "--seed", "1")
        image = files["image.bit"]
        require(len(image) == 2 and int.from_bytes(image, "little") == 1 << key, (key, image))
        cells = json.loads(files["circuit.json"])["cells"]
        layout = json.loads(files["layout.json"])
        sites = report["device_bindings"]["sites"]
        bound = {sites[i]["name"]: c for i, c in zip(layout["sites"], cells, strict=True)}
        require(len(bound) == len(cells) == 31 and not any(layout["routes"].values()), key)
        require(bound["ten"]["kind"] == "lut" and report["resources"]["lut"] == 1, key)
        require(bound["ten"]["inputs"] == {f"I{i}": bound[f"q{i+10}"]["outputs"]["O"]
                                            for i in range(4)}, key)
        if first is None:
            first = files
        elif key == 3:
            require(files == first, "restoration")
        cases.append(dict(key=key, image=image.hex(), mapping=report["mapping"]))
    broken = changed(test, DEVICE, b',e="ten"', b',e="nibble"')
    build(exe, broken, error="E_IMPLEMENT")
    require(build(exe, test, "-P", "KEY=3", "--seed", "1")[1] == first, "wiring recovery")
    # Use the same comparator with live state, ten masks and two LED paths.
    system = inputs(d / "feedback", EXPERIMENTS / "stage197/tdcarry/divider.xum")
    combined = []
    for key in (3, 0, 2, 1, 3):
        report, files = build(exe, system, "-P", f"KEY={key}", "--seed", "1")
        image = files["image.bit"]
        require(image == (1 << key).to_bytes(2, "little"), key)
        cells = json.loads(files["circuit.json"])["cells"]
        layout = json.loads(files["layout.json"])
        sites = report["device_bindings"]["sites"]
        bound = {sites[i]["name"]: c for i, c in zip(layout["sites"], cells, strict=True)}
        require(len(bound) == len(cells) == 79 and not any(layout["routes"].values()), key)
        enable = bound["terminal"]["outputs"]["O"]
        require(bound["pad"]["inputs"]["EN"] == enable == bound["toggle"]["inputs"]["I1"], key)
        masks = [c for c in cells if c["kind"] == "truth:0100"]
        require(len(masks) == 10 and all(c["inputs"]["I1"] == enable for c in masks), key)
        combined.append(dict(key=key, image=image.hex(), mapping=report["mapping"]))
    build(exe, system, "-P", "KEY=4", error="E_CONSTRAINT")
    return dict(cases=cases, wrong_source="E_IMPLEMENT", restored=True,
                combined=combined, missing_clear="E_CONSTRAINT")


def fracture(exe):
    d = EXPERIMENTS / "stage187/fracture"
    shared = inputs(d, "shared.xum", part="part/device.toml")
    split = inputs(d, "split.xum", part="part/device.toml")
    _, first = build(exe, split, "--opt", "balanced-2")
    bad = changed(split, "split.xum", b"a & b", b"a & i")
    rejected = build(exe, bad, error="need 9 distinct signals")
    require("8 input wires" in rejected, rejected)
    # Low bank: parity of the five input bits. Upper bank: complement for
    # parity of six, or only its last row set for the split AND function.
    result = {}
    for label, files, expected in (("shared", shared, "6996966996696996c0"),
                                   ("split", split, "6996966900000001d0")):
        report, products = build(exe, files, "--opt", "balanced-2")
        require(report["resources"]["lut"] == 2 and "-paired-" in report["mapping"], label)
        result[label] = products["image.bit"].hex()
        require(result[label] == expected, result)
    require(products == first, "split mode did not recover")
    return dict(images=result, rejected=rejected)


def pfb(exe):
    d = EXPERIMENTS / "stage188/eg4"
    original = inputs(d, "pair.xum", extra=["rows.hex"])
    flags = ("--image", "DATA=rows.hex", "--opt", "area-3")
    shut = changed(original, DEVICE, b"[{bit=202,value=true}]",
                   b"[{bit=202,value=true},{bit=194,value=false}]")
    denied = build(exe, shut, *flags, error="bit 194")
    overlap = changed(original, "pair.xum", b"!(we | previous)", b"we | previous")
    collision = build(exe, overlap, *flags, error="exclusive")
    report, delivery = build(exe, original, *flags)
    expected = "084c2a6e195d3b7f d000000000000000 1ee1e11ee11e1ee1 ff3e"
    image = delivery["image.bit"]
    require(image == bytes.fromhex(expected), image.hex())
    reasons = [r["reason"] for r in report["optimization"]["search_conflicts"]
               if r["mapping"] == report["mapping"]]
    require(all(any(owner in r for r in reasons) for owner in ("storage", "write_control")), reasons)
    ram = "ram_hold_16x4:we-high:mask-none"
    require(report["resources"][ram] == 1, report["resources"])
    return dict(image=image.hex(), ram=ram, conflicts=reasons, blocked=denied, overlap=collision)


def reset(exe):
    source = inputs(EXPERIMENTS / "stage190/reset", "toggle.xum")
    wrong = changed(source, DEVICE, b"active_high=false", b"active_high=true")
    rejected = build(exe, wrong, error="adff_low_1")
    high = changed(source, "toggle.xum", b"bit = 0", b"bit = 1")
    images = []
    for files, control in ((source, 0x56), (high, 0x76), (source, 0x56)):
        report, delivery = build(exe, files)
        image = delivery["image.bit"]
        require(image in (bytes([0xe5, control]), bytes([0xda, control]))
                and report["resources"]["adff_low_1"] == 2, image.hex())
        images.append(image.hex())
    require(images[0] == images[-1], images)
    return dict(images=images, rejected=rejected)


def feedback(exe):
    original = inputs(EXPERIMENTS / "stage190/products/chain", "fft_pair.xum",
                      extra=["fft_pair.xumt"])
    period = b"acc.feedback_period_ps = 7000"
    bad = changed(original, DEVICE, period, b"acc.feedback_period_ps = 9991")
    flags = ("--timing", "fft_pair.xumt", "--opt", "timing-2")
    rejected = build(exe, bad, *flags, error="feedback_period")
    images = []
    for accumulate, expected, margins in (("false", "5f", []), ("true", "7f", ["2990"])):
        report, delivery = build(exe, original, *flags, "-P", f"ACCUMULATE={accumulate}")
        image = delivery["image.bit"].hex()
        checks = report["timing_analysis"]["scenarios"]["corners"]["demo"]["checks"]
        observed = [r["slack_ps"] for r in checks if r["check"] == "feedback_period"]
        require(image == expected and observed == margins, (image, observed))
        images.append(dict(bytes=image, feedback_ps=observed))
    return dict(images=images, rejected=rejected)


def truncated(exe):
    source = inputs(EXPERIMENTS / "stage190/products/quad", "quad.xum")
    _, first = build(exe, source)
    shifted = changed(source, "quad.xum", b"slice(product, 11, 0)", b"slice(product, 12, 1)")
    rejected = dict(mixed=build(exe, source, "-P", "MAIN=true", error="configuration bit 4"),
                    shifted=build(exe, shifted, error="E_IMPLEMENT"),
                    timing=build(exe, source, "--opt", "area-2", error="no eligible candidate"))
    images = []
    for sign, expected, flags in (("s", 0x101e806, ("-P", "MAIN=true", "-P", "SMALL=true")),
                                  ("u", 0xf41e11806, ())):
        report, delivery = build(exe, source, *flags)
        # Fixed wiring. Recover all four results without looking at the netlist.
        byte, = delivery["image.bit"]
        require(byte & 0xef == 0x0f, byte)

        def operand(bits, width):
            return bits - (1 << width) if byte & 16 and bits >> (width - 1) else bits

        value = 0
        for lane, (a, b) in enumerate(((2, 3), (8, 3), (15, 15), (127, 63))):
            aw, bw, width = (7, 6, 12) if lane == 3 else (4, 4, 8)
            product = operand(a, aw) * operand(b, bw)
            value |= product % (1 << width) << (8 * lane)
        require(value == expected, (byte, value, expected))
        cells = json.loads(delivery["circuit.json"])["cells"]
        pads = {c["name"]: c["outputs"]["O"] for c in cells if c["kind"] == "input"}
        sinks = {c["name"]: c["inputs"]["I"] for c in cells if c["kind"] == "output"}
        lanes = [c for c in cells if c["kind"].startswith("product:")]
        require(len(cells) == 77 and len(lanes) == 4 and report["timing"] == "not_verified", report)
        for i in range(4):
            aw, bw, width = (7, 6, 12) if i == 3 else (4, 4, 8)
            kind = f"product:{sign}{aw}x{sign}{bw}" + ("+low12" if i == 3 else "")
            require(report["resources"][kind] == (1 if i == 3 else 3), kind)
            inputs_by_pin = {f"{port.upper()}{j}": pads[f"{port}[{4*i+j}]"]
                             for port, size in (("a", aw), ("b", bw)) for j in range(size)}
            outputs = {f"Q{j}": sinks[f"q[{8*i+j}]"] for j in range(width)}
            lane, = [c for c in lanes if c["outputs"] == outputs]
            require(lane["kind"] == kind and lane["inputs"] == inputs_by_pin, lane)
        images.append(dict(image=delivery["image.bit"].hex(), result=hex(value)))
    require(delivery["image.bit"] == first["image.bit"], "unsigned lanes did not recover")
    return dict(images=images, rejected=rejected)


def banks(exe):
    d = EXPERIMENTS / "stage190/storage"
    old = inputs(d, "examples/tensor.xum", pins="examples/pins.json", extra=["examples/weights.hex"])
    new = changed(old, "tensor.xum", b"read_old", b"read_new")
    gap = changed(old, DEVICE, b",s=3,t=3}", b",s=3}", -1)
    flags = ("--image", "DATA=weights.hex", "--opt")
    rejected = build(exe, gap, *flags, "timing-3", error="missing hold")
    images = []
    for source, opt, expected in ((old, "timing-3", "953c0e"), (new, "area-3", "953c07"),
                                  (old, "area-3", "953c06")):
        report, delivery = build(exe, source, *flags, opt)
        image = delivery["image.bit"].hex()
        timing = report["timing_analysis"]["scenarios"]
        outputs = [r["slack_ps"] for r in timing["corners"]["bench"]["checks"]
                   if r["check"] == "setup" and r["path"]["class"] == "output"]
        require(image == expected and timing["checks"] == 56
                and outputs == (["880"] if image.endswith("0e") else ["280"]) * 4,
                (image, timing["checks"], outputs))
        images.append(dict(bytes=image, opt=opt, output_setup_ps=outputs, checks=timing["checks"]))
    return dict(images=images, rejected=rejected)


def enabled(exe):
    from experiments.stage191.initialization import decode

    files = inputs(EXPERIMENTS / "stage190/storage/enabled", "enabled.xum", extra=["rows.hex"])
    flags = ("--image", "DATA=rows.hex")
    report, first = build(exe, files, *flags)
    denied = build(exe, changed(files, "enabled.xum", b"en & !we", b"en"), *flags,
                   error="cannot prove exclusive read/write")
    _, bundle = build(exe, files, *flags)
    require(first == bundle, "enable rollback")
    image = bundle["image.bit"]
    initial = decode(image)
    require(initial == [1,256] + [0]*508 + [512,131072], "sparse contents")
    # EN, WE, address, data. Infer expected values from the byte stream
    # and published port roles, never the producer's internal control logic.
    cycles = [(1,0,511,0), (0,1,511,3), (1,0,511,0), (1,1,511,3),
              (1,0,511,0), (1,0,0,0), (0,0,510,0), (1,0,510,0)]
    def replay(controls):
        words = initial.copy()
        trace, q = [], None
        for en, we, row, data in cycles:
            active, writing = controls(en, we)
            if active:
                if writing:
                    words[row] = data
                else:
                    q = words[row]
            trace.append(q)
        return trace

    values = replay(lambda e,w: (e,w))
    require(values == [131072]*4 + [3,1,1,512], values)
    require(replay(lambda e,w: (1,w))[2] == 3 and replay(lambda e,w: (w,e))[0] is None, "faults")
    events = []
    before = None
    for (en, we, addr, data), after in zip(cycles, values, strict=True):
        pins = dict(en=en, we=we, addr=addr, data=data)
        for clk, q in enumerate((before, after)):
            events.append(dict(inputs=dict(clk=clk, **pins), expect=dict(value=q)))
        before = after
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        for path in ("enabled.xum", "rows.hex"):
            (root / path).write_bytes(files[path])
        run = subprocess.run([*isolate(exe, root), "/xumi", "enabled.xum", *flags, "--events", "-"],
                             capture_output=True, text=True, timeout=60,
                             input="".join(json.dumps(row) + "\n" for row in events))
    require(run.returncode == 0, run.stderr)
    summary = json.loads(run.stdout.splitlines()[-1])
    require(summary["checked"] == summary["events"] == 16 and summary["status"] == "ok", summary)
    cells = json.loads(bundle["circuit.json"])["cells"]
    ram, = [c for c in cells if c["kind"] not in {"input", "clock", "output"}]
    require(len(cells) == 49 and ram["kind"] == "ram_hold_512x18:we-high:mask-none"
            and report["switches"] == 0, report["resources"])
    pins = {c["name"]: c["outputs"]["O"] for c in cells if c["kind"] in ("input", "clock")}
    outgoing = {c["name"]: c["inputs"]["I"] for c in cells if c["kind"] == "output"}
    incoming = dict(CLK=pins["clk"], EN=pins["en"], WE=pins["we"])
    for prefix, port, width in (("D", "data", 18), ("A", "addr", 9)):
        incoming.update({f"{prefix}{i}":pins[f"{port}[{i}]"] for i in range(width)})
    require(incoming == ram["inputs"] and ram["outputs"] == {f"Q{i}":outgoing[f"value[{i}]"] for i in range(18)},
            "RAM port wiring")
    return dict(resources=report["resources"], inputs=incoming, image=image.hex(),
                replay=values, events=summary, rejected=denied)


def power_up(exe):
    d = EXPERIMENTS / "stage190/storage"
    known = inputs(d, "examples/tensor.xum", pins="examples/pins.json")
    unknown = changed(known, "tensor.xum", b" init DATA", b"")
    errors = [build(exe, unknown, error="uninitialized bits")]
    zeros = {**known, "zeros.hex": b"0\n0\n0\n0\n"}
    flags = ("--image", "DATA=zeros.hex", "--opt", "area-3")
    _, first = build(exe, zeros, *flags)
    require(first["image.bit"] == bytes.fromhex("00 00 06"), "missing zero initialization")
    raw = known[DEVICE].replace(b"bits = 24", b"bits = 8").replace(b"[0, 3]", b"[0, 1]")
    raw = raw.replace(b"ones = [16]", b"ones = [0]").replace(b"base = 0\n", b"").replace(b"base = 8\n", b"")
    raw = raw.replace(b"init = {offsets=[7,3,6,2,5,1,4,0]}", b'init = {power_up="unknown"}')
    for i in range(4):
        raw = raw.replace(f"bit={16+i}".encode(), f"bit={i}".encode())
    errors.append(build(exe, {**zeros, DEVICE: raw}, *flags, error="no matching memory"))
    unconfigured = {**unknown, DEVICE: raw}
    errors.append(build(exe, changed(unconfigured, DEVICE, b",s=3,t=3}", b",s=3}", -1),
                        "--opt", "area-3", error="missing hold"))
    # Read and write row zero twice, then sample another row before and
    # after a full write. A disabled read keeps the previous observation.
    cycles = [(1,0,1,0,6,10), (1,0,1,0,5,5), (1,0,1,0,0,0),
              (1,3,0,0,0,0), (0,0,1,3,3,15), (1,3,0,0,0,0)]
    def replay(forward):
        words = [(0,0)] * 4
        q = (0,0)
        trace = []
        for re, rd, we, wr, data, mask in cycles:
            prior = words[rd]
            if we:
                value, valid = words[wr]
                words[wr] = (value & ~mask | data & mask, valid | mask)
            if re:
                q = words[rd] if forward else prior
            trace.append(q)
        return trace

    results = []
    for name, opt, control in (("read_old","area-3",6), ("read_old","timing-3",14), ("read_new","area-3",7)):
        files = unconfigured if name == "read_old" else changed(unconfigured, "tensor.xum", b"read_old", b"read_new")
        report, delivery = build(exe, files, "--opt", opt)
        mode, = delivery["image.bit"]
        # A flipped timing-3 mode byte (0x0f) is not a legal physical
        # mode. Inject the semantic fault in the read mux, not the codec.
        require(mode in (6, 7, 14) and mode == control, mode)
        forward = bool(mode & 1)
        trace = replay(forward)
        expected = [(0,0),(2,10)] if name == "read_old" else [(2,10),(7,15)]
        require(trace == expected + [(7,15),(0,0),(0,0),(3,15)]
                and replay(not forward)[0] != trace[0], trace)
        events = []
        for re, rd, we, wr, data, mask in cycles:
            events.extend(dict(inputs=dict(clk=c, re=re, rd=rd, we=we, wr=wr, d=data, mask=mask))
                          for c in (0, 1))
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tensor.xum").write_bytes(files["tensor.xum"])
            run = subprocess.run([*isolate(exe, root), "/xumi", "tensor.xum", "--events", "-", "--known-bits"],
                                 capture_output=True, text=True, timeout=60,
                                 input="".join(json.dumps(row) + "\n" for row in events))
        require(run.returncode == 0, run.stderr)
        rows = list(map(json.loads, run.stdout.splitlines()))
        require(rows.pop()["events"] == len(events), rows)
        observed = [sample["after"]["q"] for sample in rows]
        ticks = [dict(value=v, known=k) for v,k in trace]
        require(observed[1::2] == ticks and observed[::2] == [dict(value=0, known=0)] + ticks[:-1], observed)
        banks = [c for c in json.loads(delivery["circuit.json"])["cells"] if c["kind"].startswith("ram_")]
        require(len(banks) == 2 and all(c["kind"].endswith(":power-up-unknown") and not c["params"] for c in banks)
                and report["timing_analysis"]["scenarios"]["checks"] == 56, banks)
        results.append(dict(behavior=name, profile=opt, image=delivery["image.bit"].hex(), observed=observed))
    _, restored = build(exe, zeros, *flags)
    require(restored == first, "zero image was not restored")
    return dict(runs=results, explicit_zero=restored["image.bit"].hex(), rejected=errors)


def split_events(image):
    # Fixed wires: the only mode bit enables the bank. Read and write offsets
    # address one flat bit string, independently of the source's lane mux.
    require(len(image) == 1153 and image[-1] == 1, (len(image), image[-1:]))
    bits = int.from_bytes(image[:-1], "little")
    # re, rd, we, wr, data, mask, expected output after the rising edge
    cycles = [(1, rd, 0, 511, 0, 0x3ffff, (rd // 2) ^ (0x12d if rd % 2 else 0x0b6))
              for rd in reversed(range(1024))]
    cycles.extend([
        (1, 1023, 1, 511, 0x00200, 0x00300, 0x0d2),
        (1, 1022, 0, 511, 0x00000, 0x3ffff, 0x049),
        (1, 1023, 0, 511, 0x00000, 0x3ffff, 0x0d3),
        (0,    0, 1, 511, 0x20000, 0x3ffff, 0x0d3),
        (1, 1023, 1, 511, 0x3ffff, 0x00000, 0x100),
        (1, 1022, 0, 511, 0x00000, 0x3ffff, 0x000),
    ])
    held = None
    events = []
    for cycle, (re, rd, we, wr, d, mask, expected) in enumerate(cycles, 1):
        pins = dict(re=re, rd=rd, we=we, wr=wr, d=d, mask=mask)
        events.append(dict(inputs=dict(clk=0, **pins), expect=dict(q=held)))
        if re:
            held = (bits >> (9 * rd)) & 0x1ff
        if we:
            bits = (bits & ~(mask << (18 * wr))) | ((d & mask) << (18 * wr))
        require(held == expected, ("image readback", cycle, pins, expected, held))
        events.append(dict(inputs=dict(clk=1, **pins), expect=dict(q=expected)))
    return events


def asymmetric(exe):
    source = inputs(EXPERIMENTS / "stage190/storage/asymmetric", "split.xum", extra=["rows.hex"])
    flags = ("--image", "DATA=rows.hex", "--opt", "area-3")
    _, first = build(exe, source, *flags)
    width = changed(source, DEVICE, b"read_width = 9", b"read_width = 8")
    rejected = build(exe, width, *flags, error="read_width")
    wrong = changed(source, "split.xum", b"next lane = re", b"next lane = we")
    unsynced = build(exe, wrong, *flags, error="no matching memory geometry")
    report, restored = build(exe, source, *flags)
    image = restored["image.bit"]
    require(image == first["image.bit"], "narrow read image changed after recovery")
    events = split_events(image)
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name in ("split.xum", "rows.hex"):
            (root / name).write_bytes(source[name])
        result = subprocess.run([*isolate(exe, root), "/xumi", "split.xum", "--image", "DATA=rows.hex",
                                 "--events", "-"], capture_output=True, text=True, timeout=60,
                                input="".join(json.dumps(e) + "\n" for e in events))
    require(result.returncode == 0, result.stderr)
    samples = list(map(json.loads, result.stdout.splitlines()))
    summary = samples.pop()
    require(summary == dict(engine="interpreter", events=2060, checked=2060, status="ok"), summary)
    for i, (stimulus, sample) in enumerate(zip(events, samples, strict=True), 1):
        require(sample == dict(event=i, after=stimulus["expect"]), (i, stimulus, sample))
    # Cross-check the delivered circuit only after decoding the independent image.
    cells = json.loads(restored["circuit.json"])["cells"]
    ram, = [c for c in cells if c["kind"] not in ("input", "output", "clock")]
    require(ram["kind"].startswith("ram_") and len(cells) == 68 and report["switches"] == 0,
            report["resources"])
    pads = {c["name"]: c["outputs"]["O"] for c in cells if c["kind"] in ("input", "clock")}
    sinks = {c["name"]: c["inputs"]["I"] for c in cells if c["kind"] == "output"}
    incoming = dict(RCLK=pads["clk"], WCLK=pads["clk"], RE=pads["re"], WE=pads["we"])
    for bus, port, width in (("R", "rd", 10), ("W", "wr", 9), ("D", "d", 18), ("M", "mask", 18)):
        incoming.update({f"{bus}{i}": pads[f"{port}[{i}]"] for i in range(width)})
    require(ram["inputs"] == incoming, ram["inputs"])
    require(ram["outputs"] == {f"Q{i}": sinks[f"q[{i}]"] for i in range(9)}, ram["outputs"])
    timing = report["timing_analysis"]["scenarios"]
    outputs = [r["slack_ps"] for r in timing["corners"]["bench"]["checks"]
               if r["check"] == "setup" and r["path"]["class"] == "output"]
    require(timing["checks"] == 136 and outputs == ["280"] * 9, (timing["checks"], outputs))
    return dict(image=image.hex(), memory=ram["kind"], replay=summary,
                tail=[s["after"]["q"] for s in samples[1::2][-6:]],
                checks=timing["checks"], output_setup_ps=outputs, bad_width=rejected, bad_lane=unsynced)


def noncolliding(exe):
    old = inputs(EXPERIMENTS / "stage190/storage/noncolliding", "split.xum", extra=["rows.hex"])
    new = changed(old, "split.xum", b"read_old", b"read_new")
    flags = ("--image", "DATA=rows.hex", "--opt", "area-3")
    results = {}
    for label, source in (("read_old", old), ("read_new", new)):
        overlap = changed(source, "split.xum", b"!re", b"re")
        rejected = build(exe, overlap, *flags, error="cannot exclude same-word collision")
        report, delivery = build(exe, source, *flags)
        image = delivery["image.bit"]
        require(image == bytes.fromhex("a9 74 01"), (label, image.hex()))
        # One pad drives RE and active-low WE. No value is assumed for a
        # collision: every edge either reads two bits or writes four.
        bits = int.from_bytes(image[:2], "little")
        cycles = [(1, rd, rd // 2, 0, 15) for rd in range(8)]
        cycles.extend([(0, 4, 3, 8, 10), (1, 7, 3, 0, 15), (1, 6, 3, 0, 15),
                       (0, 7, 3, 0, 0), (1, 7, 3, 0, 15), (1, 6, 3, 0, 15)])
        q = None
        trace = []
        for re, rd, wr, data, mask in cycles:
            if re:
                q = (bits >> (2 * rd)) & 3
            else:
                bits = (bits & ~(mask << (4 * wr))) | ((data & mask) << (4 * wr))
            trace.append(q)
        require(trace == [1, 2, 2, 2, 0, 1, 3, 1, 1, 3, 1, 1, 3, 1], (label, trace))

        cells = {c["name"]: c for c in json.loads(delivery["circuit.json"])["cells"]}
        ram = cells["rows"]
        require(len(cells) == 18 and ram["kind"] == "ram_collision_undefined_4x4:we-low:mask-high:read-2"
                and ram["inputs"]["RE"] == ram["inputs"]["WE"] == cells["re"]["outputs"]["O"],
                (label, ram))
        timing = report["timing_analysis"]["scenarios"]
        checks = timing["corners"]["bench"]["checks"]
        enables = sorted((r["pin"], r["check"]) for r in checks if r["pin"] in ("RE", "WE"))
        outputs = [r["slack_ps"] for r in checks
                   if r["check"] == "setup" and r["path"]["class"] == "output"]
        require(timing["checks"] == 38 and outputs == ["280", "280"]
                and enables == [("RE", "hold"), ("RE", "setup"), ("WE", "hold"), ("WE", "setup")],
                (label, timing["checks"], outputs, enables))
        results[label] = dict(image=image.hex(), trace=trace, rejected=rejected, checks=timing["checks"],
                              enables=enables, output_setup_ps=outputs)
    return results


def interfaces(exe):
    d = EXPERIMENTS / "stage190/interfaces"
    serial = inputs(d, "sample.xum", pins="serial.json")
    conflict = changed(serial, "pins.json", b'"modes":', b'"reserved":["N"],"modes":')
    rejected = build(exe, conflict, error="differential partner")
    images = {}
    for target, top, expected in (("packet", "packet", "3d02"), ("serial", "sample", "450a"),
                                   ("memory", "sample", "8604"), ("network", "sample", "0503"),
                                   ("shared", "shared", "3d03")):
        files = inputs(d, f"{top}.xum", pins=f"{target}.json")
        flags = ("--opt", "timing-3") if target in ("packet", "shared") else ()
        report, delivery = build(exe, files, *flags)
        modes = report["device_bindings"]["interface_bindings"]["modes"]
        images[target] = delivery["image.bit"].hex()
        require(images[target] == expected and modes == json.loads(files["pins.json"])["interfaces"]["modes"]
                and report["timing_analysis"]["scenarios"]["status"] == "met", target)
    return dict(images=images, rejected=rejected)


def routing(exe):
    original = inputs(DEMO, "examples/demo.xum", pins="examples/pins.json")
    flags = ("--seed", "7", "--solver")
    error = build(exe, original, *flags, "negotiated", "--threads", "2",
                  error="--threads requires --solver branch")
    negotiated, full = build(exe, original, *flags, "negotiated")
    require(full["image.bit"] == b"\x6e" and negotiated["solver"] == "negotiated", negotiated)
    pressure = changed(original, DEVICE, b"bits = 8", b"bits = 8\npools = {bus=1}")
    pressure = changed(pressure, DEVICE, b"[[switches]]", b"[[switches]]\nclaims={bus=1}", 2)
    blocked = {solver: build(exe, pressure, *flags, solver, error="pool bus")
               for solver in ("negotiated", "branch")}
    stats = []
    for threads in (1, 2):
        report, products = build(exe, original, *flags, "branch", "--threads", str(threads))
        require(report["solver"] == {"branch": {"threads": threads}}, report["solver"])
        require(products["image.bit"] == b"\x6e" and report["router"]["searched_sinks"] >= 3,
                report["router"])
        if threads == 1:
            first = products
        else:
            require(first["layout.json"] == products["layout.json"], "branch placement or route changed")
        stats.append(report["router"])
    return dict(image=full["image.bit"].hex(), threads=stats, invalid=error, blocked=blocked)


def disabled(exe):
    from .models import PACK

    files = inputs(DEMO, "examples/demo.xum", pins="examples/pins.json")
    files = changed(files, DEVICE, b'"source", "sink"]', b'"source", "sink", "tap"]')
    # Independent parallel selector. The default-on side branch has no sink
    # in the design, and cannot be found by inspecting the chosen hops alone.
    files[DEVICE] += b"""
[[switches]]
name="bypass"
from="east"
to="south"
delay_ps=512
writes=[{bit=7,value=true}]

[[switches]]
name="watch"
from="west"
to="tap"
delay_ps=7
writes=[{bit=4,value=false}]
"""
    _, package = invoke(exe, {DEVICE: files[DEVICE]}, "device", "compile", "data", "--out", "out")
    packed = {f"data/{PACK}": package[PACK], "demo.xum": files["demo.xum"]}

    def request(*names, data=packed):
        pins = dict(json.loads(files["pins.json"]), disabled_switches=names)
        return {**data, "pins.json": json.dumps(pins).encode()}

    def deliver(data, expected, *flags):
        report, products = build(exe, data, *flags)
        image, = products["image.bit"]
        require(image == expected, (flags, hex(image), hex(expected)))
        for row in range(4):
            require(image >> (7-row) & 1 == ((row & 1) ^ (row >> 1)), ("xor", row))
        # Bit 7 selects the second outgoing edge at east; b and q retain
        # their original ordinals. Reject a renumbered or extra route.
        routes = json.loads(products["layout.json"])["routes"]
        hops = sorted(hop for tree in routes.values() for hop in tree)
        require(hops == [[0, image & 1], [1, 0], [4, 0]], hops)
        names = sorted(json.loads(data["pins.json"]).get("disabled_switches", []))
        require(report.get("disabled_switches", []) == names, (flags, names))
        return dict(image=f"{image:02x}", disabled=names, hops=hops), products

    original, before = deliver(files, 0x6e)
    source, _ = deliver(request("a", data=files), 0x67)
    rerouted, after = deliver(request("a"), 0x67)
    require(source == rerouted, "switch changed across device formats")
    explicit = {solver: deliver(request("a"), 0x67, "--solver", solver)[0]
                for solver in ("negotiated", "branch")}
    ordered, direct = deliver(request("watch", "bypass"), 0x6e)
    summary = invoke(exe, {"receipt": direct["report.json"]}, "device", "inspect",
                     "--report", "receipt", status="implemented")
    require(summary["disabled_switches"] == ["bypass", "watch"], summary)
    blocked = build(exe, request("a", "bypass"), error="E_IMPLEMENT")
    active = build(exe, request("a", "watch"), error="E_IMPLEMENT")
    empty, _ = deliver(request(), 0x6e)
    restored, last = deliver(files, 0x6e)
    require(original == empty == restored and last == before, "switch rollback")

    bundle = {DEVICE: files[DEVICE]}
    for path, output in (("before", before), ("after", after)):
        bundle.update({f"{path}/{key}": value for key, value in output.items()})
    args = ("device", "diff", "data", "before", "after")
    stale = dict(json.loads(after["report.json"]), disabled_switches=["a", "watch"])
    rejected = invoke(exe, {**bundle, "after/report.json": json.dumps(stale).encode()},
                      *args, error="E_DEVICE_DIFF")
    diff = invoke(exe, bundle, *args)
    require(diff["image"]["changed_bytes"] == 1 and diff["sites"] == []
            and diff["switches"] == dict(removed=["a"], added=["bypass"]), diff)
    return dict(original=original, source=source, rerouted=rerouted, explicit=explicit, ordered=ordered,
                disconnected=blocked, default_on=active, stale=rejected, changes=diff["switches"],
                empty=empty, restored=restored)


def repair(exe):
    files = inputs(DEMO, "examples/demo.xum", pins="examples/pins.json",
                   part=Path(__file__).with_name("repair.toml").resolve())
    flags = ("--seed", "1")
    sample = build(exe, files, *flags, "--solver", "negotiated", error="no compatible path")

    def deliver(data, direct):
        report, products = build(exe, data, *flags)
        image = products["image.bit"]
        # Addresses 4..6 drive either both relay segments or just the shortcut.
        require(image == (b"\x63\x80" if direct else b"\x6d\x80") + bytes(131072),
                (len(image), image[:2].hex(), "direct" if direct else "relay"))
        for row in range(4):
            require(image[0] >> (7-row) & 1 == ((row & 1) ^ (row >> 1)), ("xor", row))
        cells = json.loads(products["circuit.json"])["cells"]
        layout = json.loads(products["layout.json"])
        bindings = report["device_bindings"]
        placed = {bindings["sites"][i]["name"]: c for i, c in zip(layout["sites"], cells, strict=True)}
        require(set(placed) == {"p1", "p2", "p3", "far"}, placed)
        edges = {(s["from"], s["index"]): s["name"] for s in bindings["switches"]}
        nets = {key: placed[key]["outputs"]["O"] for key in ("p1", "p2", "far")}
        require(placed["far"]["inputs"] == {"I0": nets["p1"], "I1": nets["p2"]}
                and placed["p3"]["inputs"] == {"I": nets["far"]}, placed)
        paths = {key: sorted(edges[tuple(hop)] for hop in layout["routes"][str(net)])
                 for key, net in nets.items()}
        require(paths == {"p1": ["short"] if direct else ["entry", "exit"],
                          "p2": ["other"], "far": ["return"]}, paths)
        require(report["switches"] == (3 if direct else 4), report["switches"])
        return dict(prefix=image[:2].hex(), size=len(image), switches=report["switches"], paths=paths), products

    short, first = deliver(files, True)
    full, _ = deliver(changed(files, DEVICE, b"tracks=2", b"tracks=1"), False)
    inverted, _ = deliver(changed(files, DEVICE, b"invert=false", b"invert=true"), False)
    cut = b"".join(line for line in files[DEVICE].splitlines(keepends=True) if b'to="low"' not in line)
    rejected = build(exe, {**files, DEVICE: cut}, *flags, error="no verified implementation")
    restored, last = deliver(files, True)
    require(last == first, "failed to restore short route")
    return dict(sample=sample, direct=short, capacity=full, inverted=inverted, cut=rejected, restored=restored)


def ranked_edits(exe):
    files = inputs(EXPERIMENTS / "stage185/hardware/fanout", "fanout.xum")
    original = files.pop("fanout.xum")
    moved = b"// relocated\n\n" + original
    flags = ("--opt", "balanced-2")
    steps = [("first", original), ("note", moved),
             ("tight", moved.replace(b"1000ps", b"600ps")), ("undo", original)]
    results = []
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "data").mkdir()
        for key, data in files.items():
            (root / key).write_bytes(data)
        requests = []
        for name, design in steps:
            (root / f"{name}.xum").write_bytes(design)
            requests.append(json.dumps([f"{name}.xum", "--pins", "pins.json", *flags, "--out", name]))
        run = subprocess.run([*isolate(exe, root), "/xumi", "implement", "--session",
                              "--device-data", "data"], text=True, capture_output=True,
                             input="\n".join(requests) + "\n", timeout=60)
        require(run.returncode == 0, run.stderr)
        for line, (name, design) in zip(run.stdout.splitlines(), steps, strict=True):
            report = json.loads(line)
            if name == "tight":
                require(report["status"] == "failed" and "no eligible candidate" in report["error"]
                        and not (root / name).exists(), report)
                results.append(dict(path=name, rejected="no eligible candidate"))
                continue
            fresh, products = build(exe, {**files, f"{name}.xum": design}, *flags)
            require(products["image.bit"].hex() == "004e4d", name)
            for item in ("image.bit", "layout.json", "circuit.json"):
                require((root / name / item).read_bytes() == products[item], (name, item))
            for key in ("sources", "constraints", "optimization", "timing_analysis"):
                require(report[key] == fresh[key], (name, key))
            work = report["incremental"]
            if name != "first":
                require(work["action"] == "reuse" and work["timing"]["action"] == "reuse"
                        and work["transfer"]["reused_frames"] == 1, work)
            results.append(dict(path=name, incremental=work, image=products["image.bit"].hex(),
                                ranking=report["optimization"]["winner"]))
    return results


def fixed_cut_edits(exe):
    fixture = EXPERIMENTS / "stage190/reset/output_shadow"
    part = EXPERIMENTS / "stage187/logic/scarce/feedback/device.toml"
    files = inputs(fixture, "divider.xum", part=part, pins="divider.json")
    steps = [("first", 3), ("edited", 0), ("bad", 4), ("restore", 3)]
    flags = ["divider.xum", "--pins", "pins.json", "--seed", "1"]
    result = {}
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "data").mkdir()
        for name, value in files.items():
            (root / name).write_bytes(value)
        requests = [json.dumps([*flags, "-P", f"KEY={key}", "--out", out, "--checkpoint"])
                    for out, key in steps]
        run = subprocess.run([*isolate(exe, root), "/xumi", "implement", "--session",
                              "--device-data", "data"], input="\n".join(requests)+"\n", text=True,
                             capture_output=True, timeout=60)
        require(run.returncode == 0, run.stderr)
        for line, (out, key) in zip(run.stdout.splitlines(), steps, strict=True):
            report = json.loads(line)
            if out == "bad":
                require(report["status"] == "failed" and "E_CONSTRAINT" in report["error"]
                        and not (root / out).exists(), report)
                result[out] = "E_CONSTRAINT"
                continue
            clean, generated = build(exe, files, "-P", f"KEY={key}", "--seed", "1")
            require(generated["image.bit"] == (1 << key).to_bytes(2, "little"), key)
            cases = [(out, report, {f: (root/out/f).read_bytes() for f in generated})]
            if out == "edited":
                resume = {**files, "prior.json": (root/"first/checkpoint.json").read_bytes()}
                disk, artifacts = build(exe, resume, "-P", "KEY=0", "--seed", "1", "--resume", "prior.json")
                cases.append(("resumed", disk, artifacts))
            for label, receipt, actual in cases:
                check_bundle(receipt, actual, files["pins.json"])
                for name in ("circuit.json", "layout.json", "image.bit"):
                    require(generated[name] == actual[name], (label, name))
                require(receipt["timing_analysis"] == clean["timing_analysis"], label)
                work = receipt["incremental"]
                if label != "first":
                    require(work["action"] == "reuse" and work["reused_sites"] == 56
                            and work["rewired_sinks"] == [] and list(work["changed_parameter_bits"].values()) == [2],
                            work)
                result[label] = dict(action=work["action"], image=actual["image.bit"].hex())
    return result


def edits(exe):
    files = inputs(DEMO, "examples/demo.xum", pins="examples/pins.json")
    files = changed(files, DEVICE, b"bits = 8", b"bits = 16")
    files = changed(files, DEVICE, b"ones = [0]", b"ones = [0, 8]")
    files = changed(files, DEVICE, b"{source = [0, 1]}",
                    b"{reset=true,source=[0,1]}, {reset=true,source=[8,1]}")
    designs = {"demo.xum": files.pop("demo.xum")}
    designs["blank.xum"] = b"\n" + designs["demo.xum"]
    designs["and.xum"] = designs["demo.xum"].replace(b"a ^ b", b"a & b")
    steps = [
        ("demo.xum", "start", "6e80", 0, ["--checkpoint"]),
        ("blank.xum", "same", "6e80", 2, []),
        ("and.xum", "changed", "1e80", 1, []),
        ("demo.xum", "same", None, None, []),  # Existing output: must not advance the session.
        ("demo.xum", "restored", "6e80", 1, []),
        ("and.xum", "resume", "1e80", 0, ["--resume", "start/checkpoint.json"]),
    ]
    results = []
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "data").mkdir()
        for name, value in {**files, **designs}.items():
            (root / name).write_bytes(value)
        requests = [json.dumps([top, "--pins", "pins.json", "--out", target, *flags])
                    for top, target, _, _, flags in steps]
        run = subprocess.run([*isolate(exe, root), "/xumi", "implement", "--session",
                              "--device-data", "data"], text=True, capture_output=True,
                             input="\n".join(requests) + "\n", timeout=60)
        require(run.returncode == 0, run.stderr)
        for line, (name, dest, image, hits, _) in zip(run.stdout.splitlines(), steps, strict=True):
            report = json.loads(line)
            if image is None:
                require(report["status"] == "failed" and "E_OUTPUT" in report["error"], report)
                results.append(report)
                continue
            require(report["status"] == "ok", report)
            reference, fresh = build(exe, {**files, name: designs[name]})
            require(fresh["image.bit"].hex() == image, dest)
            for item in ("image.bit", "layout.json", "circuit.json"):
                require((root / dest / item).read_bytes() == fresh[item], (dest, item))
            require(json.loads((root / dest / "report.json").read_bytes()) == report, dest)
            for key in ("timing_analysis", "sources", "constraints", "resources", "pins"):
                require(reference[key] == report[key], (dest, key))
            state = report["incremental"]
            timing, frames = state["timing"], state["transfer"]
            require(frames["reused_frames"] == hits and frames["rebuilt_frames"] == 2 - hits, frames)
            count = len(reference["timing_analysis"]["paths"])
            require(count > 0 and timing["reused_paths"] == (count if hits else 0), timing)
            if hits:
                require(state["action"] == "reuse" and timing["action"] == "reuse"
                        and timing["recomputed_paths"] == 0, state)
            else:
                require(timing["action"] == "recompute", timing)
            if hits == 1:
                require(state["changed_parameter_bits"] == {"cell": 3}, state)
            results.append(dict(path=dest, image=image, incremental=state))
        checkpoint = (root / "start/checkpoint.json").read_bytes()
    # Only the checkpoint crosses this boundary. No session outputs are mounted.
    resume = ("--resume", "moved.json")
    source = {**files, "and.xum": designs["and.xum"]}
    denied = build(exe, {**source, "moved.json": checkpoint[:-1]}, *resume, error="E_CHECKPOINT")
    report, restored = build(exe, {**source, "moved.json": checkpoint}, *resume)
    state = report["incremental"]
    require(state["from"] == "checkpoint" and state["action"] == "reuse"
            and state["timing"]["reused_paths"] == 0, state)
    for item in ("image.bit", "layout.json", "circuit.json"):
        require(restored[item] == fresh[item], ("moved checkpoint", item))
    require(report["timing_analysis"] == reference["timing_analysis"], "moved checkpoint timing")
    return dict(session=results, truncated=denied, recovered=state, ranked=ranked_edits(exe))


def inspect(exe):
    from .models import PACK

    device = {DEVICE: (DEMO / "device.toml").read_bytes()}
    query = ("device", "inspect", "data")
    outside = invoke(exe, device, *query, "--bit", "8", error="bit 8 outside")
    site, bit, edge = invoke(exe, device, *query, "--site", "cell", "--bit", "1",
                             "--switch", "a")["matches"]
    owner, = bit["owners"]
    require(site["ports"]["I0"] == {"pin": "low", "wire": "south", "wire_id": 2}
            and owner["site"] == "cell" and owner["line"] == site["line"]
            and owner["parameter"] == 1 and owner["value_if_one"]
            and (edge["from"], edge["to"], edge["delay_ps"]) == ("east", "south", 7),
            (site, bit, edge))

    # Declare west before the second east edge. The incoming list is ordered
    # by source wire and outgoing ordinal, not by file order or by name.
    extra = b"""
[[switches]]
name="other"
from="west"
to="south"
writes=[{bit=7,value=true}]

[[switches]]
name="parallel"
from="east"
to="south"
invert=true
writes=[{bit=4,value=true},{bit=7,value=false}]

[[switches]]
name="back"
from="south"
to="east"
writes=[]
"""
    source = {DEVICE: device[DEVICE] + extra}
    selectors = ("--wire", "south", "--wire-id", "0", "--wire-id", "2", "--wire", "west")
    south, east, repeated, west = invoke(exe, source, *query, *selectors)["matches"]
    require(south == repeated and (south["wire"], south["wire_id"]) == ("south", 2)
            and east["wire"] == "east" and not west["incoming"], (south, east, west))
    require("compatible_count" not in south and
            all("compatible" not in e and "conflict" not in e for e in south["incoming"]), south)
    require([(e["switch"], e["from"], e["from_id"], e["index"], e["invert"])
             for e in south["incoming"]] == [("a", "east", 0, 0, False), ("parallel", "east", 0, 1, True),
                                             ("other", "west", 1, 1, False)], south)
    require(south["incoming"][0]["line"] == edge["line"] and
            south["incoming"][1]["line"] > south["incoming"][2]["line"], south)
    _, pack = invoke(exe, source, "device", "compile", "data", "--out", "out")
    compiled = {f"data/{PACK}": pack[PACK]}
    images = {}
    read = (*query, "--image", "raw.bit", *selectors)
    bit4 = dict(bit=4, expected=True, actual=False, sent=True)
    bit7 = dict(bit=7, expected=True, actual=False, sent=True)
    for raw, conflicts in (("6e", [None, None, bit7]), ("66", [bit4, bit4, bit7]),
                           ("67", [bit4, bit4, None]),
                           ("6f", [None, dict(bit=7, expected=False, actual=True, sent=True), None])):
        rows = invoke(exe, {**source, "raw.bit": bytes.fromhex(raw)}, *read)["matches"]
        dest, back, again, empty = rows
        require(dest == again and dest["compatible_count"] == conflicts.count(None)
                and empty["compatible_count"] == 0 and not empty["incoming"], rows)
        for entry, base, conflict in zip(dest["incoming"], south["incoming"], conflicts, strict=True):
            require(entry == dict(base, compatible=conflict is None, conflict=conflict), (raw, entry))
        reverse, = back["incoming"]
        require(back["compatible_count"] == 1 and reverse["switch"] == "back"
                and reverse["compatible"] and reverse["conflict"] is None, back)
        images[raw] = rows
    rejected_wire = invoke(exe, compiled, *query, *selectors, "--wire", "absent", error="absent")
    rejected_id = invoke(exe, compiled, *query, *selectors, "--wire-id", "6", error="E_DEVICE_INSPECT")
    rejected_image = invoke(exe, {**compiled, "raw.bit": b""}, *read, error="E_DEVICE_INSPECT")
    restored = invoke(exe, {**compiled, "raw.bit": b"\x6e"}, *read)["matches"]
    require(restored == images["6e"], "wire recovery from compiled package")

    files = inputs(EXPERIMENTS / "stage185/hardware/lanes", "lanes.xum")
    args = ("--opt", "area-3")
    regular, products = build(exe, files, *args)
    tight = changed(files, "lanes.xum", b"1000ps", b"339ps")
    log = build(exe, tight, *args, error="no eligible candidate")
    explain = ("device", "inspect", "--report", "receipt")
    witness = invoke(exe, {"receipt": log.encode()}, *explain, status="no_eligible_candidate")["selection"]
    require(witness["winner"] is None and witness["witness"]["worst_slack_ps"] == "-1", witness)
    regular["optimization"]["winner"] = "absent"
    rejected = invoke(exe, {"receipt": json.dumps(regular).encode()}, *explain, error="winner not found")
    selected = invoke(exe, {"receipt": products["report.json"]}, *explain, status="implemented")["selection"]
    for outcome in (selected, witness):
        require(outcome["layouts_exhaustive"] is True and outcome["counts"]["candidates"] == 9
                and any("compact-swap: no feasible placement" in m for m in outcome["mapping_failures"]),
                outcome)
    require(selected["criteria"] == ["area", "timing"] and selected["source"] == "cli"
            and selected["winner"]["occupied"]["tracks"] == 15
            and selected["runner_up"]["occupied"]["tracks"] == 17
            and selected["winner_minus_runner_up"]["occupied"]["tracks"] == -2, selected)
    return dict(bit=owner, invalid_bit=outside, wires={k: v[0] for k, v in images.items()},
                invalid_wire=rejected_wire, invalid_wire_id=rejected_id, truncated=rejected_image,
                invalid_winner=rejected, winner=selected["winner"],
                runner_up=selected["runner_up"], witness=witness["witness"])


def frame_axes(exe):
    from experiments.through197.kits.models import PACK

    part = EXPERIMENTS / "stage194/targets/xc7-storage"
    raw = inputs(part, "line_store.xum", extra=["sparse.hex"])
    header, section = raw[DEVICE].split(b"[modes.store.init]\n")
    original, rest = section.split(b"\n[recipe]")
    axes = (b"start = 176\naxes = [\n"
            b"    {offsets=[0,16,32,48,80,96,112,128,64]},\n"
            b"    {count=2,stride=8},\n"
            b"    {offsets=[0,4,1,5,2,6,3,7]},\n"
            b"    {count=128,stride=3219},\n]\n")
    compact = header + b"[modes.store.init]\n" + axes + b"\n[recipe]" + rest

    def compile_part(data):
        _, files = invoke(exe, {DEVICE: data}, "device", "compile", "data", "--out", "out")
        sites = json.loads(files[PACK])["device"]["sites"]
        ram, = [s for s in sites if s["name"] == "RAMB18_X0Y3"]
        return files[PACK], ram["params"]

    _, table = compile_part(raw[DEVICE])
    pack, fields = compile_part(compact)
    require(len(table) == 18432 and fields == table, "incorrect address expansion")
    _, wrong = compile_part(compact.replace(b"128,64]},\n", b"64,128]},\n"))
    mismatch = [i for i in range(len(table)) if wrong[i] != table[i]]
    require(len(mismatch) == 4096 and mismatch[0] == 7, "missing parity fault")
    restored, after = compile_part(compact)
    require(fields == after and pack == restored, "inconsistent recovery")
    # The output oracle uses only the original source. The compact side sees
    # only the newly compiled package, never the original offset table.
    variants = [raw["sparse.hex"], raw["sparse.hex"].removesuffix(b"30000\n") + b"10000\n"]
    require(variants[0].endswith(b"30000\n"), "wrong final RAM word")
    images = []
    for rows in variants:
        memory = {"sparse.hex": rows}
        flags = ("--image", "DATA=sparse.hex", "--seed", "1")
        _, reference = build(exe, {**raw, **memory}, *flags)
        packed = {k: value for k, value in raw.items() if k != DEVICE}
        _, actual = build(exe, {**packed, **memory, f"data/{PACK}": pack}, *flags)
        for name in ("image.bit", "layout.json", "circuit.json"):
            require(actual[name] == reference[name], name)
        images.append(actual["image.bit"])
    changed_bytes = [i for i,(a,b) in enumerate(zip(*images, strict=True)) if a != b]
    # Last data frame has one DIP change in word 17 and correction in word 50.
    at = 157 * 404
    require(len(images[0]) == 64640 and changed_bytes[0] == at+68 and
            (images[0][at+68] ^ images[1][at+68]) == 128 and
            len(changed_bytes) >= 2 and all(at+200 <= i < at+204 for i in changed_bytes[1:]),
            changed_bytes)
    return dict(fields=len(fields), source_bytes=[len(original),len(axes)], image_bytes=len(images[0]),
                changed_bytes=changed_bytes, swapped_fields=len(mismatch), first_wrong=mismatch[0])


def placement(exe):
    d = EXPERIMENTS / "stage185/hardware/lanes"
    part = (EXPERIMENTS / "stage188/site-order/device.toml").read_bytes()
    files = {**inputs(d, "lanes.xum"), DEVICE: part}
    full = changed(changed(files, DEVICE, b"bits = 16", b"bits = 1048592"),
                   DEVICE, b"source=[0,2]", b"source=[0,131074]")
    winner = {}
    for goal, expected in (("area-3", 8), ("balanced-2", 0), ("timing-3", 4)):
        for board, size in ((files, 2), (full, 131074)):
            report, products = build(exe, board, "--opt", goal)
            image = products["image.bit"]
            require(image == bytes([0x76, expected]) + bytes(size-2), (goal, image[:2]))
            info = report["optimization"]
            require(info["layouts_exhaustive"] is (size == 2), info)
        trials = info["sampled_trials"]
        require(trials["same_terminal_proposals"] == 8 and trials["route_calls"] % 4 == 0, trials)
        winner[goal] = dict(selector=image[1], trials=trials)
    error = build(exe, full, "--opt", "timing-3", "--solver", "negotiated", error="no eligible candidate")
    require("-250" in error, error)
    _, recovered = build(exe, full, "--opt", "timing-3")
    require(recovered == products, "restored mode did not reproduce the original bundle")
    return winner


def comparison(exe):
    d = EXPERIMENTS / "stage185/hardware/lanes"
    files = inputs(d, "lanes.xum")
    _, before = build(exe, files, "--opt", "area-3")
    _, after = build(exe, files, "--opt", "timing-3")
    bundle = {DEVICE: files[DEVICE]}
    for path, output in (("before", before), ("after", after)):
        bundle.update({f"{path}/{key}": value for key, value in output.items()})
    args = ("device", "diff", "data", "before", "after")
    bad = invoke(exe, {**bundle, "before/layout.json": after["layout.json"]},
                 *args, error="layout.json does not match")
    result = invoke(exe, bundle, *args)
    require(result["image"]["changed_bytes"] == 2 and
            [s["site"] for s in result["sites"]] == ["lane1", "lane4"] and
            result["switches"] == dict(removed=["a1","b1","q1"], added=["a4","b4","q4"]), result)
    return dict(changes=result, rejected=bad)


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("default", "static", "out"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True)
    errors = []
    for check in (fracture, pfb, reset, feedback, truncated, banks, enabled, power_up, asymmetric, noncolliding,
                  interfaces, routing, edits, inspect, placement, frame_axes, comparison, edges, register_controls,
                  reachable, repair, disabled, adders, scarce, adder_entry, mixed_controls, output_shadow, egress,
                  fixed_cut_edits, constant_exits):
        results = {}
        for name, exe in (("default", args.default), ("static-orc", args.static)):
            print(check.__name__, name, flush=True)
            try:
                results[name] = check(exe)
            except Exception as error:
                errors.append(error)
                results[name] = dict(failure=traceback.format_exc())
                traceback.print_exc()
        if results["default"] != results["static-orc"]:
            errors.append(ValueError(f"{check.__name__}: paired results differ"))
        save_report(new_report(args.out / f"{check.__name__}.json"), json.dumps(results, indent=2) + "\n")
    if errors:
        raise ExceptionGroup("physical feature verification failed", errors)


if __name__ == "__main__":
    main()
