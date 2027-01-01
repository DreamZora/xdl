"""Independent inputs and phase checks for the two public multi-clock benches."""
import argparse
import json
from pathlib import Path
from shutil import copyfile
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from experiments.stage8c import Design
from experiments.stage8c.oracle import Crossing
from experiments.stage78lang.replay import call, require, word
from experiments.stage132.score.hardware import FORMATS, hardware
from experiments.stage141events.__main__ import sandbox
from experiments.stage167 import check as fabric
from experiments.stage167.oracle import INPUTS, OUTPUTS, Model


def acquisition():
    """An unbounded ordinal queue, not a second copy of the Gray-pointer FIFO."""
    fifo = Crossing(Design("AsyncFifo", depth=4))
    rows, accepted, delivered = [], [], []
    for t in range(150):
        # The reader stays low during [30, 60); its phase resumes at local t=30.
        reader = 29 if 30 <= t < 60 else t
        sample = (11, 22, 33, 44)[(t - 30) // 2] if 30 <= t < 38 else 0
        if 38 <= t < 80:
            sample = 55
        if 100 <= t < 102:
            sample = 66
        if 130 <= t < 132:
            sample = 77
        before = fifo.outputs()
        observe = 60 <= t < 100 or 108 <= t < 130 or t >= 132
        pins, after = fifo.step(
            clk_src=t % 2, clk_dst=int(reader % 5 in (1, 2)),
            rst_n=int(6 <= t < 102 or t >= 108),
            valid_in=int(sample != 0), data_in=sample,
            ready_out=before["valid_out"] if observe else 0,
        )
        if t % 2 and sample and before["ready_in"]:
            accepted.append((t, sample))
        if reader % 5 == 3 and pins["ready_out"] and before["valid_out"]:
            delivered.append((t, before["data_out"]))
        rows.append((pins, before if t else None, after))
    require(accepted == [(31, 11), (33, 22), (35, 33), (37, 44), (79, 55),
                         (101, 66), (131, 77)], accepted)
    require(delivered == [(73, 11), (78, 22), (83, 33), (88, 44), (93, 55), (143, 77)], delivered)
    require(fifo.totals["cancelled"] == 1 and not fifo.queued, fifo.totals)
    return rows


def access(host, device):
    """Count receiving edges strictly after the sender, including around reset."""
    bank = Model()
    rows, executed, delivered = [], [], []
    for t in range(176):
        clock = int(t % host == 1)
        remote = int(t % device == 1 and not (11 <= t <= 30 or 81 <= t <= 100))
        reset = int(t < 2 or 101 <= t <= 110)
        version = 51 if t < 111 else 83
        bus = dict.fromkeys(INPUTS, 0)
        bus.update(clk=clock, s2_clk=remote, rst=reset, s2_rst=reset,
                   m1_arvalid=int(t in (11, 81, 121)), m1_araddr=0x8004,
                   s2_version=version, m1_wdata=version)
        if not reset:
            bus.update(m1_rready=rows[-1][2]["m1_rvalid"], s2_ready=rows[-1][2]["s2_req"])
        before = bank.sample(bus)
        if not reset and remote and before["s2_ack"]:
            executed.append((t, before["s2_rdata"]))
        if not reset and clock and before["m1_rvalid"] and bus["m1_rready"]:
            delivered.append((t, before["m1_rdata"]))
        bank.advance(bus, before)
        rows.append((bus, before if t > 1 else None, bank.sample(bus) if t else None))
    require(executed == ([(46, 51), (141, 83)] if host == 2 else [(37, 51), (139, 83)]), executed)
    require(delivered == ([(55, 51), (151, 83)] if host == 2 else [(61, 51), (161, 83)]), delivered)
    return rows


def fabric_plan(host, device):
    # Supply the expected version on the unused write-data pin (WVALID is
    # always zero). This makes a 32-bit reference independent of RDATA.
    clock = f"""
version=2
seed=178
trace=true
[clock.clk]
first=1
period={host}
high=1
[clock.s2_clk]
first=1
period={device}
high=1
"""
    blocks = [clock]
    for start, ticks in [(0, 2), (2, 9), (11, 1), (12, 19), (31, 50), (81, 1),
                         (82, 19), (101, 10), (111, 10), (121, 1), (122, 54)]:
        reset = int(start in (0, 101))
        drives = {k: 0 for k in INPUTS if k not in ("clk", "s2_clk")}
        version = 83 if start >= 111 else 51
        drives.update(rst=reset, s2_rst=reset, m1_araddr=32772,
                      m1_arvalid=int(start in (11, 81, 121)), m1_wdata=version, s2_version=version)
        if not reset:
            drives.update(s2_ready="prev.s2_req", m1_rready="prev.m1_rvalid")
        blocks.extend(("[[phase]]", f"ticks={ticks}"))
        if start in (11, 12, 81, 82):
            blocks.append('stop=["s2_clk"]')
        blocks.append("drive={" + ",".join(f"{k}={json.dumps(v)}" for k, v in drives.items()) + "}")
    blocks.append("""
[[score]]
name="read"
accept_on="rising(clk)"
accept={"in.m1_arvalid"=1,"before.m1_arready"=1}
expected=["in.m1_wdata"]
deliver_on="rising(clk)"
deliver={"before.m1_rvalid"=1,"in.m1_rready"=1}
actual=["before.m1_rdata"]
cancel={"in.rst"=1}
timeout=50

[[score]]
name="command"
accept_on="rising(clk)"
accept={"in.m1_arvalid"=1,"before.m1_arready"=1}
expected=["in.m1_araddr"]
deliver_on="rising(s2_clk)"
deliver={"before.s2_ack"=1}
actual=["before.s2_addr"]
cancel={"in.rst"=1}
timeout=35
""")
    return "\n".join(blocks)


def bench(work, box, args, engine, plan, status="sampled", *extra, script=False):
    option = "--test" if script else "--plan"
    path = "case.xumb" if script else "case.toml"
    (work / path).write_text(plan)
    command = [*box, "bench", *args, "--engine", engine, option, path, *extra]
    proc = subprocess.run(command, capture_output=True, text=True, timeout=75)
    verdicts = dict(sampled=0, failed=1, incomplete=3, uncovered=3, unknown=5)
    code = 0 if "--replay" in extra else verdicts[status]
    require(proc.returncode == code and not proc.stderr,
            (option, args[0], status, proc.returncode, proc.stdout[-900:], proc.stderr[:500]))
    report = json.loads(proc.stdout)
    require((report["status"], report["engine"], report["format"])
            == (status, engine, "xumi-bench-v2"), report.get("first"))
    return report


def compare(work, cmd, engine, report, expected, names, accepted):
    require(report["steps"] == len(expected) and report["first"] is None, report["first"])
    for i, (trace, (inputs, before, after)) in enumerate(zip(report["trace"], expected, strict=True), 1):
        require((trace["step"], trace["source_step"], trace["tick"]) == (i, i, i-1), trace)
        require(trace["inputs"] == inputs, (i, trace["inputs"], inputs))
        if before is not None:
            require(trace["before"] == before, ("before", i, trace["before"], before))
        if after is not None:
            require(trace["after"] == after, ("after", i, trace["after"], after))
    for name in names:
        score = report["scores"][name]
        require((score["accepted"], score["delivered"], score["cancelled"], score["pending"])
                == (accepted, accepted-1, 1, 0), score)

    vectors = [dict(inputs=p, expect=a) if a is not None else dict(inputs=p) for p, _, a in expected]
    (work / "events.jsonl").write_text("".join(json.dumps(row) + "\n" for row in vectors))
    lines = list(map(json.loads, call(work, *cmd, "--events", "events.jsonl",
                                      "--engine", engine).splitlines()))
    require(lines.pop() == dict(status="ok", events=len(expected), engine=engine,
                                checked=sum("expect" in v for v in vectors)), "incomplete event checks")
    for event, row in zip(lines, report["trace"], strict=True):
        require(event["after"] == row["after"], ("explicit vs feedback", row["step"], event))


def external(work, cmd, top, inputs, outputs, clocks, groups):
    # Present non-clock pins before changing both clocks together. Observe
    # both phases except for startup and asynchronous assertion itself.
    rows = []
    for group in groups:
        last = None
        for pins, before, after in group:
            if last is not None and pins.get("rst_n", 1) and any(pins[k] != last[k] for k in clocks):
                old = pins | {k: last[k] for k in clocks}
                rows.append((old, before))
            rows.append((pins, after))
            last = pins
    packed = [(p, {} if v is None else {k: word(v[k], w) for k, w in outputs.items()})
              for p, v in rows]
    case = SimpleNamespace(name=top, top=top, inputs=inputs, outputs=outputs, rows=packed)
    return hardware(work, cmd, case, None, {})


def artifacts(work, cmd):
    return {fmt: call(work, *cmd, "--emit", fmt) for fmt in FORMATS}


def edit(text, old, new):
    require(text.count(old) == 1, old)
    return text.replace(old, new)


def bus(work, compiler, engine):
    box, args = fabric.prepare(work, compiler)
    cmd = [*box, *args]
    old = artifacts(work, cmd)
    source = work / args[0]
    good = source.read_text()
    groups, results = [], []
    for host, device in [(2, 5), (5, 2)]:
        plan = fabric_plan(host, device)
        expected = access(host, device)
        groups.append(expected)

        def run(text, status="sampled"):
            return bench(work, box, args, engine, text, status)

        baseline = run(plan)
        compare(work, cmd, engine, baseline, expected, ["command", "read"], 3)
        timeout = run(plan.replace("timeout=50", "timeout=34"), "failed")["first"]
        require((timeout["kind"], timeout["tick"]) == ("timeout", 45), timeout)
        unknown = plan.replace("[[phase]]", '[[phase]]\nexpect={"before.m1_arready"=0}', 1)
        startup = run(unknown, "unknown")["first"]
        require(startup["tick"] == 0, startup)
        # Hold the offer after an accepted reply. Both readiness and
        # response are high again on the following host edge.
        source.write_text(edit(good, "offer1 & !ready1", "offer1"))
        late = run(plan, "failed")["first"]
        require((late["kind"], late["tick"]) == ("unexpected", 57 if host == 2 else 66), late)
        source.write_text(good)
        require(run(plan) == baseline, "unstable bus recovery")
        results.append(dict(periods=[host, device], ticks=baseline["steps"], scores=baseline["scores"],
                            unknown=startup["tick"], timeout=timeout["tick"], duplicate=late["tick"]))
    require(artifacts(work, cmd) == old, "test execution changed interconnect hardware")
    output = dict(runs=results)
    if engine == "interpreter":
        output["hardware"] = external(work, cmd, "fabric", INPUTS, OUTPUTS, ("clk", "s2_clk"), groups)
    return output


def stream(work, compiler, engine):
    design = Design("AsyncFifo", depth=4)
    source = work / "async_fifo.xum"
    copyfile(design.sources[0], source)
    box = sandbox(compiler, work)
    args = [source.name]
    cmd = [*box, *args]
    old = artifacts(work, cmd)
    good = source.read_text()
    plan = (HERE / "acquire.toml").read_text()

    def run(text, status="sampled", *extra, script=False):
        return bench(work, box, args, engine, text, status, *extra, script=script)

    expected = acquisition()
    baseline = run(plan)
    compare(work, cmd, engine, baseline, expected, ["samples", "tickets"], 7)
    require(baseline == run((HERE / "acquire.xumb").read_text(), script=True), "test vs plan")
    require([b["hits"] for b in baseline["crosses"]["pressure"]] == [20, 7], "pressure bins")
    # Sampling ACK on the source clock consumes 11 at t=69, then
    # repeats 11 at t=71, before the true destination handshake at t=73.
    wrong = plan.replace('deliver_on = "falling(clk_dst)"', 'deliver_on = "rising(clk_src)"', 1)
    phase = run(wrong, "failed")["first"]
    require((phase["tick"], phase["expected"], phase["actual"]) == (71, [22], [11]), phase)
    truncated = plan.split("[[phase]]\nticks = 20", 1)[0] + plan[plan.index("[[score]]"):]
    # Do not leave the consumer driver declared with no remaining users.
    run(truncated[:truncated.index("[driver.drain]")] + truncated[truncated.index("[[phase]]"):],
        "incomplete")
    run(edit(plan, "bins = [[1,0],[1,1]]", "bins = [[1,0],[1,1],[0,0]]")
        .replace('when = {"in.rst_n"=1}', 'when = {"in.valid_in"=1}'), "uncovered")

    # Inject an actual late delivery of the cancelled 66 on the output
    # side, not a change in the independent acceptance conditions.
    late = edit(good, "in ready_out: bit @dst", "in stale: bit @dst, in ready_out: bit @dst")
    late = edit(late, "drive valid_out = link.valid", "drive valid_out = stale | link.valid")
    late = edit(late, "drive data_out = link.data", "drive data_out = stale ? 66 : link.data")
    source.write_text(late)
    inject = plan.replace("drive = {", "drive = {stale=0,")
    inject = edit(inject, 'ticks = 22\ndrive = {stale=0,', 'ticks = 22\ndrive = {stale=1,')
    fault = run(inject, "failed")["first"]
    require((fault["tick"], fault["kind"], fault["actual"]) == (113, "unexpected", [66]), fault)
    source.write_text(edit(good, "valid_in, data_in)", "valid_in, data_in ^ 1)"))
    broken = run(plan, "failed", "--shrink")
    first = broken["first"]
    require((first["kind"], first["tick"], first["accepted_at"], first["expected"], first["actual"])
            == ("mismatch", 73, 32, [11], [10]), first)
    reduced = broken["reduced"]
    require(reduced["steps"] < broken["steps"], "no useful shrink")
    for field in ("score", "source_step", "accepted_at", "expected", "actual"):
        require(first[field] == reduced["first"][field], ("bad witness", field))
    (work / "bad.json").write_text(json.dumps(broken))
    require(run(plan, "failed", "--replay", "bad.json")["reproduced"], "lost counterexample")
    source.write_text(good)
    require(run(plan) == baseline, "unstable queue recovery")
    require(artifacts(work, cmd) == old, "test execution changed FIFO hardware")
    output = dict(ticks=baseline["steps"], scores=baseline["scores"], crosses=baseline["crosses"],
                  wrong_phase=phase["tick"], late=fault["tick"], flipped=first,
                  reduced_steps=reduced["steps"])
    if engine == "interpreter":
        output["hardware"] = external(work, cmd, design.top, design.inputs, design.outputs,
                                      ("clk_src", "clk_dst"), [expected])
    return output


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("compiler", type=Path)
    parser.add_argument("engine", choices=("interpreter", "orc"))
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    for test in (bus, stream):
        with TemporaryDirectory() as tmp:
            result = test(Path(tmp), compiler, args.engine)
            print(json.dumps(dict(stage=178, case=test.__name__, engine=args.engine,
                                  status="passed", **result)))


if __name__ == "__main__":
    main()
