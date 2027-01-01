"""Host-side boardless cross-check. Only native tools run in the isolated process."""
import argparse
from collections import Counter
from contextlib import contextmanager
import json
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report, save_report
from experiments.stage36a.audit import memory
from experiments.stage39b.shared import samples
from experiments.stage133bind.sandbox import libs
from experiments.stage135packages.isolate import isolate
from experiments.through172.physical.coverage import endpoints
from . import up5k

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SEEDS = (1, 7, 41)
# Pin counts, frequencies and replay lengths are independent of the package declaration.
CASES = {
    "hx1k": ("tq144", 84, 25, 3079),
    "hx8k": ("ct256", 50, 100, 1043),
    "up5k": ("sg48", 31, 20, 2399),
}


def require(ok, detail):
    if not ok:
        raise AssertionError(detail)


def read(path):
    return json.loads(path.read_bytes())


def call(cmd, *args, reject=None):
    result = subprocess.run([*cmd, *args], capture_output=True, text=True, timeout=180)
    if reject:
        require(result.returncode == 1 and not result.stdout and reject in result.stderr,
                (args, reject, result.returncode, result.stdout[:256], result.stderr[-2048:]))
        return
    require(result.returncode == 0, (args, result.returncode, result.stderr[-4096:]))
    return json.loads(result.stdout)


@contextmanager
def change(path, replacement):
    # Only change files in this run's temporary directory; never touch archived results.
    original = path.read_bytes()
    require(original != replacement, f"fault did not change {path}")
    try:
        path.write_bytes(replacement)
        yield
    finally:
        path.write_bytes(original)


def lanes():
    for n in range(522):
        a, b = (13*n + 4) % 256, (37*n + 5) % 256
        rst = n % 261 == 0

        def pins(age):
            left, right = (a + age) % 256, (b + 3*age) % 256
            return dict(a=left, b=right, copy_a=left, copy_b=right)

        row = dict(inputs=dict(rst=int(rst), data_a=a, data_b=b), expect=pins(n % 261))
        if n:
            row["before"] = pins((n-1) % 261)
        yield row


def native(cmd, work, part):
    if part == "hx8k":
        rows = list(lanes())
        args = ["TraceTop.xum", "--lib", "TraceLane.xum", "-P", "RIGHT_STEP=3",
                "--timing", "board.xumt", "--timing", "right.xumt"]
    else:
        args = ["source.xum", "--image", "DATA=data.hex"]
        if part == "hx1k":
            rows = []
            for _, inputs, before, after in samples(256):
                row = dict(inputs=inputs, expect=after)
                if before is not None:
                    row["before"] = before
                rows.append(row)
        else:
            rows = list(up5k.vectors())
    events = part == "up5k"
    (work / "native.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    out = subprocess.run([*cmd, *args, "--events" if events else "--sim", "native.jsonl"],
                         capture_output=True, timeout=90)
    require(out.returncode == 0, out.stderr[:1024])
    actual = list(map(json.loads, out.stdout.splitlines()))
    n = {"hx1k": 1540, "hx8k": 522, "up5k": 1600}[part]
    total = {"events" if events else "samples": n, "checked": n, "engine": "interpreter", "status": "ok"}
    require(len(actual) == n + 1 and actual[-1] == total, (part, actual[-1]))
    for index, (source, observed) in enumerate(zip(rows, actual[:-1], strict=True), 1):
        expected = dict(after=source["expect"])
        if events:
            expected["event"] = index
        else:
            expected.update(sample=index, before=source.get("before"))
        require(expected == observed, (part, index, expected, observed))
    return total


def pads(ice, package, part):
    # Resolve PCF locations independently from IceStorm's text database,
    # rather than accepting the implementation tool's own success message.
    footprint, count, _, _ = CASES[part]
    db = ice / "share/fpga-icestorm/chipdb" / f"chipdb-{part[-2:]}.txt"
    table = db.read_text().split(f".pins {footprint}\n", 1)[1].split("\n\n", 1)[0]
    bels = {pin: f"X{x}/Y{y}/io{i}" for pin, x, y, i in map(str.split, table.splitlines())}
    pins = re.findall(r"^set_io (\S+) (\S+)$", (package / "pins.pcf").read_text(), re.M)
    sites = {port: bels[pin] for port, pin in pins}
    require(len(pins) == len(sites) == len(set(sites.values())) == count, (part, sites))
    return sites


def audit_route(part, out, seed, sites, result):
    footprint, _, frequency, observations = CASES[part]
    selected, observed = result["selected"], result["observed"]
    require(result["format"] == "xumi-physical-crosscheck-v1"
            and result["execution"] == "external_only" and not result["missing"]
            and result["board"] == "not_run" and result["signoff"] is False
            and selected["part"] == part and selected["package"] == footprint
            and selected["task"] == f"ice40.{part}:route", result)
    task = read(out / "task.json")
    require(task["task"] == selected["task"] and task["params"]["seed"] == seed, task["params"])
    outputs = {file: digest for step in task["steps"] for file, digest in step["outputs"].items()}
    for key in ("synthesis", "route", "routing", "image", "decode", "roundtrip", "timing", "restoration",
                "mapped_replay", "routed_replay", "decoded_replay"):
        item = observed[key]
        if part == "up5k" and key in ("decoded_replay", "restoration"):
            require(item["status"] == "not_run", item)
            continue
        expected = {"timing": "setup_estimate", "roundtrip": "identical"}.get(key, "produced")
        if key.endswith("_replay"):
            expected = "checked"
            log = (out / item["file"]).read_text().splitlines()
            check = f"PASS samples={observations}" + (" writes=121" if part == "up5k" else "")
            require(log[0] == check, (part, key, log[:2]))
        require(item["status"] == expected and outputs[item["file"]] == item["sha256"], item)

    image = (out / "route.bin").read_bytes()
    require(image and image == (out / "roundtrip.bin").read_bytes(), "roundtrip mismatch")
    top = read(out / "routed.json")["modules"]["top"]
    config = top["settings"]
    require((config["arch.type"], config["arch.package"]) == (part, footprint)
            and all(int(config[key], 2) == 1 for key in ("place", "route")), config)
    pin_sites = {name.removesuffix("$sb_io"): c["attributes"]["NEXTPNR_BEL"]
                 for name, c in top["cells"].items() if c["type"] == "SB_IO"}
    require(pin_sites == sites, (part, "pin mismatch", pin_sites.items() ^ sites.items()))
    for name, port in top["ports"].items():
        for i, bit in enumerate(port["bits"]):
            label = name if len(port["bits"]) == 1 else f"{name}[{i}]"
            pins = top["cells"][label + "$sb_io"]["connections"]["PACKAGE_PIN"]
            require(pins == [bit], (part, label, pins, bit))

    timing = read(out / "report.json")
    cells = Counter(c["type"] for c in top["cells"].values())
    require({k: v["used"] for k, v in timing["utilization"].items() if v["used"]} == cells, cells)
    require(cells["ICESTORM_RAM"] == (part != "hx8k") and cells["ICESTORM_DSP"] == (part == "up5k"),
            (part, "unexpected hard block count", cells))
    clocks = {"clk", "probe"} if part == "up5k" else {"clk"}
    require(set(timing["fmax"]) == {n + "$SB_IO_IN_$glb_clk" for n in clocks}, timing["fmax"])
    for name, freq in timing["fmax"].items():
        event = "posedge " + name
        critical, = [p for p in timing["critical_paths"] if p["from"] == p["to"] == event]
        delay = sum(s["delay"] for s in critical["path"])
        require(freq["achieved"] >= freq["constraint"] == frequency
                and abs(1000/freq["achieved"] - delay) < .01, (name, freq, delay))
    row = dict(seed=seed, tool_seed=config["seed"], pins=len(sites), bitstream_bytes=len(image),
               cells=cells, fmax=timing["fmax"], mapped_samples=observations, routed_samples=observations,
               board="not_run", hold="not_checked", external_io="not_checked", signoff=False)
    if part == "up5k":
        require((out / "mapped.log").read_text().splitlines()[1]
                == "RAM write_edges=800 writes=121 reads=756 holds=42", "missing UP5K RAM probes")
        row.update(decoded_replay="not_run", physical_writes=121, reads=756, holds=42)
        return row
    restored = read(out / "restore.json")
    require(observed["restoration"]["scope"] == "configuration"
            and restored["routing"] == "nextpnr" and restored["independent_routing"] is False
            and restored["board"] == "not_run"
            and restored["logic_cells"] == cells["ICESTORM_LC"]
            and restored["lut_bits"] == 16 * cells["ICESTORM_LC"]
            and restored["ram_init_bits"] == 4096 * cells["ICESTORM_RAM"], restored)
    coverage = endpoints(top, timing, (out / "routing.sdf").read_text())
    require(coverage["checked_pins"] > 0, coverage)
    row.update(restore=restored, restored_samples=observations, register_coverage=coverage)
    if part == "hx1k":
        memory(read(out / "map/mapped.json")["modules"]["Ram"]["cells"], "SB_RAM40_4K", False)
        memory(top["cells"], "ICESTORM_RAM", False)
        memory(read(out / "restored.json")["modules"]["top"]["cells"], "ICESTORM_RAM", False)
        # MAPPED rejects an incorrect physical WCLK, mask, address, input or stored word.
        row.update(physical_writes=736, written_bits=5952)
    else:
        args = task["steps"][0]["args"]
        require(task["project"]["identity"] and task["parameters"] == {"RIGHT_STEP": "3"}
                and len(task["libraries"]) == 1 and args.count("--timing") == 2
                and args.count("--lib") == 1 and "RIGHT_STEP=3" in args, args)
    return row


def fixture(work, part):
    """Install one reviewed package and its external inputs, never the repository."""
    package = work / "package"
    shutil.copytree(ROOT / "extensions/ice40/boardless" / part, package)
    args = [f"ice40.{part}:route", "--extension", package, "--locked", work / "task.lock",
            "--part", part, "--package", CASES[part][0], "--require", "timing",
            "--require", "roundtrip", "--require", "mapped_replay", "--require", "routed_replay"]

    def add(key, src, name):
        path = shutil.copyfile(src, work / name)
        args.extend(["--input", f"{key}={path}"])

    if part == "hx8k":
        shutil.copytree(ROOT / "examples/mapping", work, dirs_exist_ok=True)
        args.extend(["--project", work / "xumi.toml", "--config", "split"])
        add("bench", HERE / "lanes_tb.v", "bench.v")
    else:
        add("image", HERE.parent / "stage36a/data.hex", "data.hex")
        src, bench = (("stage39b/Manual.xum", "stage175/ram_tb.v") if part == "hx1k"
                      else ("stage154/lookup.xum", "stage175/lookup_tb.v"))
        add("source", HERE.parent / src, "source.xum")
        add("bench", HERE.parent / bench, "bench.v")
    if part != "up5k":
        add("tiles", HERE.parent / "stage135/tiles.toml", "tiles.toml")
        args.extend(["--require", "decoded_replay"])
    return args


def faults(cmd, work, part, args):
    out = work / "failed"

    def reject(options, expected):
        call(cmd, "physical", "crosscheck", *options, "--trust", "--out", out, reject=expected)
        require(not out.exists(), "failed cross-check published outputs")

    if part == "up5k":
        options = [*args, "--require", "decoded_replay"]
        plan = call(cmd, "physical", "plan", *options)
        require(plan["status"] == "blocked" and plan["missing"] == ["artifact:decoded_replay"], plan)
        reject(options, "E_PHYSICAL_MISSING")
        return ["unsupported_decoded_replay"]
    if part == "hx8k":
        options = list(args)
        options[options.index("ct256")] = "tq144"
        plan = call(cmd, "physical", "plan", *options)
        require(plan["status"] == "blocked" and plan["missing"] == ["package:tq144"], plan)
        reject(options, "E_PHYSICAL_MISSING")
        return ["wrong_package"]
    model = work / "cells_sim.v"
    without_model = list(args)
    index = without_model.index(f"model={model}")
    del without_model[index-1:index+1]
    missing = call(cmd, "physical", "plan", *without_model)
    require(missing["status"] == "blocked" and missing["missing"] == ["input:model"], missing)
    reject(without_model, "E_PHYSICAL_MISSING")
    with change(model, model.read_bytes() + b"\n"):
        reject(args, "E_INPUT")
    image = work / "data.hex"
    rows = image.read_text().splitlines()
    rows[173] = f"{int(rows[173], 16) ^ (1 << 11):04x}"
    with change(image, ("\n".join(rows) + "\n").encode()):
        reject(args, "cycle=175 clk=1 raddr=173")
    return ["missing_model", "changed_model", "word_173_bit_11"]


def readback_fault(cmd, work, out):
    # Change a configuration bit of the *active* block, not a spare RAM tile.
    cells = read(out / "routed.json")["modules"]["top"]["cells"]
    bel, = [c["attributes"]["NEXTPNR_BEL"] for c in cells.values() if c["type"] == "ICESTORM_RAM"]
    x, y = re.fullmatch(r"X(\d+)/Y(\d+)/ram", bel).groups()
    args = ["physical", "restore", work / "tiles.toml", out / "routed.json", out / "route.asc"]
    decoded, restored = out / "unpacked.asc", work / "restored.json"
    rows = decoded.read_text().splitlines()
    pos = rows.index(f".ram_data {x} {y}") + 1 + 10
    rows[pos] = f"{int(rows[pos], 16) ^ (1 << 221):064x}"
    bad = work / "bad.asc"
    bad.write_text("\n".join(rows) + "\n")
    call(cmd, *args, bad, "-o", restored, reject="E_PHYSICAL_BITS")
    require(not restored.exists(), "changed RAM data yielded a restored design")
    record = call(cmd, *args, decoded, "-o", restored)
    require(record == read(out / "restore.json")
            and restored.read_bytes() == (out / "restored.json").read_bytes(), record)


def recheck(cmd, out, part, crosscheck):
    def snapshot():
        return {p: p.read_bytes() for p in out.rglob("*") if p.is_file()}

    args = [*crosscheck, "--check"]
    before = snapshot()
    receipt = out / "physical.json"
    tampered = read(receipt)
    tampered["signoff"] = True
    with change(receipt, json.dumps(tampered).encode()):
        call(cmd, *args, reject="E_STALE_TASK")
    image = out / "route.bin"
    data = before[image]
    with change(image, data[:-1] + bytes([data[-1] ^ 1])):
        call(cmd, *args, reject="E_STALE_TASK")
    rejected = ["changed_receipt", "changed_bitstream"]
    if part == "hx8k":
        wrong = list(args)
        wrong[wrong.index("split")] = "shared"
        call(cmd, *wrong, reject="E_STALE_TASK")
        rejected.append("changed_configuration")
    result = call(cmd, *args)
    require(result["verified"] is True and before == snapshot(), "rebuild changed original delivery")
    return rejected


def run_case(xumi, work, part, ice, tools, archive):
    args = fixture(work, part)
    # No EDA executables, external model, device database or shell on the native path.
    local = ["bwrap", "--die-with-parent", "--unshare-all", "--clearenv", "--proc", "/proc",
             "--tmpfs", "/tmp", *libs([xumi]), "--ro-bind", xumi, "/xumi",
             "--bind", work, work, "--chdir", work, "/xumi"]
    call(local, "extensions", "--extension", work / "package", "--write-lock", work / "task.lock")
    blocked = call(local, "physical", "plan", args[0], "--extension", work / "package")
    require(blocked["status"] == "blocked" and "tool:nextpnr" in blocked["missing"], blocked)
    reference = native(local, work, part)
    sites = pads(ice, work / "package", part)
    model = shutil.copyfile(ice / "share/yosys/ice40/cells_sim.v", work / "cells_sim.v")
    args.extend(["--input", f"model={model}"])
    for name, path in tools.items():
        if part != "hx8k" or name != "abc":
            args.extend(["--tool", f"{name}={path}"])
    cmd = isolate(xumi, work, tools, ice)
    plan = call(cmd, "physical", "plan", *args)
    require(plan["status"] == "ready" and not plan["missing"] and plan["lock_status"] == "checked", plan)
    rejected = faults(cmd, work, part, args)
    routes = []
    for seed in SEEDS:
        out = work / str(seed)
        crosscheck = ["physical", "crosscheck", *args, "--trust",
                      "--param", f"seed={seed}", "--out", out]
        result = call(cmd, *crosscheck)
        require(result == read(out / "physical.json"), "physical receipt differs from stdout")
        row = audit_route(part, out, seed, sites, result)
        routes.append(row)
        print(part, seed, row["cells"], row["fmax"], flush=True)
        folder = archive / str(seed)
        folder.mkdir(parents=True)
        for name in ("task.json", "physical.json", "restore.json" if part != "up5k" else "coverage.json"):
            save_report(new_report(folder / name), (out / name).read_text())
    require(len({r["tool_seed"] for r in routes}) == len(SEEDS), "repeated seed identity")
    summary = dict(native=reference, routes=routes, rejected=rejected)
    if part == "hx1k":
        readback_fault(cmd, work, out)
        rejected.append("changed_active_ram_data")
    if part == "up5k":
        summary["joint"] = up5k.audit(cmd, work, tools)
    rejected.extend(recheck(cmd, out, part, crosscheck))
    summary["recovered_and_rebuilt"] = SEEDS[-1]
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("xumi", "out", "nextpnr", "ice"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True)
    xumi = args.xumi.resolve(strict=True)
    ice = args.ice.resolve(strict=True)
    tools = {name: (ice / "bin" / ("yosys-abc" if name == "abc" else name)).resolve(strict=True)
             for name in ("yosys", "abc", "iverilog", "vvp", "icepack")}
    tools["nextpnr"] = args.nextpnr.resolve(strict=True)
    versions = {}
    for name, option in (("nextpnr", "--version"), ("yosys", "-V"), ("iverilog", "-V"), ("vvp", "-V")):
        output = subprocess.check_output([tools[name], option], stderr=subprocess.STDOUT, text=True)
        versions[name] = output.strip().splitlines()[0]
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    cases = {}
    for part in CASES:
        with TemporaryDirectory() as temp:
            work = Path(temp)
            cases[part] = run_case(xumi, work, part, ice, tools, args.out / part)
    summary = dict(revision=revision, versions=versions, cases=cases, execution="external_only",
                   board="not_run", signoff=False)
    save_report(new_report(args.out / "summary.json"), json.dumps(summary, indent=2) + "\n")


if __name__ == "__main__":
    main()
