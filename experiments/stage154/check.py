"""Host-side replay of the pinned multimode task, without the repo in the runner."""
import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from experiments.stage135packages.isolate import isolate, task

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TASK = "ice40.telemetry:route"


def check(ok, detail):
    if not ok:
        raise AssertionError(detail)


def vectors():
    table = [(i * 0x9e37 + 0x5a91) & 65535 for i in range(256)]
    before = {"product": None, "seen": None}
    index = pair = active = 0
    stages = [0] * 3
    for cycle in range(800):
        rst, clear = int(cycle in (0, 502)), int(cycle in (0, 480))
        step = int(cycle % 19 != 3)
        write = int(281 <= cycle < 529 and cycle % 24 < 12)
        data = (13 * cycle + 42) & 255
        sample = int(cycle % 2 == 0 and not 300 <= cycle < 320)
        pins = dict(clk=0, probe=0, rst=rst, clear=clear, step_in=step, we=write, data=data)
        yield dict(inputs=pins, expect=before)
        if sample:
            stages = [0] * 3 if clear else [active, *stages[:2]]
        value = 0 if rst else (pair >> 8) * (pair & 255)
        if rst:
            index = pair = active = 0
        else:
            active = write
            old = index
            if step:
                pair = table[old]
                index = (index + 1) % 256
            if write:
                table[old] = 256 * old + data
        before = dict(product=value, seen=stages[2])
        yield dict(inputs=dict(pins, clk=1, probe=sample), expect=before)


def checked(cmd, *args, status=0, error=None):
    result = subprocess.run([*cmd, *args], capture_output=True, text=True, timeout=90)
    check(result.returncode == status, (args, result.returncode, result.stderr[-600:], result.stdout[-300:]))
    if error:
        check(error in result.stderr and not result.stdout, (error, result.stderr[-600:]))
    else:
        return json.loads(result.stdout)


@contextmanager
def inject(delivery, name, value):
    """Corrupt a disposable copy, preserving the receipt binding to reach semantic checks."""
    path = delivery / name
    record = delivery / "task.json"
    contents = path.read_bytes()
    original = record.read_bytes()
    try:
        task_receipt = json.loads(original)
        step, = (s for s in task_receipt["steps"] if name in s["outputs"])
        path.write_bytes(value)
        step["outputs"][name] = hashlib.sha256(value).hexdigest()
        record.write_text(json.dumps(task_receipt))
        yield
    finally:
        path.write_bytes(contents)
        record.write_bytes(original)


def faults(delivery, audit, root):
    sdf = (delivery / "routing.sdf").read_bytes()
    for target, message in ((b"(IOPATH A_0 O_0 ", "A_0->O_0"),
                            (b"(IOPATH RCLK RDATA_15 ", "RCLK->RDATA_15"),
                            (b"(SETUPHOLD (negedge WDATA_0)", "WDATA_0 negedge")):
        new = b"".join(row for row in sdf.splitlines(True) if target not in row)
        check(new != sdf, target)
        with inject(delivery, "routing.sdf", new):
            timing = audit(status=1)["timing"]
            bad = timing["joint"]
            check(timing["status"] == "incomplete" and len(bad["missing"]) == 1 and
                  message in bad["missing"][0], bad)
    report = json.loads((delivery / "report.json").read_bytes())
    paths = report["detailed_net_timings"]
    item, = [net for net in paths if net["net"] == "active"]
    item["endpoints"] = []
    with inject(delivery, "report.json", json.dumps(report).encode()):
        missing = audit(status=1)["timing"]["joint"]["missing"]
        check(len(missing) == 1 and "meta" in missing[0], missing)
    route = delivery / "routed.json"
    old = route.read_bytes()
    design = json.loads(old)
    cells = design["modules"]["top"]["cells"]
    dsp, = [c for c in cells.values() if c["type"] == "ICESTORM_DSP"]
    pins = dsp["connections"]
    pins["A_0"], pins["A_1"] = pins["A_1"], pins["A_0"]
    broken = json.dumps(design).encode()
    route.write_bytes(broken)
    audit(status=2, error="task receipt does not bind routed.json")
    route.write_bytes(old)
    with inject(delivery, "routed.json", broken):
        audit(status=2, error="wrong operand on A_0")
    model = root / "cells_sim.v"
    original = model.read_text()
    contract = root / "package/coverage.toml"
    normal = contract.read_text()
    receipt = delivery / "task.json"
    good = receipt.read_bytes()
    # This intentionally faulty installation has a consistent contract/lock.
    # The model inventory alone must not count it as executable.
    try:
        black = original.replace("module SB_MAC16 (", "(* blackbox *) module SB_MAC16 (")
        check(black != original, "missing primitive")
        model.write_text(black)
        changed = normal.replace(hashlib.sha256(original.encode()).hexdigest(),
                                 hashlib.sha256(black.encode()).hexdigest())
        contract.write_text(changed)
        data = json.loads(good)
        data["lock"]["packages"]["ice40.telemetry"]["files"]["coverage.toml"] = hashlib.sha256(changed.encode()).hexdigest()
        receipt.write_text(json.dumps(data))
        result = audit(status=1)
        check(result["model"]["status"] == "blackbox" and
              "SB_MAC16" in result["model"]["blackboxes"], result["model"])
    finally:
        model.write_text(original)
        contract.write_text(normal)
        receipt.write_bytes(good)
    check(audit()["selected_checks_passed"], "failed recovery")


def check_design(xumi, nextpnr, ice, root, jit):
    tools = {key: Path(shutil.which(name)).resolve()
             for key, name in (("yosys", "yosys"), ("abc", "yosys-abc"), ("iverilog", "iverilog"),
                               ("vvp", "vvp"), ("icepack", "icepack"))}
    tools["nextpnr"] = nextpnr
    cmd = isolate(xumi, root, tools, ice)
    run = task(cmd, root, tools, "ice40/telemetry_native", *tools)
    args = dict(model=Path(shutil.copy(ice / "share/yosys/ice40/cells_sim.v", root)),
                bench=Path(shutil.copy(HERE / "bench.v", root)),
                source=Path(shutil.copy(HERE / "lookup.xum", root)),
                image=Path(shutil.copy(ROOT / "experiments/stage36a/data.hex", root)))
    files = list(vectors())
    (root / "events").write_text("".join(json.dumps(r) + "\n" for r in files))
    for engine in (["interpreter","orc"] if jit else ["interpreter"]):
        trace = subprocess.run([*cmd, "lookup.xum", "--image", "DATA=data.hex", "--events", "events",
                                "--engine", engine], capture_output=True, timeout=45)
        check(trace.returncode == 0, trace.stderr[:600])
        rows = list(map(json.loads, trace.stdout.splitlines()))
        check(rows[-1] == dict(checked=1600, events=1600, engine=engine, status="ok"), rows[-1])

    for seed in (1, 7, 41):
        out = root / str(seed)
        settings = [f"seed={seed}"]
        run(TASK, out, params=settings, **args)

        def audit(**kwargs):
            return checked(cmd, "coverage", "package/coverage.toml", "--receipt", out / "task.json",
                           "--model-root", root, "--elaborate", "--iverilog", tools["iverilog"],
                           "--yosys", tools["yosys"], **kwargs)

        result = audit()
        main = result["timing"]
        joint = main["joint"]
        device = json.loads((out / "report.json").read_text())
        ram, mul = (joint["blocks"][role] for role in ("ram", "product"))
        check(main["measured_pins"] == 16 and joint["secondary"]["measured_pins"] == 1
              and result["model"]["status"] == "elaborated" and joint["missing"] == []
              and ram["observed_arcs"] == 16 and ram["observed_pins"] == 50
              and ram["observed_checks"] == 100 and mul["observed_arcs"] == 204
              and mul["source"]["at"]["line"] == 16 and ram["source"]["at"]["line"] == 12,
              joint)
        for timing in (main, joint["secondary"]):
            path, = (p for p in device["critical_paths"] if p["from"] == p["to"] == timing["event"])
            delay = sum(round(1000*s["delay"]) for s in path["path"])
            check(timing["slack_ps"] == 50000-delay and timing["critical_ps"] == delay, timing)
        src = joint["critical_sources"][main["event"]]
        summary = {s: [(site["path"], site["line"], site["bits"]) for site in src[s]["sources"]]
                   for s in ("start","end")}
        for name in ("mapped","packed"):
            check((out/f"{name}.log").read_text().startswith("PASS samples=2399 writes=121\n"), name)
        print(seed, main["critical_ps"], joint["secondary"]["critical_ps"], summary,
              device["utilization"]["ICESTORM_LC"]["used"], (out / "route.bin").stat().st_size,
              flush=True)
        if seed == 41:
            faults(out, audit, root)
            run(TASK, out, params=settings, check=True, **args)
            print("SDF, clock crossing, operand, receipt, black box, recovery and rebuild passed.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("xumi", type=Path)
    parser.add_argument("nextpnr", type=Path)
    parser.add_argument("ice", type=Path)
    parser.add_argument("--static-orc", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        check_design(args.xumi.resolve(strict=True), args.nextpnr.resolve(strict=True),
                     args.ice.resolve(strict=True), Path(tmp), args.static_orc)


if __name__ == "__main__":
    main()
