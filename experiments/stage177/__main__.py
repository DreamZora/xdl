"""Check native VCD observations in isolation against public oracles and four external views."""
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage133bind.sandbox import isolate
from . import (LEAF, PATTERN, TOP, arguments, arguments_for, bits_at, compare, fixture, indexed,
               prepare, probes, publish, reference, require, vcd, write_rows)


def run(work, *cmd, code=0):
    result = subprocess.run(cmd, cwd=work, text=True, capture_output=True, timeout=60)
    require(result.returncode == code, (cmd, result.returncode, result.stderr, result.stdout[:300]))
    return result


def external(work, cli, source, target, phases):
    """Sample Icarus at rising and just before rising; do not align by arbitrary VCD ticks."""
    dut = "design." + target
    run(work, *cli, *source, "--emit", target, "-o", dut)
    if target in ("rtlil", "gates"):
        run(work, "yosys", "-q", "-p",
            f"read_rtlil {dut}; hierarchy -check -top Capture; check -assert; write_verilog -noattr net.v")
        dut = "net.v"
    mode = "-g2012" if target == "sv" else "-g2005"
    run(work, "iverilog", mode, "-tnull", dut)
    run(work, "iverilog", mode, "-o", "test", f"-DSAMPLES={len(PATTERN)}", dut, "tb.v")
    waveform = work / "wave.vcd"
    waveform.unlink(missing_ok=True)
    run(work, "vvp", "test")
    names, frames = vcd(waveform)
    pins = {n: names[n.replace("Capture.", "tb.dut.", 1)] for n in phases[0]}
    require(list(frames)[0] == 0 and max(frames) == 5 * len(PATTERN), "incomplete Icarus recording")
    for event, state in enumerate(phases[1:], 2):
        # The testbench updates inputs at cycle*5 and raises clk two units later.
        # Unchanged low-phase inputs need not produce a VCD change record.
        cycle, high = divmod(event - 1, 2)
        stamp = 5 * cycle + 2 if high else 5 * cycle
        if not high and stamp not in frames:
            stamp -= 1
        observed = {n: bits_at(frames[stamp], pin) for n, pin in pins.items()}
        compare(observed, state, (target, event))


def locate(work, cli, source, periods):
    """Take coordinates from the SV file actually simulated, never from the sidecar."""
    run(work, *cli, *source, "--emit", "map", "-o", "capture.map.json")
    design = work / "design.sv"
    raw = design.read_bytes()

    def query(prefix, token):
        hits = [(str(n), str(line.index(prefix + token) + len(prefix) + 1))
                for n, line in enumerate(raw.splitlines(), 1) if prefix + token in line]
        require(len(hits) == 1, (token, hits))
        line, column = hits[0]
        return [*cli, "wave", "locate", *source, "--map", "capture.map.json", "--target", "sv",
                "--rtl", "design.sv", "--line", line, "--column", column]

    short = "left" if periods[0] == 3 else "right"
    leaf = query(b"module ", b"frame_mark$N$3(")
    instance = json.loads(run(work, *leaf).stdout)
    require(instance["status"] == "unique" and instance["instances"] == ["Capture." + short]
            and instance["matches"][0]["source"]["file"] == LEAF, instance)
    top = query(b"assign mark_a = ", b"left$mark;")
    result = run(work, *top)
    report = json.loads(result.stdout)
    site = report["matches"][0]
    require(report["status"] == "unique" and report["instances"] == ["Capture"]
            and site["object"] == ["signals", "mark_a", "drivers", "drive"]
            and site["precision"] == "bytes" and site["source"]["file"] == TOP
            and site["source"]["line"] == 8, report)
    design.write_bytes(raw[:-1])
    stale = run(work, *top, code=1)
    require(not stale.stdout and "E_STALE_RTL" in stale.stderr and "found EOF" in stale.stderr, stale)
    design.write_bytes(raw)
    require(run(work, *top).stdout == result.stdout, "restored RTL gave a different location")
    return dict(instance=instance["instances"][0], source=site["source"], stale="E_STALE_RTL")


def capture(work, cli, periods):
    prepare(work)
    source = arguments_for(periods)
    good = (work / LEAF).read_text()
    rows, correct = zip(*reference(periods))
    names = list(correct[0])
    require(len(names) == 14 and len(rows) == 322, "wrong fixture size")
    args = ["wave", *source, "--events", "events.jsonl", *probes(names)]
    on_failure = [*args, "--on-failure", "--history", "2", "--out", "fault.vcd"]
    formats = ["v", "sv", "rtlil", "gates"]
    locations = {}
    for faulty in [True, False]:
        if faulty:
            require(good.count("valid & last") == 1, "missing fault site")
            (work / LEAF).write_text(good.replace("valid & last", "last"))
        else:
            (work / LEAF).write_text(good)
            stale = run(work, *cli, *args, "--out", "bad.vcd", "--check", code=1)
            require("E_STALE" in stale.stderr, stale)
        observed, phases = zip(*reference(periods, faulty))
        write_rows(work, observed)
        output = "bad.vcd" if faulty else "fixed.vcd"
        full = [*args, "--out", output]
        receipt = json.loads(run(work, *cli, *full).stdout)
        require(receipt["status"] == "passed", receipt)
        samples = indexed(work / output, names, 1, len(observed))
        for i, state in enumerate(phases[1:], 2):
            compare(samples[2 * i - 1], state, ("wave", i))
        for target in formats:
            external(work, cli, source, target, phases)
        locations[output] = locate(work, cli, source, periods)

        index = work / (output + ".json")
        original = index.read_bytes()
        changed = json.loads(original)
        changed["signals"][0]["path"] = "Capture.wrong"
        index.write_text(json.dumps(changed))
        stale = run(work, *cli, *full, "--check", code=1)
        require("E_STALE" in stale.stderr, stale)
        index.write_bytes(original)
        require(json.loads(run(work, *cli, *full, "--check").stdout)["verified"], "index recovery")
        if faulty:
            write_rows(work, rows)
            failure = json.loads(run(work, *cli, *on_failure, code=1).stdout)
            diff = failure["diagnostic"]["event"]
            short = "mark_a" if periods[0] == 3 else "mark_b"
            require(failure["status"] == "failed" and diff["index"] == 8 and diff["phase"] == "after"
                    and diff["signal"] == short and diff["expected"] == 0 and diff["actual"] == 1, failure)
            window = indexed(work / "fault.vcd", names, 6, 8)
            require(window == samples[10:16], "failure history does not match the original time base")
            check = json.loads(run(work, *cli, *on_failure, "--check", code=1).stdout)
            require(check["verified"] and check["diagnostic"]["event"] == diff, check)
        else:
            run(work, *cli, *on_failure[:-1], "unexpected.vcd")
            require(not list(work.glob("unexpected.vcd*")), "failure-only mode published on success")
    return dict(periods=periods, signals=len(names), observations=len(rows) - 1,
                designs=["fault", "repair"], external=formats, first=diff, failure_window=[6, 8],
                locations=locations)


def ram(work, cli):
    for name in ["lanes.xum", "lanes.jsonl", "writes.json"]:
        fixture(work, f"stage161/{name}")
    source = ["lanes.xum", "--events", "lanes.jsonl"]
    names = ["lanes.q", "lanes.q[7:4]", "lanes.q[3:0]", "lanes.r", "lanes.w"]
    args = ["wave", *source, *probes(names), "--out", "ram.vcd"]
    record = json.loads(run(work, *cli, *args).stdout)
    require(record["status"] == "passed", record)
    frames = indexed(work / "ram.vcd", names, 1, 10)
    after = ["xxxxxxxx"] + ["00000000"] * 3 + ["1010xxxx"] * 3 + ["10100101"] * 3
    inputs = (work / "lanes.jsonl").read_text().splitlines()
    before = "xxxxxxxx"
    for i, expected in enumerate(after):
        pins = json.loads(inputs[i])["inputs"]
        for phase, q in enumerate((before, expected)):
            want = [q, q[:4], q[4:], str(pins["r"]), str(pins["w"])]
            require(frames[2*i + phase] == dict(zip(names, want, strict=True)),
                    ("RAM", i+1, phase, frames[2*i + phase], want))
        before = expected
    trace = json.loads(run(work, *cli, "trace", *source, "--sample", "10", "--path", "q",
                           "--history", "9", "--reference", "writes.json", "--json").stdout)
    read = next(row for row in trace["rows"] if row["path"] == "lanes.sampled")
    origins = [(r["sample"], r["bits"], r["owner"]["actual"]) for r in read["writes"]]
    require(trace["query"]["observed"] == 165 and read["read"]["sample"] == 8
            and read["read"]["edge"] == "falling" and read["read"]["address"] == 1
            and origins == [(6, "0xf", 2), (4, "0xf0", 1)]
            and [r["status"] for r in trace["reference"]] == ["matched"] * 4, trace)
    return dict(after=after, read_at=8, writes=origins)


def main():
    args = arguments(__doc__)
    reports = []
    for periods in ((3, 5), (5, 3)):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            reports.append(capture(work, [*isolate(args.compiler, work), "/xumi"], periods))
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        memory = ram(work, [*isolate(args.compiler, work), "/xumi"])
        tools = {}
        for name, option in (("iverilog", "-V"), ("vvp", "-V"), ("yosys", "-V")):
            info = run(work, name, option)
            tools[name] = (info.stdout + info.stderr).strip().splitlines()[0]
    publish(args, dict(capture=reports, ram=memory, tools=tools))
    print("Two frame lengths, injected fault and recovery: 14 signals × 321 points per view; RAM writes at 4/6")


if __name__ == "__main__":
    main()
