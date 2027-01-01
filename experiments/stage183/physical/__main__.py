"""Audit native images and independently cross-check two external boardless flows."""

import argparse
from collections import Counter
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from time import monotonic
import traceback

from experiments.evidence_output import new_report, save_report
from experiments.stage133bind.sandbox import isolate
from experiments.stage135packages.isolate import isolate as ice_sandbox
from experiments.through172.physical.coverage import endpoints
from . import native_images


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SEEDS = (1, 7, 41)
EXPECTED = "PASS samples=67 cycles=34 count=2"
TOP = "receipt_meter"


def require(test, detail):
    if not test:
        raise AssertionError(detail)


def invoke(command, *args, error=None):
    result = subprocess.run([*command, *args], text=True, capture_output=True, timeout=240)
    if error:
        require(result.returncode == 1 and error in result.stderr and not result.stdout,
                (args, result.returncode, error, result.stderr[:1500], result.stdout[:350]))
        return result.stderr.strip()
    require(result.returncode == 0, (args, result.returncode, result.stderr[-2200:]))
    return result.stdout


def source_inputs(work):
    path = work / "physical"
    path.mkdir()
    for name in ("receipt_meter.xum", "period.xumt", "commits.jsonl", "xumi.toml", "bench.v"):
        shutil.copyfile(HERE / name, path / name)
    shutil.copyfile(HERE.parent / "audit.xum", work / "audit.xum")


def check_native(compiler, work, engine):
    cmd = [*isolate(compiler, work), "/xumi"]
    raw = invoke(cmd, "physical/receipt_meter.xum", "--lib", "audit.xum", "--timing", "physical/period.xumt",
                 "--sim", "physical/commits.jsonl", "--engine", engine)
    rows = [json.loads(line) for line in raw.splitlines()]
    end = rows.pop()
    require(end == dict(samples=34, checked=34, status="ok", engine=engine), end)
    vectors = (HERE / "commits.jsonl").read_text().splitlines()
    for i, (raw, row) in enumerate(zip(vectors, rows, strict=True), 1):
        vector = json.loads(raw)
        require(row == dict(sample=i, before=vector.get("before"), after=vector["expect"]),
                (i, vector, row))
    return end


def ice40(compiler, work):
    # The stage 175 example hard-wires its top and pads. This project explicitly
    # selects its own extension using the same device, tools, models and decoder.
    shutil.copytree(HERE / "hx8k", work / "extension")
    shutil.copyfile(ROOT / "experiments/stage135/tiles.toml", work / "tiles.toml")
    root = Path(os.environ["XUMI_ICE_ROOT"])
    tools = {name: (root / "bin" / name).resolve(strict=True)
             for name in ("yosys", "iverilog", "vvp", "icepack")}
    tools["nextpnr"] = Path(os.environ["XUMI_PNR"]).resolve(strict=True)
    cmd = ice_sandbox(compiler, work, dict(tools, abc=root / "bin/yosys-abc"), root)
    invoke(cmd, "extensions", "--extension", "extension", "--write-lock", "package.lock")
    args = ["receipt.hx8k:route", "--extension", "extension", "--locked", "package.lock",
            "--part", "hx8k", "--package", "ct256", "--require", "decoded_replay",
            "--input", f"model={root}/share/yosys/ice40/cells_sim.v", "--input", "tiles=tiles.toml"]
    for key, path in tools.items():
        args.extend(["--tool", f"{key}={path}"])
    return cmd, args


@contextmanager
def replace(file, contents):
    # Only in this run's scratch copies. Recover even on harness error.
    original = file.read_bytes()
    require(contents != original, f"ineffective injection into {file}")
    try:
        file.write_bytes(contents)
        yield
    finally:
        file.write_bytes(original)


def check_timing(timing):
    ((clock, rates),) = timing["fmax"].items()
    require(rates["constraint"] == 10 and rates["achieved"] >= 10, (clock, rates))
    paths = [p for p in timing["critical_paths"] if p["from"] == p["to"] == "posedge " + clock]
    require(len(paths) == 1 and paths[0]["path"], (clock, paths))
    arcs = paths[0]["path"]
    # nextpnr may report launch/capture clock skew before the data path.
    data = [arc for arc in arcs if arc["type"] != "clk-skew"]
    require(data and data[0]["type"] == "clk-to-q" and data[-1]["type"] == "setup", arcs)
    delay = sum(row["delay"] for row in arcs)
    require(0 < delay <= 100 and abs(delay - 1000 / rates["achieved"]) <= .001, (delay, rates))
    require(any(v["used"] for v in timing["utilization"].values()), timing["utilization"])
    return dict(clock=clock, same_clock_estimate_ns=delay, resources=timing["utilization"],
                hold="not_run", external_io="not_run")


def check_hx8k(files, timing, sdf):
    top = json.loads(files["routing"].read_text())["modules"]["top"]
    db = Path(os.environ["XUMI_ICE_ROOT"]) / "share/fpga-icestorm/chipdb/chipdb-8k.txt"
    table = db.read_text().split(".pins ct256\n", 1)[1].split("\n\n", 1)[0]
    positions = {pad: f"X{x}/Y{y}/io{i}" for pad, x, y, i in map(str.split, table.splitlines())}
    sites = {name.removesuffix("$sb_io"): cell["attributes"]["NEXTPNR_BEL"]
             for name, cell in top["cells"].items() if cell["type"] == "SB_IO"}
    require(len(sites) == len(set(sites.values())) == 10, sites)
    for line in (HERE / "hx8k.pcf").read_text().splitlines():
        _, name, pad = line.split()
        require(sites[name] == positions[pad], (name, pad, sites[name]))
    for name, port in top["ports"].items():
        for i, bit in enumerate(port["bits"]):
            pin = name if len(port["bits"]) == 1 else f"{name}[{i}]"
            actual = top["cells"][pin + "$sb_io"]["connections"]["PACKAGE_PIN"]
            require(actual == [bit], (pin, bit, actual))
    decoded = json.loads(files["restoration"].read_text())
    require(decoded["logic_cells"] == timing["utilization"]["ICESTORM_LC"]["used"] > 0
            and decoded["lut_bits"] == 16 * decoded["logic_cells"]
            and decoded["independent_routing"] is False, decoded)
    checks = endpoints(top, timing, sdf)
    require(checks["ff_by_clock"] == {"clk": 5} and checks["checked_pins"] > 0, checks)
    return dict(pads=sites, timing_pins=checks, tool_seed=top["settings"]["seed"])


def check_gatemate(files, timing, sdf):
    top = json.loads(files["routing"].read_text())["modules"]["top"]
    placed = Counter(cell["type"] for cell in top["cells"].values())
    decoded = json.loads(files["restoration"].read_text())
    require(placed["CPE_FF"] == decoded["flip_flops"] == 5
            and placed["CPE_L2T4"] == decoded["lut_trees"] > 0
            and placed["IOSEL"] == 10 and decoded["ram_init_bits"] == placed["RAM"] == 0
            and decoded["top"] == TOP and decoded["decoded_fields"] > 0, decoded)
    pins = ["rst", "valid", "ready", "last", "pending", "count[0]", "count[1]", "count[2]", "count[3]"]
    expected = {name: f"X{105 + 4 * index}Y133/GPIO" for index, name in enumerate(pins)}
    expected["clk"] = "X0Y103/GPIO"
    require(expected == decoded["pins"], decoded["pins"])

    # One timing cell per live CPE_FF. Unwired sockets do not need endpoints.
    require("(TIMESCALE 1ps)" in sdf, "GateMate SDF units")
    blocks = {re.search(r"\(INSTANCE (\S+)\)", block)[1]: block
              for block in sdf.replace("\\", "").split("(CELL\n") if '(CELLTYPE "CPE_FF")' in block}
    active = {(p["cell"], p["port"], p["event"]) for path in timing["detailed_net_timings"]
              for p in path["endpoints"]}
    checks = 0
    for name, cell in top["cells"].items():
        if cell["type"] != "CPE_FF":
            continue
        wires = cell["connections"]
        block = blocks[name]
        (clock,) = [p for p in ("CLK", "CLK_INT", "CINY2") if wires.get(p)]
        require(wires["DOUT"] and wires["DIN"] and f"(IOPATH {clock} DOUT " in block,
                (name, "missing clock-to-Q arc"))
        for port in ("DIN", "EN", "SR", "EN_INT", "PINY2"):
            if not wires.get(port):
                continue
            event = "posedge " + next(iter(timing["fmax"]))
            require((name, port, event) in active, (name, port, event, "missing endpoint"))
            for edge in ("posedge", "negedge"):
                arc = f"(SETUPHOLD ({edge} {port}) (posedge {clock})"
                require(block.count(arc) == 1, (name, "missing or repeated", arc))
            checks += 1
    require(checks >= 5, "missing active CPE_FF inputs")
    return dict(pads=expected, timing_pins=dict(checked_pins=checks, clock_to_q=5),
                tool_seed=top["settings"]["seed"], configuration_fields=decoded["decoded_fields"])


def artifacts(directory, plan, report, seed, part):
    files = {role: directory / name for role, name in plan["provides"].items()}
    receipt = json.loads((directory / "task.json").read_text())
    require(receipt["params"]["seed"] == seed, receipt["params"])
    require(receipt["project"]["identity"] == plan["project"]["identity"]
            and len(receipt["libraries"]) == 1 and receipt["steps"][0]["args"].count("--timing") == 1,
            receipt["project"])
    outputs = {name: digest for step in receipt["steps"] for name, digest in step["outputs"].items()}
    for role, path in files.items():
        observed = report["observed"][role]
        expected = {"roundtrip": "identical", "timing": "setup_estimate"}.get(role, "produced")
        if role.endswith("_replay"):
            expected = "checked"
        require(observed["status"] == expected and observed["file"] == path.name
                and observed["sha256"] == outputs[path.name], observed)
    require(report["observed"]["restoration"]["scope"] == "configuration",
            report["observed"]["restoration"])
    (router,) = [step for step in receipt["steps"] if step["tool"] == "nextpnr"]
    require(router["args"][router["args"].index("--seed") + 1] == str(seed), router)
    for role in ("mapped_replay", "routed_replay", "decoded_replay"):
        lines = files[role].read_text().splitlines()
        require(lines.count(EXPECTED) == 1, (seed, role, lines[:6]))
    image = files["image"].read_bytes()
    require(image and image == files["roundtrip"].read_bytes(), (seed, "repack"))
    require(files["decode"].stat().st_size > 0, (seed, "empty decoded image"))
    netlist = json.loads(files["synthesis"].read_text())["modules"][TOP]
    cells = Counter(cell["type"] for cell in netlist["cells"].values())
    registers = sum(n for k, n in cells.items() if k.startswith(("SB_DFF", "CC_DFF")))
    require(registers == 5, (seed, cells))
    timing = json.loads(files["timing"].read_text())
    result = check_timing(timing)
    audit, sdf_path = ((check_hx8k, "routing.sdf") if part == "hx8k"
                       else (check_gatemate, "route.sdf"))
    sdf = (directory / sdf_path).read_text()
    result.update(audit(files, timing, sdf))
    if seed == SEEDS[-1]:
        # Challenge the coverage check independently from the task digest.
        ff = "ICESTORM_LC" if part == "hx8k" else "CPE_FF"
        block = next(b for b in sdf.split("(CELL\n") if f'(CELLTYPE "{ff}")' in b
                     and re.search(r"\(IOPATH (CLK|CLK_INT|CINY2) (O|DOUT) ", b))
        arc = re.search(r"\(IOPATH (CLK|CLK_INT|CINY2) (O|DOUT) ", block)
        require(arc, "missing clock-to-Q arc for injection")
        damaged = sdf.replace(block, block.replace(arc[0], "(OMITTED ", 1), 1)
        try:
            audit(files, timing, damaged)
        except (AssertionError, ValueError) as exc:
            require("missing clock-to-Q arc" in str(exc), exc)
            result["rejected_missing_arc"] = str(exc)
        else:
            raise AssertionError("missing clock-to-Q arc accepted")
    return dict(seed=seed, mapped=cells, **result, bytes=len(image),
                replay_samples=dict(mapped=67, routed=67, restored=67),
                configuration="restored_on_router_graph")


def check_external(compiler, part, out, helper, archive):
    if part == "hx8k":
        cmd, args = ice40(compiler, out)
        pins = "pcf"
    else:
        from experiments.stage181.isolate import sandbox
        cmd, args = sandbox(compiler, out, helper)
        pins = "ccf"
    pad = out / f"{part}.{pins}"
    shutil.copyfile(HERE / pad.name, pad)
    args = [*args, "--input", f"{pins}={pad}", "--input", f"bench={out}/physical/bench.v",
            "--project", out / "physical/xumi.toml"]
    wrong = args.copy()
    wrong[wrong.index("--package") + 1] = "wrong"
    blocked = json.loads(invoke(cmd, "physical", "plan", *wrong))
    require(blocked["status"] == "blocked" and "package:wrong" in blocked["missing"], blocked)
    rejected = {"wrong_package": invoke(cmd, "physical", "crosscheck", *wrong, "--trust",
                                        "--out", "invalid", error="E_PHYSICAL_MISSING")}
    require(not (out / "invalid").exists(), "published on failed preflight")
    no_model = args.copy()
    idx = next(i for i, value in enumerate(no_model) if str(value).startswith("model="))
    del no_model[idx - 1:idx + 1]
    blocked = json.loads(invoke(cmd, "physical", "plan", *no_model))
    require(blocked["status"] == "blocked" and "input:model" in blocked["missing"], blocked)
    rejected["absent_model"] = invoke(cmd, "physical", "crosscheck", *no_model, "--trust",
                                      "--out", "invalid", error="E_PHYSICAL_MISSING")
    require(not (out / "invalid").exists(), "published without a model")
    period = out / "physical/period.xumt"
    with replace(period, period.read_bytes().replace(b"100ns", b"80ns")):
        rejected["wrong_period"] = invoke(cmd, "physical", "plan", *args, error="E_PHYSICAL_TIMING")
    runs = []
    for seed in SEEDS:
        request = [*args, "--param", f"seed={seed}"]
        plan = json.loads(invoke(cmd, "physical", "plan", *request))
        require(not plan["missing"] and plan["lock_status"] == "checked"
                and plan["status"] == "ready", plan)
        folder = out / str(seed)
        run = ["physical", "crosscheck", *request, "--trust", "--out", folder]
        report = json.loads(invoke(cmd, *run))
        destination = archive / str(seed)
        destination.mkdir()
        save_report(new_report(destination / "plan.json"), json.dumps(plan, indent=2) + "\n")
        for name in ("physical.json", "task.json", *plan["provides"].values(),
                     "routing.sdf" if part == "hx8k" else "route.sdf"):
            shutil.copyfile(folder / name, destination / name)
        require(report == json.loads((folder / "physical.json").read_text()), "receipt mismatch")
        require(report["format"] == "xumi-physical-crosscheck-v1"
                and report["execution"] == "external_only" and not report["missing"]
                and report["selected"] == plan["selected"] and report["board"] == "not_run"
                and report["signoff"] is False, report)
        runs.append(artifacts(folder, plan, report, seed, part))
        if seed == SEEDS[-1]:
            # A valid earlier receipt for this same design must not pass on a different seed.
            image = folder / plan["provides"]["image"]
            corrupt = bytearray(image.read_bytes())
            corrupt[len(corrupt) // 2] ^= 1
            with replace(image, corrupt):
                rejected["damaged_image"] = invoke(cmd, *run, "--check", error="E_STALE_TASK")
            with replace(folder / "task.json", (out / "1/task.json").read_bytes()):
                rejected["earlier_receipt"] = invoke(cmd, *run, "--check", error="E_STALE_TASK")
            swapped = pad.read_bytes().replace(b"valid", b"TEMP").replace(b"rst", b"valid")
            with replace(pad, swapped.replace(b"TEMP", b"rst")):
                rejected["swapped_pads"] = invoke(cmd, *run, "--check", error="E_STALE_TASK")
            checked = json.loads(invoke(cmd, *run, "--check"))
            require(checked["verified"] is True, "no recovery verification")
    require(len({record["tool_seed"] for record in runs}) == len(SEEDS), "repeated routing seed")
    return runs, rejected


def simulate(compiler, engine):
    with tempfile.TemporaryDirectory() as temp:
        source_inputs(Path(temp))
        return check_native(compiler, Path(temp), engine)


def reference(compiler, part, out):
    out.mkdir()
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp) / "work"
        work.mkdir()
        source_inputs(work)
        runs, rejected = check_external(compiler, part, work, Path(temp) / "gmrestore", out)
    return dict(execution="external_only", crosschecks=runs, rejected=rejected,
                recovered_seed=SEEDS[-1], independent_routing=False, signoff=False)


def check(compiler, part, out, jit=None):
    compiler = compiler.resolve(strict=True)
    out = out.absolute()
    out.mkdir()
    archive = out / "native"
    archive.mkdir()
    layers = {}
    errors = []

    def run(name, operation, *args, needs=()):
        started = monotonic()
        missing = [key for key in needs if layers[key]["status"] != "passed"]
        if missing:
            result = dict(status="not_run", requires=missing)
        else:
            try:
                result = dict(status="passed", result=operation(*args))
            except Exception as error:
                # Keep the first exception for each layer. A production failure
                # must not prevent independent external tools from running.
                errors.append(error)
                result = dict(status="failed", error=traceback.format_exc())
        result["elapsed_seconds"] = monotonic() - started
        destination = out / f"{name}.json"
        destination.parent.mkdir(parents=True, exist_ok=True)
        native_images.record(destination, result)
        layers[name] = dict(status=result["status"], elapsed_seconds=result["elapsed_seconds"])
        print(part, name, result["status"], flush=True)

    run("interpreter", simulate, compiler, "interpreter")
    if jit is not None:
        run("orc", simulate, jit, "orc")
    run("native/rejections", native_images.rejects, compiler, part)
    for seed in SEEDS:
        made = []
        for variant in native_images.VARIANTS:
            row = archive / str(seed) / variant
            prefix = f"native/{seed}/{variant}/"
            production, replay = prefix + "production", prefix + "image_replay"
            run(production, native_images.produce, compiler, part, row, seed)
            made.append(production)
            run(replay, native_images.replay, part, row, needs=[production])
            run(prefix + "graph", native_images.graph, part, row, seed, needs=[replay])
            if variant in native_images.FIRST:
                run(prefix + "first_difference", native_images.replay, part, row, True, needs=[production])
        run(f"native/{seed}/changes", native_images.compare, archive / str(seed), needs=made)
    run("native/mixed_report", native_images.mixed_report, part, archive / str(SEEDS[-1]), SEEDS[-1],
        needs=[f"native/{SEEDS[-1]}/original/production", f"native/{SEEDS[-1]}/triple/production"])
    run("external", reference, compiler, part, out / "reference")
    summary = dict(scope=TOP, target=part, layers=layers, seeds=SEEDS, signoff=False,
                   status="failed" if errors else "passed",
                   board=dict(programming="not_run", power_on="not_run", electrical="not_run"))
    text = json.dumps(summary, indent=2) + "\n"
    save_report(new_report(out / "summary.json"), text)
    print(text, end="")
    if errors:
        raise ExceptionGroup("Stage 183 boardless acceptance failed", errors)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("part", choices=("hx8k", "ccgm1a1"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--jit", type=Path)
    options = parser.parse_args()
    check(options.compiler, options.part, options.out, options.jit)
