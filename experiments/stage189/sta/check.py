"""Compare native delivery with a fresh OpenSTA process for each corner."""

from argparse import ArgumentParser
import json
import os
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from experiments.evidence_output import save_report
from experiments.stage133bind.sandbox import libs
from experiments.stage189.sta.model import CORNERS, decode, library

SAMPLE = HERE.parent / "sample"
TOLERANCE_PS = 0.02
NUMBER = r"(-?\d+\.\d+)"
ORDER = {
    "input.max": ("sampled", "D", "setup"),
    "input.min": ("sampled", "D", "hold"),
    "output.max": ("q", "I", "setup"),
    "output.min": ("q", "I", "hold"),
    "pulse.high": ("sampled", "CLK", "pulse_high"),
    "pulse.low": ("sampled", "CLK", "pulse_low"),
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def expectations(case, corner):
    # Preregistered independently of both analyzers. None denotes a required
    # missing check, not an assumed or unconstrained numeric zero.
    values = {"slow": [9869, 38, 4838, 4997, 4982, 4952],
              "fast": [9885, 41, 4874, 4985, 4977, 4967]}[corner]
    if case == "half":
        values[2] = -12 if corner == "slow" else 24
    if case == "gap" and corner == "fast":
        values[1] = None
    return dict(zip(ORDER, values, strict=True))


def produce(runtime, directory, destination, case, reject=False):
    args = ["implement", "one.xum", "--device-data", ".", "--pins", "pins.json",
            "--out", "/delivery/" + destination.name]
    if reject or case in ("base", "restored"):
        args += ["--opt", "timing-2"]
    cmd = [*runtime, "--ro-bind", directory / "input", "/input", "--chdir", "/input",
           "--bind", destination.parent, "/delivery", "/xumi", *args]
    process = subprocess.run(cmd, text=True, capture_output=True, timeout=30)
    label = "rejection" if reject else "production"
    save_report(directory / (label + ".command.json"), json.dumps(args) + "\n")
    save_report(directory / (label + ".stderr"), process.stderr)
    if reject:
        require(process.returncode == 1 and not process.stdout and "E_IMPLEMENT" in process.stderr,
                (case, process.returncode, process.stderr))
        require(not destination.exists(), f"{case}: published an ineligible candidate")
        return
    require(process.returncode == 0, (case, process.returncode, process.stderr))
    for file in ["image.bit", "report.json", "circuit.json", "layout.json"]:
        path = destination / file
        require(path.is_file() and not path.is_symlink(), path)


def read_slack(name, raw, status):
    value = float(raw) * 1000
    require(status == ("VIOLATED" if value < 0 else "MET"), (name, raw, status))
    return value


def path_check(name, body):
    if body.strip() == "No paths found.":
        return None, None
    endpoint, side = name.split(".")
    at_input = endpoint == "input"
    start, end = ("d", "ff") if at_input else ("ff", "q")
    tokens = [f"Startpoint: {start} ", f"Endpoint: {end} ", f"Path Type: {side}",
              "clock root (rise edge)", "ff/CK (STORE)"]
    if at_input:
        tokens.extend(["dp/Y (DATA_PAD)", "entry/Y (DATA_SWITCH)", "ff/D (STORE)",
                       "library setup time" if side == "max" else "library hold time"])
    else:
        tokens.extend(["ff/Q (STORE)", "route/Y (OUT_SWITCH)", "qp/Y (OUT_PAD)",
                       "output external delay", "clock root (fall edge)"])
    for token in tokens:
        require(token in body, f"{name}: missing {token} in OpenSTA report")
    matches = re.findall(NUMBER + r"\s+slack \((\w+)\)", body)
    require(len(matches) == 1, f"{name}: expected one measured slack")
    # Check the increments of the two real clock stages. The absolute time
    # column can include a whole capture period, and must not be used here.
    insertion = 0.0
    for pin in ["cp/Y (CLOCK_PAD)", "tree/Y (CLOCK_SWITCH)"]:
        rows = re.findall(NUMBER + r"\s+" + NUMBER + r"\s+\^\s+" + re.escape(pin), body)
        require(len(rows) == 1, f"{name}: missing or duplicate clock stage {pin}")
        insertion += 1000 * float(rows[0][0])
    return read_slack(name, *matches[0]), round(insertion, 6)


def parse(log):
    require(not re.search(r"(Warning|Error):", log), "OpenSTA diagnostic; inspect sta.log")
    require(log.rstrip().endswith("END"), "truncated OpenSTA log")
    _, *blocks = log.split("CHECK ")
    require(len(blocks) == 5, "missing or repeated OpenSTA query")
    measured, clocks = {}, {}
    for block in blocks:
        name, _, body = block.partition("\n")
        if name == "pulse":
            rows = re.findall(r"ff/CK \((high|low)\)\s+" + (NUMBER + r"\s+") * 3
                              + r"\((\w+)\)", body)
            require(len(rows) == 2, f"expected both pulse widths on ff/CK: {body}")
            for level, limit, width, slack, status in rows:
                key = "pulse." + level
                require(key not in measured, f"duplicate {key}")
                measured[key] = read_slack(key, slack, status)
                minimum = {"high": 20, "low": 30}[level]
                require(abs(float(limit) * 1000 - minimum) <= TOLERANCE_PS
                        and abs(float(width) * 1000 - minimum - measured[key]) <= TOLERANCE_PS,
                        f"{key}: inconsistent pulse-width result")
        else:
            require(name in ORDER and name not in measured, f"unknown or repeated {name}")
            measured[name], clocks[name] = path_check(name, body)
    require(measured.keys() == ORDER.keys(), f"incomplete checks: {measured}")
    return measured, clocks


def opensta(executable, directory, netlist, case, corner):
    directory.mkdir()
    gap = case == "gap" and corner == "fast"
    save_report(directory / "decoded.v", netlist)
    for late, filename in enumerate(["early.lib", "late.lib"]):
        save_report(directory / filename, library(corner, late, gap))
    external = "4.950" if case == "half" else "0.100"
    save_report(directory / "run.tcl", f"set output_max {external}\n"
                + (HERE / "reference.tcl").read_text())
    run = subprocess.run([executable, "-no_init", "-no_splash", "-exit", "run.tcl"],
                         cwd=directory, text=True, timeout=30, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT)
    save_report(directory / "sta.log", run.stdout)
    require(run.returncode == 0, f"{directory}: OpenSTA returned {run.returncode}")
    try:
        return parse(run.stdout)
    except ValueError as exc:
        raise ValueError(f"{directory}/sta.log: {exc}") from exc


def compare(case, corner, evidence, native):
    expected = expectations(case, corner)
    external, clocks = evidence
    rows = native["corners"][corner]["checks"]
    records = {(r["endpoint"], r["pin"], r["check"]): r for r in rows}
    require(len(rows) == len(records) == 6 and records.keys() == set(ORDER.values()),
            f"{case}/{corner}: unexpected native endpoint inventory: {records.keys()}")
    native_margins = {}
    for key, endpoint in ORDER.items():
        name = f"{case}/{corner}/{key}"
        target = expected[key]
        row = records[endpoint]
        raw = row["slack_ps"]
        native_margins[key] = raw
        if target is None:
            require(external[key] is None and raw is None and "missing hold" in row["missing"],
                    f"{name}: missing check concealed: {external[key]}, {row}")
            continue
        require(external[key] is not None and abs(external[key] - target) <= TOLERANCE_PS,
                f"{name}: OpenSTA {external[key]} vs {target} ps")
        require(raw == str(target) and row["missing"] is None and row["clock"] == "clk",
                f"{name}: native vs {target} ps: {row}")
        if key.startswith("pulse"):
            continue
        at_input = key.startswith("input")
        require(row["launch_rising"] and row["capture_rising"] == at_input,
                f"{name}: wrong reference edge")
        early = at_input == key.endswith("max")
        insertion = {"slow": (10, 18), "fast": (5, 8)}[corner][int(not early)]
        field = "capture_ps" if at_input else "launch_ps"
        require(abs(clocks[key] - insertion) <= TOLERANCE_PS and row["path"][field] == insertion,
                f"{name}: clock insertion {clocks[key]} or {row['path'][field]} vs {insertion} ps")
    return dict(expected_ps=expected, opensta_ps=external, native_ps=native_margins,
                clock_insertion_ps=clocks)


def run_case(runtime, sta, out, case):
    directory = out / case
    source = directory / "input"
    source.mkdir(parents=True)
    for file in ["one.xum", "pins.json", "device.toml"]:
        text = (SAMPLE / file).read_text()
        if case == "half" and file == "one.xum":
            require(text.count("min -25ps max 100ps") == 1, "output constraint changed")
            text = text.replace("min -25ps max 100ps", "min -25ps max 4950ps")
        if case == "gap" and file == "device.toml":
            require(text.count("store.hold.CLK = 7") == 1, "fast hold arc changed")
            text = text.replace("store.hold.CLK = 7", "")
        save_report(source / file, text)

    retry = out / "retry" / "bundle"
    if case in ("half", "gap"):
        produce(runtime, directory, retry, case, reject=True)
    delivery = retry if case == "restored" else directory / "native" / "bundle"
    if case != "restored":
        delivery.parent.mkdir()
    produce(runtime, directory, delivery, case)
    image = (delivery / "image.bit").read_bytes()
    netlist = decode(image)
    for bit in range(4):
        try:
            decode(bytes([image[0] ^ (1 << bit)]))
        except ValueError as exc:
            require(f"disabled bit {bit}" in str(exc), exc)
        else:
            raise ValueError(f"ignored missing connection at bit {bit}")

    # Establish both external measurements before opening the producer's report.
    measurements = {corner: opensta(sta, directory / corner, netlist, case, corner)
                    for corner in CORNERS}
    report = json.loads((delivery / "report.json").read_text())
    scenarios = report["timing_analysis"]["scenarios"]
    status = {"half": "violated", "gap": "incomplete"}.get(case, "met")
    require(scenarios["status"] == status and scenarios["corners"].keys() == CORNERS.keys(),
            f"{case}: wrong native coverage status or corner set")
    results = {name: compare(case, name, evidence, scenarios)
               for name, evidence in measurements.items()}
    return dict(image=image.hex(), status=status, results=results)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--xumi", type=Path, required=True)
    parser.add_argument("--sta", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    xumi, sta = (p.resolve(strict=True) for p in [args.xumi, args.sta])
    out = args.out.absolute()
    out.mkdir()
    (out / "retry").mkdir()
    runtime = ["bwrap", "--die-with-parent", "--unshare-all", "--clearenv", "--tmpfs", "/tmp",
               "--ro-bind", xumi, "/xumi", *libs([xumi])]
    version = subprocess.check_output([sta, "-version"], text=True, timeout=10).strip()
    save_report(out / "version.txt", version + "\n")
    cases = {}
    for case in ["base", "half", "gap", "restored"]:
        cases[case] = run_case(runtime, sta, out, case)
        save_report(out / case / "comparison.json", json.dumps(cases[case], indent=2) + "\n")
        print(f"{case}: image {cases[case]['image']}, {cases[case]['status']}", flush=True)
    require(cases["base"] == cases["restored"], "recovery differs from the original")
    receipt = dict(revision=os.environ.get("GITHUB_SHA"), sta_version=version, cases=cases)
    save_report(out / "comparison.json", json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    main()
