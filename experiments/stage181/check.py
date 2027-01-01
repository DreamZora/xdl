"""Host-side oracle; every compiler, model, and replay runs in the isolated environment."""
from collections import Counter
from pathlib import Path
import json
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report, save_report
from .isolate import sandbox

HERE = Path(__file__).resolve().parent


def require(ok, detail):
    if not ok:
        raise AssertionError(detail)


def read(path):
    return json.loads(path.read_bytes())


def run(cmd, *args, reject=None):
    proc = subprocess.run([*cmd, *args], text=True, capture_output=True, timeout=180)
    if reject is None:
        require(proc.returncode == 0, (args, proc.returncode, proc.stdout[-512:], proc.stderr[-4096:]))
    else:
        require(proc.returncode != 0 and reject in proc.stderr + proc.stdout,
                (args, reject, proc.returncode, proc.stdout[-512:], proc.stderr[-2048:]))
    return proc.stdout


def count():
    value = 0
    for reset, advance in ([(1, 1)] + [(0, 1)] * 15 + [(0, 0)] + [(0, 1)] * 5 + [(1, 1), (0, 1)]):
        value = 0 if reset else (value + advance) % 16
        yield dict(rst=reset, en=advance), dict(q=value)


def bank():
    # This oracle uses a linear array of bits; neither the RAM model nor
    # the post-route adapter decides what a partially written word means.
    store = [(row * 137 + 23) >> bit & 1 for row in range(2048) for bit in range(10)]
    q = 0

    def word(a):
        return sum(store[10*a + bit] << bit for bit in range(10))

    def step(a, re=1, we=0, data=0, mask=0, rst=0):
        nonlocal q
        previous = q
        if rst:
            q = previous = 0
        elif we:
            for bit in range(10):
                if mask >> bit & 1:
                    store[10*a + bit] = data >> bit & 1
        elif re:
            q = word(a)
        return dict(rst=rst, re=re, we=we, addr=a, data=data, mask=mask), dict(q=q, prev=previous)

    yield step(0, we=1, mask=1023, rst=1)
    for row in range(2048):
        yield step(row)
    yield step(1, re=0, data=1023, mask=1023)
    for bit in range(10):
        row = bit * 201
        yield step(row, we=1, data=1023 - word(row), mask=2**bit)
        yield step(row)
    yield step(2047, re=0, we=1, data=1023, mask=341)
    yield step(2047)
    yield step(2047, re=0, we=1, mask=682)
    yield step(1024, we=1, data=938, mask=1023)
    yield step(1024, we=1)
    yield step(2047, we=1, mask=1023, rst=1)
    for row in reversed(range(2048)):
        yield step(row)
    yield step(0, re=0)


def native(cmd, work, name):
    vectors = []
    for inputs, expected in bank() if name == "masked_bank" else count():
        vector = dict(inputs=inputs, expect=expected)
        if vectors:
            vector["before"] = vectors[-1]["expect"]
        vectors.append(vector)
    (work / "vectors.jsonl").write_text("".join(json.dumps(item) + "\n" for item in vectors))
    options = ["--image", "DATA=table.hex"] if name == "masked_bank" else []
    raw = run(cmd, f"{name}.xum", *options, "--sim", "vectors.jsonl")
    samples = list(map(json.loads, raw.splitlines()))
    n = 4125 if name == "masked_bank" else 24
    total = dict(samples=n, checked=n, engine="interpreter", status="ok")
    require(samples.pop() == total and len(vectors) == n, name)
    for i, (source, sample) in enumerate(zip(vectors, samples, strict=True), 1):
        expected = dict(sample=i, before=source.get("before"), after=source["expect"])
        require(expected == sample, (name, i, expected, sample))
    return total


def rtl(cmd, work, name, samples):
    sim = ["/usr/bin/iverilog", "-g2012", "-s", "bench", "-o", "rtl.vvp", "design.v", "bench.v"]
    options = ["--image", "DATA=table.hex"] if name == "masked_bank" else []
    run(cmd, f"{name}.xum", *options, "--emit", "v", "-o", "design.v")
    run(cmd[:-1], *sim)
    out = run(cmd[:-1], "/usr/bin/vvp", "-N", "rtl.vvp")
    require(out.splitlines()[0] == f"PASS samples={samples}", out)

    if name == "pulse_count":
        design = (work / "design.v").read_text()
        for old, replacement, reject in (
                ("assign q = count;", "assign q = {count[3:2],count[0],count[1]};", "after 1:"),
                ("if (rst)", "if (1'b0)", "after 0:")):
            require(design.count(old) == 1, (old, design))
            (work / "fault.v").write_text(design.replace(old, replacement))
            run(cmd[:-1], *sim[:-2], "fault.v", "bench.v")
            run(cmd[:-1], "/usr/bin/vvp", "-N", "rtl.vvp", reject=reject)


def timing_pins(route, report, event, sdf):
    """Account for all variable FF and 2048x10 TDP RAM timing pins."""
    require(event == "posedge $iopadmap$clk", event)
    expected = set()
    arcs = {}
    for fragment in sdf.replace("\\", "").split("  (CELL\n")[1:]:
        name = re.search(r"\(INSTANCE ([^)]+)\)", fragment)
        if name:
            arcs[name[1]] = fragment
    for name, cell in route["cells"].items():
        if cell["type"] == "CPE_FF":
            inputs, outputs, clock = ["DIN"], ["DOUT"], "CLK"
        elif cell["type"] == "RAM":
            p = cell["parameters"]
            half, = [i for i in (0, 1) if int(p.get(f"RAM_cfg_input_config_a{i}", "0"), 2)]
            require(p[f"RAM_cfg_output_config_a{half}"] == p[f"RAM_cfg_input_config_a{half}"] == "100"
                    and p[f"RAM_cfg_a{half}_writemode"] == "0" and p["RAM_cfg_ecc_enable"] == "00", name)
            clock, = [key for key in cell["connections"] if key.startswith("CLOCK")]
            inputs = [f"ADDRA{half}[{i}]" for i in (4, 5, *range(7, 16))]
            inputs += [f"{bus}[{20*half+i}]" for bus in ("DIA", "WEA") for i in range(10)]
            inputs += [f"{signal}[{2*half}]" for signal in ("ENA", "GLWEA")]
            outputs = [f"DOA[{20*half+i}]" for i in range(10)]
        else:
            continue
        for pin in inputs:
            expected.add((name, pin))
            for edge in ("posedge", "negedge"):
                require(f"(SETUPHOLD ({edge} {pin}) (posedge {clock}) " in arcs[name],
                        ("missing timing check", name, pin, edge))
        for pin in outputs:
            require(f"(IOPATH {clock} {pin} " in arcs[name], ("missing clock to Q", name, pin))
    encountered = {(end["cell"], end["port"]) for net in report["detailed_net_timings"]
                   for end in net["endpoints"] if end["event"] == event}
    require(encountered == expected, ("endpoint mismatch", encountered ^ expected))
    return len(expected)


def check_delivery(out, name, seed, samples, result):
    task = read(out / "task.json")
    selected = result["selected"]
    require(result == read(out / "physical.json") and task["params"]["seed"] == seed and
            result["format"] == "xumi-physical-crosscheck-v1" and result["execution"] == "external_only"
            and not result["missing"]
            and result["board"] == "not_run" and result["signoff"] is False
            and selected["part"] == "CCGM1A1" and selected["package"] == "FBGA324"
            and selected["task"] == task["task"] == "gatemate.ccgm1a1:route", selected)
    outputs = {key: value for step in task["steps"] for key, value in step["outputs"].items()}
    for role in ("synthesis", "route", "routing", "image", "decode", "roundtrip", "restoration",
                 "mapped_replay", "routed_replay", "decoded_replay", "timing"):
        item = result["observed"][role]
        expected = {"roundtrip": "identical", "timing": "setup_estimate"}.get(role, "produced")
        if role.endswith("_replay"):
            expected = "checked"
            lines = (out / item["file"]).read_text().splitlines()
            require(lines[0] == f"PASS samples={samples}", lines[:2])
        require(item["status"] == expected and outputs[item["file"]] == item["sha256"], item)
    image = (out / "image.bit").read_bytes()
    require(image and image == (out / "roundtrip.bit").read_bytes(), "roundtrip mismatch")
    mapped = Counter(cell["type"] for cell in read(out / "mapped.json")["modules"][name]["cells"].values())
    route = read(out / "routed.json")["modules"]["top"]
    settings = route["settings"]
    require(settings["arch.type"] == "CCGM1A1" and all(int(settings[field], 2) == 1
            for field in ("place", "route")), settings)
    placed = Counter(cell["type"] for cell in route["cells"].values())
    restored = read(out / "restore.json")
    ram = name == "masked_bank"
    require(placed["RAM"] == mapped["CC_BRAM_20K"] == int(ram) and
            restored["ram_init_bits"] == 20480*ram and restored["top"] == name and
            restored["flip_flops"] == placed["CPE_FF"] and restored["lut_trees"] == placed["CPE_L2T4"]
            and len(restored["pins"]) == placed["IOSEL"] == (55 if ram else 7)
            and restored["pins"]["clk"] == "X0Y103/GPIO", (mapped, placed, restored))
    report = read(out / "report.json")
    (clock, freq), = report["fmax"].items()
    event = "posedge " + clock
    path, = [p for p in report["critical_paths"] if p["from"] == p["to"] == event]
    delay = sum(item["delay"] for item in path["path"])
    require(freq["achieved"] >= freq["constraint"] == 10 and abs(1000 / freq["achieved"] - delay) < .01,
            (name, freq, delay))
    coverage = timing_pins(route, report, event, (out / "route.sdf").read_text())
    return dict(seed=seed, tool_seed=settings["seed"], pins=len(restored["pins"]),
                setup_endpoints=coverage, physical_writes=13 if ram else 0, written_bits=30 if ram else 0,
                mapped=mapped, placed=placed, samples_per_view=samples, fmax=report["fmax"],
                critical_ns=delay, hold="not_checked", external_io="not_checked", signoff=False,
                image_bytes=len(image), configuration_fields=restored["decoded_fields"],
                ram_init_bits=restored["ram_init_bits"], board="not_run")


def stale(cmd, work, args, out):
    # These are temporary copies in this run. Never mutate an archived receipt.
    for path in [work / "chipdb-CCGM1A1.bin", out / "image.bit", out / "unpacked.txt",
                 out / "routed.json", work / "cells_sim.v", work / "cpesim.v"]:
        model = path.suffix == ".v"
        with path.open("r+b") as handle:
            original = handle.read(1)
            handle.seek(0)
            handle.write(bytes([original[0] ^ 1]))
            handle.flush()
            try:
                run(cmd, *args, "--check", reject="E_INPUT" if model else "E_STALE_TASK")
            finally:
                handle.seek(0)
                handle.write(original)
    verified = json.loads(run(cmd, *args, "--check"))
    require(verified["verified"] is True, verified)


def wrong_bit(cmd, work, helper, out):
    # Modify the active RAM half, repack it, then decode the changed image.
    # A clean round-trip of the wrong configuration must still fail.
    ram, = [cell for cell in read(out / "routed.json")["modules"]["top"]["cells"].values()
            if cell["type"] == "RAM"]
    params = ram["parameters"]
    half, = [str(i) for i in range(2) if int(params.get(f"RAM_cfg_input_config_a{i}", "0"), 2)]
    lines = (out / "unpacked.txt").read_text().splitlines()
    start, = [n + 1 for n, line in enumerate(lines) if line.startswith(".bram_init ")]
    row = lines[start].split()
    position = 5 * int(half)
    row[position] = f"{int(row[position], 16) ^ 1:02x}"
    lines[start] = " ".join(row)
    (work / "wrong.txt").write_text("\n".join(lines) + "\n")
    tools = {step["tool"]: step["program"] for step in read(out / "task.json")["steps"]}
    run(cmd[:-1], tools["gmpack"], "wrong.txt", "wrong.bit")
    run(cmd[:-1], tools["gmunpack"], "wrong.bit", "decoded.txt")
    args = [helper, out / "design.v.map.json", out / "mapped.json", out / "routed.json", out / "route.txt"]
    outputs = [work / "pins.ccf", "view.json", "replay.json"]
    run(cmd[:-1], *args, "decoded.txt", *outputs, reject="configuration differs at .bram ")
    require(not (work / "replay.json").exists(), "fault generated an accepted netlist")
    run(cmd[:-1], *args, out / "unpacked.txt", *outputs)
    require(read(work / "replay.json") == read(out / "restored.json"), "recovery differs")


def exercise(xumi, work, helper, name, archive):
    cmd, args = sandbox(xumi, work, helper)
    for suffix in (".xum", ".toml", ".xumt"):
        shutil.copyfile(HERE / (name + suffix), work / (name + suffix))
    for suffix, target in (("_tb.v", "bench.v"), (".ccf", "pins.ccf")):
        shutil.copyfile(HERE / (name + suffix), work / target)
    if name == "masked_bank":
        shutil.copyfile(HERE / "table.hex", work / "table.hex")
        shutil.copyfile(HERE.parent / "stage132/physical/macro/xc7_pair.v", work / "xc7_pair.v")
        run(cmd[:-1], "/usr/bin/yosys", "-qp", "read_verilog -sv xc7_pair.v; "
            "synth_gatemate -noiopad -noclkbuf -top xc7_pair", reject="no valid mapping")
    args.extend(["--project", work / f"{name}.toml", "--input", f"bench={work}/bench.v",
                 "--input", f"ccf={work}/pins.ccf"])
    plan = json.loads(run(cmd, "physical", "plan", *args))
    require(plan["status"] == "ready" and plan["lock_status"] == "checked"
            and not plan["missing"], plan)
    run(cmd, "physical", "crosscheck", *args, "--out", work / "failed", reject="E_TRUST")
    require(not (work / "failed").exists(), "untrusted crosscheck left artifacts")
    summary = native(cmd, work, name)
    rtl(cmd, work, name, summary["samples"])
    rows = []
    for seed in (1, 7, 41):
        out = work / str(seed)
        command = ["physical", "crosscheck", *args, "--trust", "--param", f"seed={seed}", "--out", out]
        result = json.loads(run(cmd, *command))
        row = check_delivery(out, name, seed, summary["samples"], result)
        rows.append(row)
        print(name, row, flush=True)
        destination = archive / name / str(seed)
        destination.mkdir(parents=True)
        for product in ("task.json", "physical.json", "restore.json", "report.json", "route.sdf",
                        "image.bit", "route.txt", "routed.json", "unpacked.txt"):
            shutil.copyfile(out / product, destination / product)
    require(len({row["tool_seed"] for row in rows}) == 3, "repeated physical seed")
    rejected = ["missing_trust", "wrong_database", "wrong_image", "wrong_decode", "wrong_wiring",
                "wrong_model", "wrong_cpe"]
    if name == "masked_bank":
        wrong_bit(cmd, work, helper, out)
        rejected.extend(["changed_active_ram_init", "unsupported_read_old"])
    else:
        rejected.extend(["swapped_low_bits", "missing_reset"])
    stale(cmd, work, command, out)
    return dict(native=summary, rtl_samples=summary["samples"], routes=rows, rejected=rejected,
                recovery="verified")


def main():
    xumi, archive = map(Path, sys.argv[1:])
    archive.mkdir()
    report = new_report(archive / "crosscheck.json")
    record = dict(implementation="external_only", board="not_run", signoff=False,
                  readback="configuration", independent_routing=False)
    with TemporaryDirectory() as folder:
        root = Path(folder)
        for name in ("pulse_count", "masked_bank"):
            work = root / name
            work.mkdir()
            record[name] = exercise(xumi, work, root / "gmrestore", name, archive)
    save_report(report, json.dumps(record, indent=2) + "\n")


if __name__ == "__main__":
    main()
