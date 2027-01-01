"""Cross-build device handoff and isolated delivery on public, fully specified models."""
from argparse import ArgumentParser
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report, save_report
from experiments.stage133bind.sandbox import isolate
from experiments.stage175.native.verify import require
from experiments.stage185.hardware.__main__ import exercise, faults
from experiments.stage191.__main__ import run as check_frames
from experiments.through183.images import FILES

EXPERIMENTS = Path(__file__).resolve().parents[2]
DEMO = EXPERIMENTS / "stage184/description"
CLOCK = EXPERIMENTS / "stage189/sample"
PACK = "device.pir.json"


def invoke(exe, inputs, *args, error=None, status="ok"):
    # Each call sees only its current inputs. In particular a receiving build
    # cannot see the source device or any previous implementation.
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name, value in inputs.items():
            file = root / name
            file.parent.mkdir(exist_ok=True)
            file.write_bytes(value)
        result = subprocess.run([*isolate(exe, root), "/xumi", *args],
                                capture_output=True, text=True, timeout=60)
        if error:
            require(result.returncode == 1 and not result.stdout and error in result.stderr
                    and not (root / "out").exists(), (args, error, result.returncode, result.stderr))
            return result.stderr.strip()
        require(result.returncode == 0, (args, result.returncode, result.stderr))
        report = json.loads(result.stdout)
        require(report["status"] == status, report)
        if "--out" not in args:
            return report
        output = root / "out"
        files = {p.name: p.read_bytes() for p in output.iterdir()}
        require(all(files.values()), args)
        return report, files


def compile_pack(exe, data):
    inputs = {"data/device.toml": data}
    direct = invoke(exe, inputs, "device", "check", "data")
    expected = dict(schema=2, part="demo", package="three", revision="named-r1",
                    wires=6, sites=4, switches=3, bits=8)
    require(expected.items() <= direct.items(), direct)
    report, files = invoke(exe, inputs, "device", "compile", "data", "--out", "out")
    require(files.keys() == {PACK} and direct["fabric_sha256"] == report["fabric_sha256"], report)
    return report, files[PACK]


def check_bundle(report, files, pins):
    require(files.keys() == set(FILES) and json.loads(files["report.json"]) == report
            and report["implementation"] == "native" and report["board"] == "not_run"
            and report["pins"] == json.loads(pins)["pins"], report["top"])


def implement(exe, data, name, design, pins, *flags, error=None):
    file = PACK if data.startswith(b"{") else "device.toml"
    inputs = {f"data/{file}": data, name: design, "pins.json": pins}
    result = invoke(exe, inputs, "implement", name, "--device-data", "data",
                    "--pins", "pins.json", "--out", "out", *flags, error=error)
    if error:
        return result
    report, files = result
    check_bundle(report, files, pins)
    return files["image.bit"], report


def transfer(author, reader):
    source = (DEMO / "device.toml").read_bytes()
    design = (DEMO / "examples/demo.xum").read_bytes()
    pins = (DEMO / "examples/pins.json").read_bytes()
    rejected = {}
    typo = source.replace(b"offsets", b"offests")
    rejected["typo"] = invoke(author, {"data/device.toml": typo}, "device", "compile",
                              "data", "--out", "out", error="offests")
    receipt, package = compile_pack(author, source)
    corrupted = package.replace(b'"index":0', b'"index":4294967295', 1)
    rejected["binding"] = implement(reader, corrupted, "demo.xum", design, pins,
                                    error="bindings: canonical")
    rejected["package"] = implement(reader, package, "demo.xum", design,
                                    pins.replace(b'"three"', b'"wrong"'), error="package mismatch")
    received = invoke(reader, {f"data/{PACK}": package}, "device", "check", "data")
    require(received == receipt, (received, receipt))
    images = {}
    for label, data in (("source", source), ("received", package)):
        rows = []
        for func, expected in ((b"a ^ b", 0x6e), (b"a & b", 0x1e), (b"a ^ b", 0x6e),
                               (b"a & !b", 0x4e)):
            image, result = implement(reader, data, "demo.xum", design.replace(b"a ^ b", func), pins)
            require(image == bytes([expected]), (label, func, image.hex()))
            if label == "received":
                require(result["data_sha256"] == received["data_sha256"], label)
            for a, b in ((0, 0), (0, 1), (1, 0), (1, 1)):
                actual = image[0] >> (7 - a - 2*b) & 1
                want = {b"a ^ b": a ^ b, b"a & b": a & b, b"a & !b": a & (1 - b)}[func]
                require(actual == want, (label, func, a, b))
            rows.append(image.hex())
        images[label] = rows
    other = source.replace(b'["high", "low"]', b'["low", "high"]')
    _, swapped = compile_pack(author, other)
    reverse, _ = implement(reader, swapped, "demo.xum", design.replace(b"a ^ b", b"a & !b"), pins)
    require(reverse == b"\x2e", reverse.hex())
    return dict(received=received, images=images, swapped=reverse.hex(), rejected=rejected)


def replay(byte):
    value = None
    observed = []
    for rising, datum in ((True, 1), (False, 0), (True, 0), (True, 1)):
        if rising and byte & 1 and byte & 8:
            value = datum if byte & 2 else None
        observed.append(value if byte & 4 else None)
    return observed


def clock(exe):
    fixture = (CLOCK / "device.toml").read_bytes()
    design = (CLOCK / "one.xum").read_bytes()
    pins = (CLOCK / "pins.json").read_bytes()
    opt = ("--opt", "timing-2")
    original, plain = implement(exe, fixture, "one.xum", design, pins)
    bad = fixture.replace(b"multiply = 10", b"multiply = 5").replace(b"divide = 10", b"divide = 5")
    vco = implement(exe, bad, "one.xum", design, pins, error="VCO")
    gap = fixture.replace(b"store.hold.CLK = 7", b"")
    missing = implement(exe, gap, "one.xum", design, pins, *opt, error="missing hold")
    # Only the early arrival through entry is unknown. The setup margin
    # must survive both direct delivery and package transfer.
    partial = fixture.replace(b"entry = [6, 17]", b"entry = {max = 17}")
    _, package = invoke(exe, {"data/device.toml": partial}, "device", "compile",
                        "data", "--out", "out")
    observed = invoke(exe, {f"data/{PACK}": package[PACK]}, "device", "inspect", "data",
                      "--switch", "entry")
    require(observed["matches"][0]["corners"]["slow"]["delay_ps"] == {"max": 17}, observed)
    partial_image, partial_report = implement(exe, partial, "one.xum", design, pins)
    image, received = implement(exe, package[PACK], "one.xum", design, pins)
    bounds = received["timing_analysis"]["scenarios"]
    require(image == partial_image == original and bounds == partial_report["timing_analysis"]["scenarios"]
            and bounds["status"] == "incomplete" and bounds["checks"] == 12
            and bounds["missing"] == 1, bounds)
    partial_error = implement(exe, package[PACK], "one.xum", design, pins, *opt,
                              error="missing delay on route")
    restored, report = implement(exe, fixture, "one.xum", design, pins, *opt)
    require(restored == original == b"\x0f" and report["optimization"]["opt"] == opt[1], report)
    samples = replay(restored[0])
    require(samples == [1, 1, 0, 1] and all(replay(restored[0] ^ (1 << i)) != samples
                                          for i in range(4)), samples)

    # Fixed by stage 189's independent pin-time calculation, not the routed report.
    corners = report["timing_analysis"]["scenarios"]
    require(plain["timing_analysis"]["scenarios"] == corners and corners["status"] == "met"
            and corners["checks"] == 12, corners)
    controller = corners["network"]["controllers"]["unit"]
    loss = controller["events"][1]
    require(controller["sources"]["1"]["vco_hz"] == "1000000000" and loss["locked"]
            and not loss["valid"], controller)
    endpoints = ("sampled.setup", "sampled.hold", "q.setup", "q.hold",
                 "sampled.pulse_high", "sampled.pulse_low")
    margins = {}
    for corner, expected in (("slow", (9869, 38, 4838, 4997, 4982, 4952)),
                             ("fast", (9885, 41, 4874, 4985, 4977, 4967))):
        rows = corners["corners"][corner]["checks"]
        actual = {f"{r['endpoint']}.{r['check']}": int(r["slack_ps"]) for r in rows}
        require(len(rows) == 6 and actual == dict(zip(endpoints, expected)), (corner, rows))
        margins[corner] = actual
    slow = bounds["corners"]["slow"]
    require(bounds["corners"]["fast"] == corners["corners"]["fast"] and
            [None, 17] in slow["routes_ps"], bounds)
    partial_margins = {f"{r['endpoint']}.{r['check']}": r["slack_ps"] for r in slow["checks"]}
    require(partial_margins == dict(zip(endpoints, ("9869", None, "4838", "4997", "4982", "4952"))),
            partial_margins)
    return dict(samples=samples, image=restored.hex(), margins_ps=margins, loss=loss,
                max_only=partial_margins,
                rejected=dict(vco=vco, missing_hold=missing, missing_min=partial_error))


def tiles(author, reader):
    folder = EXPERIMENTS / "stage184/tiles"
    raw = (folder / "device.toml").read_bytes()
    top = (folder / "twins.xum").read_bytes()
    pins = (folder / "pins.json").read_bytes()
    omitted = raw.replace(b'a="c", ', b"")
    missing = invoke(author, {"data/device.toml": omitted}, "device", "compile",
                     "data", "--out", "out", error="missing tile port")
    _, package = invoke(author, {"data/device.toml": raw}, "device", "compile", "data", "--out", "out")
    report = invoke(reader, {f"data/{PACK}": package[PACK]}, "device", "inspect",
                    "data", "--site", "east.cell", "--switch", "east.exit")
    cell, edge = report["matches"]
    require((cell["x"], cell["y"], cell["base"], cell["ports"]["I0"]["wire"]) ==
            (4, 3, 8, "east.u") and edge["from"] == "east.z" and edge["to"] == "r"
            and edge["writes"] == [dict(bit=14, value=True)], report)
    for record, text in ((cell, b'name="cell"'), (edge, b'name="exit"')):
        require(text in raw.splitlines()[record["line"] - 1], record)
    first, _ = implement(reader, raw, "twins.xum", top, pins)
    conflict = implement(reader, raw.replace(b"base=8, ports", b"base=0, ports"),
                         "twins.xum", top, pins, error="configuration bit")
    second, _ = implement(reader, package[PACK], "twins.xum", top.replace(b"c & d", b"c | d"), pins)
    restored, _ = implement(reader, package[PACK], "twins.xum", top, pins)
    require(first == restored == b"\x6f\x1f" and second == b"\x6f\x7f", "tile addressing")
    for image, op in ((first, int.__and__), (second, int.__or__)):
        for byte, gate in zip(image, (int.__xor__, op), strict=True):
            require(byte & 15 == 15, "tile disabled or disconnected")
            for i in range(4):
                require((byte >> (7-i)) & 1 == gate(i & 1, i >> 1), "tile truth")
    return dict(original=first.hex(), edit=second.hex(), restored=restored.hex(),
                missing=missing, conflict=conflict, cell=cell, edge=edge)


def divider(author, reader):
    fixture = (CLOCK / "device.toml").read_bytes()
    counters = (CLOCK.parent / "post-divider.toml").read_bytes()
    header = b"[scenarios.corners.slow]"
    data = fixture.split(b"outputs =", 1)[0] + counters + b"\n" + header + fixture.split(header, 1)[1]
    pins = (CLOCK / "pins.json").read_bytes()
    design = (CLOCK / "one.xum").read_bytes()
    opt = ("--opt", "timing-2")
    _, package = invoke(author, {"data/device.toml": data}, "device", "compile", "data", "--out", "out")
    original, plain = implement(reader, data, "one.xum", design, pins, *opt)
    # Damage the derived value only. The source uses TOML, not JSON syntax.
    packed = package[PACK]
    stale = packed.replace(b'"post_divider":{"divide":2', b'"post_divider":{"divide":3', 1)
    rejected = {"binding": implement(reader, stale, "one.xum", design, pins, error="bindings: canonical")}
    for name, broken, reason in (
        ("low", data.replace(b"divide = 2,", b"divide = 1,"), "VCO 2000000000 Hz"),
        ("high", data.replace(b"divide = 2,", b"divide = 3,"), "VCO 6000000000 Hz"),
        ("post", data.replace(b"divide = 2,", b"divide = 1,").replace(
            b"divide = 20,", b"divide = 41,"), "post-divider 4100000000 Hz"),
        ("inactive", data.replace(b'counter = "tree"', b'counter = "idle"').replace(
            b"outputs = {tree", b"outputs = {idle = {divide=20,rise=[0,1],fall=[1,2]},tree").replace(
            b'"stored"]', b'"stored", "unused"]') +
            b'\n[[switches]]\nname="idle"\nfrom="c"\nto="unused"\nwrites=[{bit=4,value=true}]\n',
         "feedback counter idle is not on an active branch"),
    ):
        rejected[name] = implement(reader, broken, "one.xum", design, pins, error=reason)
    image, restored = implement(reader, packed, "one.xum", design, pins, *opt)
    scenarios = restored["timing_analysis"]["scenarios"]
    require(image == original == b"\x0f" and replay(image[0]) == [1, 1, 0, 1] and
            scenarios == plain["timing_analysis"]["scenarios"], "post-divider transfer")
    source = scenarios["network"]["controllers"]["unit"]["sources"]["1"]
    require(source["outputs"]["tree"]["hz"] == "100000000" and source["feedback_divide"] == 20
            and source["post_divide"] == 2 and source["post_hz"] == "2000000000"
            and source["pfd_hz"] == "100000000" and source["vco_hz"] == "4000000000", source)
    _, old = implement(reader, fixture, "one.xum", design, pins, *opt)
    require(scenarios["corners"] == old["timing_analysis"]["scenarios"]["corners"]
            and scenarios["checks"] == 12, "post-divider endpoint coverage")
    return dict(source=source, image=image.hex(), checks=scenarios["checks"], rejected=rejected)


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("default", "static", "out"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    out = args.out.absolute()
    out.mkdir(parents=True)
    builds = {"default": args.default.resolve(strict=True), "static-orc": args.static.resolve(strict=True)}
    reports = []
    for reader, exe in builds.items():
        author = "static-orc" if reader == "default" else "default"
        print(f"{author} -> {reader}: package transfer, clocks, profiles, frames", flush=True)
        profiles = out / reader
        profiles.mkdir()
        report = dict(transfer=transfer(builds[author], exe), clock=clock(exe),
                      tiles=tiles(builds[author], exe),
                      divider=divider(builds[author], exe),
                      cases=exercise(exe, profiles), faults=faults(profiles))
        with TemporaryDirectory() as work:
            report["frames"] = check_frames(exe, Path(work))
        require(len(report["cases"]) == 59 and len(report["faults"]) == 3, reader)
        save_report(new_report(profiles / "report.json"), json.dumps(report, indent=2) + "\n")
        reports.append(report)
    require(reports[0] == reports[1], "paired device model reports differ")
    for name, case in reports[0]["cases"].items():
        if "image" in case:
            for file in FILES:
                pair = [(out / build / name / "delivery/bundle" / file).read_bytes() for build in builds]
                require(pair[0] == pair[1], (name, file, "paired deliveries differ"))


if __name__ == "__main__":
    main()
