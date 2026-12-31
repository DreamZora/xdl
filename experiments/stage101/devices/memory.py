"""Check the HX1K fixture and all four outputs against independent pin traces."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
from shutil import copyfile

from xumi_tools.coverage import require
from ...stage11.flow import MANIFEST, resolve, tools
from ...stage33b.__main__ import digest, run
from ...stage36a.audit import elaborated
from ...stage39b import flow, paths, shared
from ...stage52ram import faults, layout, vectors
from ...stage53io.__main__ import execute, NATIVE
from ...stage64ram.__main__ import DESIGN
from ...stage66replay import INPUTS, OUTPUTS, bits, split, stimulus, word
from ...stage66replay.decode import replay, inject
from ...stage66route import PCF, PERIODS, sdc
from ...stage68hard import reference
from ...verified_ram import audit, load
from ...verified_ram.__main__ import dual_view, rebuild


FORMATS = {"v": "read_verilog", "sv": "read_verilog -sv", "rtlil": "read_rtlil", "gates": "read_rtlil"}
REFERENCE = {"masked": "sv", "dual": "rtlil"}
TOPS = {"masked": "Ram", "dual": "BufferedMeter"}


def exports(root, design, compiler, reference_dir):
    work = root / design
    work.mkdir()
    if design == "masked":
        shared.prepare(work, 512, manual=True)
        cmd = [compiler, "Ram.xum", "--image", "DATA=data.hex"]
        cwd = work
    else:
        cmd = [compiler, *DESIGN]
        cwd = Path.cwd()
    netmap = work / "netmap.json"
    run(cwd, *cmd, "--emit", "netmap", "-o", netmap)
    verify = [*cmd, "--verify-map", netmap]
    for fmt in FORMATS:
        folder = work / fmt
        folder.mkdir()
        design_file = folder / ("design." + fmt)
        run(cwd, *cmd, "--emit", fmt, "-o", design_file)
        verify.extend(["--verify-" + fmt, design_file])
    ok = json.loads(run(cwd, *verify))
    require(ok["ok"] and ok["top"] == TOPS[design] and set(ok["verified"]) == {"map", *FORMATS},
            "wrong outputs verified")
    old = reference_dir / design / ("ram.sv" if design == "masked" else "map/design.il")
    fmt = REFERENCE[design]
    require(old.read_bytes() == (work / fmt / ("design." + fmt)).read_bytes(), "changed reference input")


def synthesize(work, design, fmt):
    top = TOPS[design]
    read = f"{FORMATS[fmt]} design.{fmt}"
    if fmt in ("v", "sv"):
        run(work, "iverilog", "-g2005" if fmt == "v" else "-g2012", "-tnull", "-s", top, "design."+fmt)
    else:
        run(work, "yosys", "-qp", f"{read}; hierarchy -top {top}; check -assert; write_verilog -noattr raw.v")
    generic = f"synth -top {top} -flatten; check -assert; write_json generic.json; write_verilog -noattr generic.v"
    run(work, "yosys", "-qp", f"{read}; {generic}", log="generic.log")
    if fmt == REFERENCE[design]:
        # The original cold-start and fault suite already built this physical design.
        ref = work.parents[1] / "reference" / design
        src = ref if design == "masked" else ref / "map"
        for name in ("mapped.json", "mapped.v"):
            copyfile(src / name, work / name)
    else:
        mapped = f"synth_ice40 -top {top} -device hx -json mapped.json; check -assert; write_verilog -noattr mapped.v"
        run(work, "yosys", "-qp", f"{read}; {mapped}", log="mapping.log")


def census(path, top):
    cells = load(path)["modules"][top]["cells"]
    kinds = Counter(c["type"] for c in cells.values() if c["type"] != "$scopeinfo")
    ff = sum(n for k, n in kinds.items() if "DFF" in k)
    return dict(types=dict(kinds), registers=ff, other=kinds.total()-ff-kinds["SB_RAM40_4K"],
                ram=kinds["SB_RAM40_4K"])


def dual_bench(work, rows):
    items = INPUTS | OUTPUTS
    ports = ", ".join(f".{name}({name})" for name in items)
    decl = "\n".join(f"    wire [{n-1}:0] {name};" for name, n in items.items())
    (work/"logical.v").write_text(f"""module tb;
{decl}
    reg [{sum(INPUTS.values())-1}:0] drive;
    integer fd, step;
    assign {{{', '.join(INPUTS)}}} = drive;
    BufferedMeter dut({ports});
    initial begin
        fd = $fopen("stimulus.txt", "r");
        step = 0;
        while ($fscanf(fd, "%b", drive) == 1) begin
            #2;
            step = step + 1;
            $display("%0d %b %b", step, {{{', '.join(INPUTS)}}}, {{{', '.join(OUTPUTS)}}});
        end
    end
endmodule
""")
    (work/"stimulus.txt").write_text("".join(word(r["inputs"])+"\n" for r in rows))


def dual_check(rows, trace):
    checked = 0
    for step, (row, line) in enumerate(zip(rows, trace.splitlines(), strict=True), 1):
        index, drive, outputs = line.split()
        require(index == str(step) and drive == word(row["inputs"]), f"input at {step}")
        actual = split(outputs, OUTPUTS)
        for name, value in row["expect"].items():
            if value is not None:
                expected = bits(value, OUTPUTS[name])
                require(actual[name] == expected, f"{name} at {step}: {actual[name]} vs {expected}")
                checked += OUTPUTS[name]
    require(checked == 722286, "incomplete pin observations")
    return dict(events=step, known_bits=checked)


def exercise(work, design, fmt, model, rows, mapped):
    if design == "masked":
        for name in ("bench.sv", "stimulus.txt"):
            copyfile(work.parent / name, work / name)
    else:
        dual_bench(work, rows)
    cases = dict(raw="design."+fmt if fmt in ("v", "sv") else "raw.v", generic="generic.v", mapped="mapped.v")
    counts = {}
    for kind, source in cases.items():
        with_model = kind == "mapped"
        bench = "logical.v" if design == "dual" else "bench.sv"
        mode = "-g2012" if design == "masked" or source.endswith(".sv") else "-g2005"
        exe = kind + ".vvp"
        run(work, "iverilog", mode, "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", "tb",
            "-o", exe, source, *([model] if with_model else []), bench, log=kind+".warnings")
        if with_model:
            expected = mapped["types"].copy()
            if design == "dual":
                expected["BufferedMeter"] = 1
            require(elaborated(work / exe) == expected, "primitive coverage")
        trace = run(work, "vvp", exe)
        (work / (kind+".trace")).write_text(trace)
        if design == "masked":
            sample = shared.check(trace, 512)
            counts[kind] = dict(cycles=sample["cycles"], observations=sample["observations"])
        else:
            counts[kind] = dual_check(rows, trace)
    require(counts["raw"] == counts["generic"] == counts["mapped"], "incomplete replay")
    return counts["raw"]


def place(work, base, design, over):
    if design == "masked":
        flow.pinout(work, 512)
        options = ["--freq", "25"]
    else:
        copyfile(PCF, work / "pins.pcf")
        (work / "design.sdc").write_text(sdc(PERIODS))
        options = ["--sdc", "design.sdc"]
    run(work, *base, "--pcf", "pins.pcf", "--json", "mapped.json", "--seed", "41",
        "--placer", "heap", "--router", "router1", *options, "--report", "timing.json",
        "--sdf", "delay.sdf", "--write", "routed.json", "--asc", "pins.asc",
        log="route.log", status=255 if over else 0)
    route = (work / "route.log").read_text()
    used = int(re.search(r"ICESTORM_LC:\s+(\d+)/\s+1280", route)[1])
    if over:
        require(used > 1280 and "no BELs remaining to implement cell type 'ICESTORM_LC'" in route
                and not (work / "pins.asc").exists(), "unexplained placement failure")
        return dict(status="over_capacity", needed=used, available=1280)
    run(work, "yosys", "-qp", f"read_json routed.json; rename top {TOPS[design]}; write_verilog -noattr routed.v")
    run(work, "icepack", "pins.asc", "ram.bin" if design == "masked" else "chip.bin")
    return placed(work / "timing.json", work / "routed.json", design)


def placed(timing, routed, design):
    report = load(timing)
    targets = {"clk": 25} if design == "masked" else {k: 1000/v for k, v in PERIODS.items()}
    clocks = {}
    for name, row in report["fmax"].items():
        port = name.split("$")[0]
        target, mhz = row["constraint"], row["achieved"]
        require(target == targets[port] and mhz >= target, "clock constraint or frequency")
        clocks[port] = dict(target=target, achieved=round(mhz, 6),
                            setup_slack_ps=round(1e6/target)-round(1e6/mhz))
    require(targets.keys() == clocks.keys(), "missing clock")
    cells = load(routed)["modules"]["top"]["cells"]
    physical = Counter(c["type"] for c in cells.values())
    require(physical == {k: v["used"] for k, v in report["utilization"].items() if v["used"]},
            "incorrect device totals")
    require(physical["ICESTORM_RAM"] == (2 if design == "masked" else 1), "wrong RAM count")
    sites = sorted(c["attributes"]["NEXTPNR_BEL"] for c in cells.values() if c["type"] == "ICESTORM_RAM")
    return dict(status="routed", clocks=clocks, cells=dict(physical), sites=sites)


def masked_roundtrip(work, model, physical):
    copyfile(work.parent / "data.hex", work / "data.hex")
    data = flow.decode(work, 512, model, 2)
    detail = layout.audit(work, 512)
    require(detail["bits"] == 8192 and detail["controls"] == 524288,
            "incomplete lane or mask coverage")
    sdf = paths.report(work)
    # Keep the complete per-lane probe after inspection of the standard trace.
    stimulus_text, expected, _ = vectors(512)
    lanes = work / "lanes"
    lanes.mkdir()
    for filename in ("chip.v", "socket.sv"):
        copyfile(work / filename, lanes / filename)
    (lanes / "stimulus.txt").write_text(stimulus_text)
    (lanes / "expected.log").write_text(expected)
    pins = execute(NATIVE, model, work, lanes, lanes, 0)
    require(elaborated(lanes / NATIVE / "run.vvp") == dict(physical, SB_RAM40_4K=2), "missing cells")
    require(flow.simulate(lanes, "chip", model, {"SB_RAM40_4K": 2}) == expected, "decoded chip")
    errors = faults.observe(work, lanes, 512, detail, model)
    require(flow.simulate(lanes, "chip", model, {"SB_RAM40_4K": 2}) == expected, "chip recovery")
    return dict(image=data["sha256"], layout=detail, max_ram_to_sink_ps=max(sdf["ram_sink_ps"]),
                cold=pins["status"], cycles=len(stimulus_text.splitlines()), faults=errors)


def dual_roundtrip(work, model, rows, sites):
    image, trace = replay(work, model, rows)
    require(sites == [image["site"]], "different unpacked RAM site")
    # The pin-level checker expects the original extension directory layout.
    for src, dst in [("mapped.json", "map"), ("mapped.v", "map"), ("routed.json", "seed41")]:
        (work / dst).mkdir(exist_ok=True)
        copyfile(work / src, work / dst / src)
    _, writes = reference(rows)
    mapped, routed = [dual_view(work, rows, writes["normal"], physical) for physical in (False, True)]
    require(mapped["raw"] == routed["raw"], "uninitialized response changed")
    _, error = replay(inject(work), model, rows, fault=True)
    require(replay(work, model, rows) == (image, trace), "dual recovery")
    return dict(image=image["files"]["chip.bin"], raw=mapped["raw"], physical=trace["physical"],
                known_bits=trace["checked_pin_bits"], fault=error["first"], changed=error["changed_events"])


def reference_layout(work, design, ref):
    """Report the two routes already rebuilt and checked by verified_ram."""
    if design == "masked":
        chip = ref["masked"]
        routes = placed(work / "timing.json", work / "routed.json", design)
        evidence = dict(image=chip["hx"]["bitstream"], layout=chip["layout"],
                        max_ram_to_sink_ps=chip["hx"]["ram_sink_ps"], cold=chip["cold"]["status"],
                        cycles=chip["extra"]["cycles"], faults=chip["faults"])
    else:
        capture = ref["dual"]
        data = capture["physical"]
        routes = placed(work / "seed41/report.json", work / "seed41/routed.json", design)
        controls = {k: {name: row[name] for name in ("first_write", "first_output", "write_count",
                                                      "changed_outputs", "changed_writes")}
                    for k, row in data["runs"].items()}
        evidence = dict(image=data["files"]["chip.bin"], raw=capture["mapped"]["raw"],
                        known_bits=data["runs"]["normal"]["checked"], commands=controls)
    return routes, evidence


def compare(root, compiler):
    ref = rebuild(root / "reference", compiler)
    (root / "reference/results.json").write_text(json.dumps(ref, indent=2, sort_keys=True)+"\n")
    data = {k: ref[k] for k in ("compiler", "version", "device", "dialect", "tools")}
    base, model, _ = tools(root, resolve(MANIFEST))
    rows, _ = stimulus()
    data["seed"] = 41
    for design, top in TOPS.items():
        exports(root, design, compiler, root / "reference")
        formats = {}
        for fmt in FORMATS:
            work = root / design / fmt
            synthesize(work, design, fmt)
            generic = census(work / "generic.json", top)
            mapped = census(work / "mapped.json", top)
            over = mapped["registers"] > 1280
            require(not generic["ram"] and over == (fmt == "gates") and
                    mapped["ram"] == (0 if over else 2 if design == "masked" else 1),
                    "revisit memory inference and physical capacity")
            sample = exercise(work, design, fmt, model, rows, mapped)
            result = dict(generic=generic, mapped=mapped, raw_generic_mapped=sample)
            if fmt == REFERENCE[design]:
                route, result["readback"] = reference_layout(root / "reference" / design, design, ref)
            else:
                route = place(work, base, design, over)
                if not over:
                    if design == "masked":
                        result["readback"] = masked_roundtrip(work, model, route["cells"])
                    else:
                        result["readback"] = dual_roundtrip(work, model, rows, route["sites"])
            result["route"] = route
            formats[fmt] = result
            print(design, fmt, route["status"], sample, flush=True)
        data[design] = formats
    audit(ref, digest(compiler))
    (root / "results.json").write_text(json.dumps(data, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--work", type=Path, required=True)
    args = cli.parse_args()
    out = args.work.resolve()
    out.mkdir(parents=True)
    compare(out, args.compiler.resolve(strict=True))
