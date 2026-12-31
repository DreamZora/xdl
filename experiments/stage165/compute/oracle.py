"""Score the submitted beamformer on full traces, internal activity and generic circuits."""
import argparse
import json
from pathlib import Path
from shutil import copyfile
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage78lang import word
from experiments.stage92.delay import Case
from experiments.stage143memory.hardware import hardware as replay_hardware

from .vectors import SHAPES, frames

HERE = Path(__file__).resolve().parent
LIBS = ("capture", "combine", "mixer", "receiver", "steering")


def run(work, args, text=None):
    proc = subprocess.run(args, cwd=work, input=text, capture_output=True, text=True, timeout=90)
    if proc.returncode:
        raise AssertionError(proc.stderr[:400] or proc.stdout[:400])
    return proc.stdout


def command(exe, n, d):
    libs = [arg for name in LIBS for arg in ("--lib", name + ".xum")]
    return [exe, "beam.xum", *libs, "-P", f"N={n}", "-P", f"D={d}"]


def inputs(n, d):
    return dict(clk=1, rst=1, issue=1, row=(d-1).bit_length(), adc=5*n, rotate=n,
                load=1, antenna=(n-1).bit_length(), slot=(d-1).bit_length(), pair=10, mask=10)


def hardware_case(work, n, d, rows):
    width = 10 + (n-1).bit_length()
    outputs = dict(valid=1, i_sum=width, q_sum=width)
    levels = []
    for frame in rows:
        for clk, phase in enumerate(("before", "expect")):
            values = {pin: word(frame[phase][pin], size) if phase in frame else "x" * size
                      for pin, size in outputs.items()}
            levels.append((dict(clk=clk, **frame["inputs"]), values))
    return Case(f"beam-{n}-{d}", "beam", (work/"beam.xum").read_text(),
                inputs(n, d), outputs, dict(N=n, D=d), levels, {})


def inventory(work, cmd, n, d, task):
    def read(path):
        return json.loads(run(path, [*cmd, "--emit", "ir"]))["definitions"]

    def children(m):
        return {k: (v["controls"], v["definition"]) for k, v in m.get("instances", {}).items()}

    def ports(m, kind):
        return {p: t["type"] for p, t in m["signature"][kind].items()}

    def registers(m):
        return {k: s["type"] for k, s in m["signals"].items() if s["role"] == "register"}

    extra_pin = None
    old = read(HERE / "project")
    new = read(work)
    assert old.keys() == new.keys(), ("definitions", list(new))
    for key, definition in old.items():
        module = definition["module"]
        current = new[key]
        assert children(definition) == children(current), (module, "instances or control wiring")
        for kind in ("inputs", "outputs"):
            expected = ports(definition, kind)
            if module == "receiver" and kind == "inputs" and task == "feature":
                expected["turn"] = "bit"
            assert ports(current, kind) == expected, (module, kind, ports(current, kind))
        for domain in definition["domains"].values():
            for field in ("clock", "edge", "reset"):
                assert current["domains"]["default"][field] == domain[field], (module, field)
        assert current.get("memories", {}).keys() == definition.get("memories", {}).keys(), module
        expected = registers(definition)
        actual = registers(current)
        if task == "refactor":
            if module == "beam":
                expected["frame"] = f"uint[{5*n}]"
            if module == "receiver":
                expected.pop("sample")
        if task == "feature" and module == "receiver":
            extra = list(actual.keys() - expected.keys())
            assert len(extra) == 1 and actual[extra[0]] in ("bit", "uint[1]"), actual
            extra_pin = extra[0]
            actual.pop(extra[0])
        assert actual == expected, (module, "registers", actual, expected)

    bank = next(m for m in new.values() if m["module"] == "steering")
    ram = bank["memories"]["table"]
    mode = "read_new" if task == "broken" else "read_old"
    assert (ram["kind"], ram["depth"], ram["width"], ram["read"]["mode"]) == ("ram", d, 10, mode)
    for field, pin in (("address", "waddr"), ("data", "wdata"), ("enable", "we"), ("mask", "bits")):
        assert bank["nodes"][ram["write"][field]].get("signal") == pin, ("write port", field)
    return dict(children=n*3+3, register_bits=n*(6 if task == "feature" else 5) + 2*(10+(n-1).bit_length()) + 2,
                read_register_bits=10*n, ram_bits=10*n*d), extra_pin


def observe(work, cmd, rows, writes, n, d, task, extra_pin):
    """Record enabled RAM writes independently of the incoming masked requests."""
    banks = [f"beam.rx$gen${j}.bank." for j in range(n)]
    probes = [path + pin for path in banks for pin in ("we", "waddr", "wdata", "bits")]
    if task == "refactor":
        probes.append("beam.frame")
    if task == "feature":
        probes.extend(f"beam.rx$gen${j}.turn" for j in range(n))
        probes.extend(f"beam.rx$gen${j}.{extra_pin}" for j in range(n))
    chunks = "".join(json.dumps({"inputs": row["inputs"]}) + "\n" for row in rows)
    args = [*cmd, "--sim", "-", *[arg for path in probes for arg in ("--probe", path)]]
    result = [json.loads(line) for line in run(work, args, chunks).splitlines()]
    assert result.pop()["samples"] == len(rows)
    observed = [[] for _ in banks]
    frame = 0
    for i, (sample, expect) in enumerate(zip(result, rows, strict=True), 1):
        pins = expect["inputs"]
        if task == "refactor":
            if pins["rst"] or pins["issue"]:
                frame = 0 if pins["rst"] else pins["adc"]
            assert sample["after"]["beam.frame"] == frame, (i, "frame")
        if pins["rst"]:
            if task == "feature":
                for j in range(n):
                    assert sample["after"][f"beam.rx$gen${j}.{extra_pin}"] == 0, (i, j, extra_pin)
            continue
        pre = sample["before"]
        for j, path in enumerate(banks):
            if task == "feature":
                assert pre[f"beam.rx$gen${j}.turn"] == (pins["rotate"] >> j) & 1, (i, j, "turn")
            addr, bits = pre[path+"waddr"], pre[path+"bits"]
            if pre[path+"we"] and addr < d and bits:
                observed[j].append([i, addr, pre[path+"wdata"], bits])

    edges = list(range(1, len(rows)+1))
    counts = dict(requests=0, writes=0, enabled_bits=0)
    with TemporaryDirectory() as temp:
        path = Path(temp) / "edges.json"
        for accepted, actual in zip(writes, observed, strict=True):
            path.write_text(json.dumps(dict(edges=edges, sampled_edges=edges, width=10, depth=d,
                                            latency=0, accepted=accepted, observed=actual)))
            matched = json.loads(run(work, [cmd[0], "replay", "writes", path]))
            assert matched["status"] == "matched", matched
            counts["requests"] += matched["accepted"]
            counts["writes"] += matched["observed"]
            counts["enabled_bits"] += matched["enabled_bits"]
    return counts


def check(exe, task, work, *, orc, hardware):
    results = {}
    for n, d in SHAPES:
        rows, writes, report = frames(n, d, task == "feature", faulty_forward=task == "broken")
        cmd = command(exe, n, d)
        vectors = "".join(json.dumps(row) + "\n" for row in rows)
        for engine in (("interpreter", "orc") if orc else ("interpreter",)):
            out = run(work, [*cmd, "--engine", engine, "--sim", "-"], vectors)
            trace = [json.loads(line) for line in out.splitlines()]
            assert trace.pop() == dict(samples=len(rows), status="ok", checked=len(rows), engine=engine)
            for i, (got, want) in enumerate(zip(trace, rows, strict=True), 1):
                assert got == dict(sample=i, before=want.get("before"), after=want["expect"]), (i, got, want)
            report[engine] = len(rows)
        structure, extra_pin = inventory(work, cmd, n, d, task)
        report.update(structure)
        report.update(observe(work, cmd, rows, writes, n, d, task, extra_pin))
        if hardware:
            report["generic"] = replay_hardware(work, cmd, hardware_case(work, n, d, rows))
        results[f"{n}x{d}"] = report
    return results


def score(exe, task, work, *, orc=False, hardware=False):
    assert task in ("feature", "fix", "refactor"), task
    return check(exe, task, work, orc=orc, hardware=hardware)


def verify(exe, *, orc, hardware):
    result = {}
    # 'fix' solution and the starting point of the other tasks share one circuit.
    for task in ("fix", "feature", "refactor", "broken"):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            change = HERE / ("fix/start" if task == "broken" else f"{task}/solution")
            for folder in (HERE/"project", change):
                for path in folder.glob("*.xum"):
                    copyfile(path, work/path.name)
            if task != "broken":
                public, _, _ = frames(*SHAPES[0], task == "feature", public=True)
                assert [json.loads(row) for row in (HERE/task/"public.jsonl").read_text().splitlines()] == public
            result[task] = check(exe, task, work, hardware=hardware, orc=orc)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--orc", action="store_true")
    parser.add_argument("--hardware", action="store_true")
    args = parser.parse_args()
    print(json.dumps(verify(args.compiler.resolve(strict=True), orc=args.orc, hardware=args.hardware),
                     indent=2, sort_keys=True))
