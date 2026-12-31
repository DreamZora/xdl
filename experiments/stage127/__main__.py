"""Drive the isolated verifier; compare exported hardware with independent pin models."""
import argparse
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.iteration.standalone import isolated_run
from experiments.stage13.hardware import logic
from experiments.stage7a.runner import check_ports
from experiments.stage7d.engine_errors import complete, lines, observations
from experiments.stage78lang.replay import call, require
from experiments.stage92.mask.clients import pack, testbench
from experiments.stage92.mask.replay import FORMATS, simulate

HERE = Path(__file__).resolve().parent
PINS = {
    "line_scan": (dict(clk=1, rst=1, run=1, flush=1, good=1, code=5), dict(valid=1, pixel=5)),
    "blower": (dict(clk=1, rst=1, tick=1, stop=1, power=1, hot=1), dict(precharge=1, fan=1)),
}


def optical(short):
    # Every pair of connected codes, with a disabled edge between the samples.
    yield from short
    for a, b in product(range(31), repeat=2):
        yield short[0]
        yield dict(short[1], code=a)
        yield short[2]
        yield dict(short[1], code=b)
        yield short[-1]
        yield short[-1]


def thermal(short):
    # Four consecutive control slots, then enough enabled time to start the fan.
    yield from short
    for word in product(range(4), repeat=4):
        yield short[0]
        for pair in word:
            yield dict(short[1], tick=pair >> 1, hot=pair & 1)
        yield short[-1]
        yield short[-1]


def line_scan(inputs):
    # Index the accepted scan line, including gaps, by enabled sensor time.
    history = []

    def read():
        code = history[-2] if len(history) >= 2 else None
        return dict(valid=int(code is not None), pixel=code or 0)

    for x in inputs:
        before = read()
        if x["rst"] or x["flush"]:
            history.clear()
        elif x["run"]:
            history.append(x["code"] if x["good"] else None)
        yield before, read()


def blower(inputs):
    # Count enabled periods since the first demand, not since the latest one.
    age = 0

    def read():
        return dict(precharge=int(age == 1), fan=int(age >= 2))

    for x in inputs:
        inhibit = x["stop"] or not x["power"]
        if inhibit:
            age = 0
        before = read()
        if x["rst"]:
            age = 0
        elif not inhibit and x["tick"] and (x["hot"] or age):
            age += 1
        yield before, read()


def hardware(work, top, rows, artifacts):
    inputs, outputs = PINS[top]
    (work / "bench.v").write_text(testbench(inputs, outputs, top, rows))
    (work / "rows.txt").write_text("".join("".join(pack(r["inputs"], inputs))+"\n" for r in rows))
    samples = [(i, phase, pack(row[phase], outputs)) for i, row in enumerate(rows, 1)
               for phase in ("before", "expect") if phase in row]
    costs = {}
    for fmt, read in FORMATS.items():
        src = "dut." + fmt
        (work / src).write_bytes(artifacts[fmt])
        call(work, "yosys", "-qp", f"{read} {src}; hierarchy -check -top {top}; proc; "
             "check -assert; write_verilog -noattr raw.v; synth -flatten -noabc; "
             "scc -expect 0; check -assert; write_json net.json; write_verilog -noattr net.v")
        module = json.loads((work / "net.json").read_text())["modules"][top]
        check_ports(module, inputs, outputs)
        costs[fmt] = logic(module)
        for dut in (src if fmt in ("v", "sv") else "raw.v", "net.v"):
            for got, (i, phase, want) in zip(simulate(work, dut, top), samples, strict=True):
                require(got.split() == want, (top, fmt, dut, i, phase, want, got))
    return costs


def verify(run, top, inputs, status, mode="--sim"):
    code = {"failed": 1, "assumption_failed": 1, "unknown": 2, "truncated": 2}.get(status, 0)
    rows = [dict(inputs=x) for x in inputs]
    cmd = top+".xum", "--verify", mode, "-"
    report = json.loads(run(*cmd, status=code, data=lines(rows)))
    require(report["format"] == "xumi-verification-result-v1" and report["top"] == top
            and report["rows"] == len(rows) and report["status"] == status
            and report["engine"] == "interpreter" and report["mode"] == mode[2:],
            (top, status, report["status"], report["first"]))
    if status in ("failed", "assumption_failed", "unknown", "truncated"):
        first = report["first"]
        require(report["replay"] == rows[:first["row"]], first)
        again = json.loads(run(*cmd, status=code, data=lines(report["replay"])))
        require(again["first"] == first, (first, again["first"]))
    return {rule["name"]: rule for rule in report["rules"]}, report["first"]


def fault(run, source, short, old, new, name, row, values):
    text = source.read_text()
    require(text.count(old) == 1, old)
    source.write_text(text.replace(old, new))
    rules, first = verify(run, source.stem, short, "failed")
    require(first == rules[name]["first"] and first["instance"] == source.stem
            and first["row"] == row and first["phase"] == "before"
            and first["source"] == source.name and values.items() <= first["values"].items(), first)
    require("assert " + name + ":" in text.splitlines()[first["at"]["line"]-1], first)
    source.write_text(text)
    verify(run, source.stem, short, "bounded_pass")
    return first


def scan_checks(run, source, short):
    skip = fault(run, source, short, "run ? captured", "run ? code", "alignment", 5, dict(pixel=12))
    hold = fault(run, source, short, "run ? captured : aligned", "captured", "held", 7,
                 dict(pixel=7))
    require(skip["history"]["past(code, 2)"] == 5 and hold["history"]["past(pixel, 1)"] == 12,
            (skip, hold))
    disconnected = [short[0], dict(short[1], code=31)]
    _, first = verify(run, source.stem, disconnected, "assumption_failed")
    require(first["name"] == "connected" and first["row"] == 2, first)
    # An invalid input does not hide a simultaneous hardware violation.
    text = source.read_text()
    source.write_text(text.replace("good ? code", "good ? 0"))
    rules, first = verify(run, source.stem, disconnected, "failed")
    require(first["row"] == 2 and first["phase"] == "after" and first["name"] == "capture"
            and first["values"]["captured"] == 0 and first["values"]["code"] == 31
            and rules["connected"]["status"] == "assumption_failed", first)
    # Renaming the internal register must not leave an unbound checker.
    hardware_text, prop = text.split("    verify", 1)
    source.write_text(hardware_text.replace("captured", "stored") + "    verify" + prop)
    run(source.name, "--emit", "verification", error="E_VERIFY: unknown observed signal captured")
    source.write_text(text.replace("captured", "stored"))
    verify(run, source.stem, short, "bounded_pass")
    source.write_text(text)
    events = [dict(x, clk=level) for x in short for level in (0, 1)]
    _, cold = verify(run, source.stem, events[2:4], "unknown", "--events")
    require(cold["row"] == 2 and cold["name"] == "blank"
            and cold["values"]["pixel"] is None and cold["values"]["valid"] is None, cold)
    verify(run, source.stem, events, "bounded_pass", "--events")
    return dict(skip=skip, hold=hold, simultaneous=first, cold=cold)


def blower_checks(run, source, short):
    lost = fault(run, source, short, "spinning | pending", "spinning & pending", "spinup", 5,
                 dict(fan=0))
    require(lost["trigger"] == 2, lost)
    # Tightening the contract changes the first failing tick, not the circuit.
    early = fault(run, source, short, "within 2", "within 1", "spinup", 4, dict(fan=0))
    require(early["trigger"] == 2, early)
    counts = {}
    for key, inputs, status, deadline in (
        ("idle", [short[0], short[-1]], "untriggered", "untriggered"),
        ("prefix", short[:4], "truncated", "truncated"),
        ("stop", short[:2] + [short[7]], "uncovered", "cancelled"),
        ("reset", short[:2] + [short[0]], "untriggered", "cancelled"),
        ("power", short[:3] + [dict(short[2], power=0)], "assumption_failed", "assumption_failed"),
    ):
        rules, first = verify(run, source.stem, inputs, status)
        rule = rules["spinup"]
        require(rule["status"] == deadline, rule)
        if key == "power":
            require(first["reason"] == "require" and first["row"] == 4
                    and rule["interrupted"] == 1 and rule["cancelled"] == 0, rule)
        if key == "prefix":
            require(rule["pending"] == 2 and rule["paused"] == 1, rule)
        if key in ("stop", "reset"):
            require(rule["cancelled"] == 1 and rule["pending"] == 0
                    and rule["reset_cancelled"] == int(key == "reset"), rule)
        counts[key] = rule["status"]
    return dict(lost=lost, too_early=early, deadlines=counts)


def project(compiler, model, generate, check):
    top = model.__name__
    short = [json.loads(line)["inputs"] for line in (HERE / (top+".jsonl")).read_text().splitlines()]
    stimulus = list(generate(short))
    rows = [dict(inputs=x, before=before, expect=after)
            for x, (before, after) in zip(stimulus, model(stimulus), strict=True)]
    del rows[0]["before"]
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        root = work / "project"
        root.mkdir()
        run = isolated_run(root, compiler)
        source = root / (top+".xum")
        text = (HERE / source.name).read_text()
        source.write_text(text[:text.index("    verify")] + "}\n")
        outputs = {fmt: run(source.name, "--emit", fmt) for fmt in (*FORMATS, "ir")}
        source.write_text(text)
        ir = json.loads(run(source.name, "--emit", "verification"))
        require(ir["format"] == "xumi-verification-v1" and ir["top"] == top, ir)
        blocks = ir["definitions"][top]["blocks"]
        for block in blocks:
            require(block["clock"] == "clk" and block["edge"] == "rising"
                    and block["reset"] == dict(signal="rst", active_high=True), block)
        declared = {rule["name"]: (rule["kind"], block["phase"])
                    for block in blocks for rule in block["rules"]}
        rules, first = verify(run, top, stimulus, "bounded_pass")
        require(first is None and {k: r["kind"] for k, r in rules.items()}
                == {k: kind for k, (kind, _) in declared.items()}, rules)
        if top == "blower":
            require(blocks[0]["rules"][0]["within"] == 2 and blocks[0]["require"] is not None, blocks)
            requests = [r for r in rows if not r["inputs"]["rst"] and not r["inputs"]["stop"]
                        and r["inputs"]["tick"] and r["inputs"]["hot"]]
            hits = sum(r["before"]["fan"] for r in requests)
            require(rules["already_running"]["hits"] == hits
                    and rules["spinup"]["triggered"] == len(requests)
                    and rules["spinup"]["hits"] == len(requests)-2
                    and rules["spinup"]["cancelled"] == 2
                    and rules["spinup"]["reset_cancelled"] == 1, rules)
        else:
            taps = {s["name"]: s for s in blocks[1]["signals"]}
            require(taps["code"]["history"] == 2 and taps["code"]["width"] == 5
                    and declared["capture"] == ("assert", "after"), taps)
            requests = [r for r in rows if not r["inputs"]["rst"] and not r["inputs"]["flush"]
                        and r["inputs"]["run"] and r["inputs"]["good"]]
            hits = sum(r["before"]["valid"] for r in requests)
            require(rules["burst"]["hits"] == hits
                    and rules["capture"]["triggered"] == len(requests)
                    and rules["alignment"]["paused"] == 963
                    and rules["alignment"]["warmup"] == 1926
                    and rules["alignment"]["checked"] == 1925, rules)
        faults = check(run, source, short)
        require(run(source.name, "--sim", "-", data=lines(rows))
                == complete(observations(rows), "interpreter", "sim"), top)
        for fmt, plain in outputs.items():
            require(run(source.name, "--emit", fmt) == plain, (top, fmt, "hardware changed"))
        return dict(samples=len(rows), requests=len(requests), hits=hits, checks=faults,
                    costs=hardware(work, top, rows, outputs))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    exe = parser.parse_args().compiler.resolve()
    print(json.dumps(dict(line_scan=project(exe, line_scan, optical, scan_checks),
                          blower=project(exe, blower, thermal, blower_checks)), indent=2))
