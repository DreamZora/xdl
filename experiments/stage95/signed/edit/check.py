"""Score both edit arms against one integer oracle; never rewrite a submission."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage91.types.check import FORMATS, bits, equal, run
from .oracle import WIDTHS, ports, vectors

HERE = Path(__file__).resolve().parent
ARMS = ("sint", "uint")
SOURCE = "limit_drive.xdl"


def bench(work, a, b, rows):
    ins, outs = ports(a, b)
    pins = ", ".join(f".{p}({p})" for p in ins | outs)
    declarations = [f"{kind} [{w-1}:0] {p};" for kind, group in (("reg", ins), ("wire", outs))
                    for p, w in group.items()]
    (work / "tb.v").write_text(f"""module tb;
    {' '.join(declarations)}
    limit_drive dut({pins});
    integer i;
    reg [{sum(ins.values())-1}:0] pins;
    initial begin
        i = $fopen("pins.txt", "r");
        while ($fscanf(i, "%b", pins) == 1) begin
            {{{','.join(ins)}}} = pins;
            #1 $display("%b", {{{','.join(outs)}}});
        end
        $fclose(i);
    end
endmodule
""")
    return [(bits(r["inputs"], ins), bits(r["expect"], outs)) for r in rows]


def replay(work, source, standard, samples):
    run(work, "iverilog", "-g"+standard, "-s", "tb", "-o", "a.vvp", source, "tb.v")
    # The four input buses occupy 3*(A+B) bits. Split the widest case for the 30 s vvp budget.
    # Independent combinational inputs can be settled in separate runs.
    size = 64 if len(samples[0][0]) > 3 * 128 else len(samples)

    def batch(start):
        chunk = samples[start:start+size]
        with TemporaryDirectory(dir=work) as tmp:
            (Path(tmp) / "pins.txt").write_text("".join(pins + "\n" for pins, _ in chunk))
            actual = run(tmp, "vvp", work / "a.vvp").splitlines()
        equal(len(actual), len(chunk), source)
        for i, ((_, expected), output) in enumerate(zip(chunk, actual), start+1):
            equal(output, expected, (source, i))

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(batch, range(0, len(samples), size)))


def hardware(work, cli, expected, fmt):
    run(work, *cli, "--emit", fmt, "-o", "source")
    reader = "read_rtlil"
    raw = "source"
    if fmt in ("v", "sv"):
        reader = "read_verilog -sv" if fmt == "sv" else "read_verilog"
    else:
        run(work, "yosys", "-qp", "read_rtlil source; write_verilog -noattr raw.v")
        raw = "raw.v"
    replay(work, raw, "2012" if fmt == "sv" else "2005", expected)
    run(work, "yosys", "-qp", f"{reader} source; synth -top limit_drive -flatten -noabc; "
        "check -assert; scc -expect 0; write_verilog -noattr mapped.v; write_json cells.json")
    replay(work, "mapped.v", "2005", expected)
    cells = json.loads((work / "cells.json").read_text())["modules"]["limit_drive"]["cells"]
    kinds = [cell["type"] for cell in cells.values() if cell["type"] != "$scopeinfo"]
    equal(any("DFF" in kind or "LATCH" in kind for kind in kinds), False, fmt)
    return len(kinds)


def simulate(work, cli, rows):
    stimuli = "".join(json.dumps(r) + "\n" for r in rows)
    result = subprocess.run([*cli, "--sim", "-"], cwd=work, input=stimuli,
                            capture_output=True, text=True, timeout=30)
    if result.returncode:
        if not result.stderr.strip():
            result.check_returncode()
        return result.stderr.strip().splitlines()[0]
    trace = result.stdout.splitlines()
    count = len(rows)
    equal(len(trace), count + 1, "trace length")
    equal(json.loads(trace[-1]), dict(checked=count, samples=count, engine="interpreter", status="ok"),
          "simulation")
    for i, row in enumerate(rows, 1):
        equal(json.loads(trace[i-1]), dict(after=row["expect"], before=None, sample=i), i)
    return None


def preflight(work, cli, a, b, rows):
    old = list(vectors(a, b, original=True))
    equal(simulate(work, cli, old), None, "old requirements")
    first = next(i for i, (left, right) in enumerate(zip(old, rows, strict=True), 1) if left != right)
    error = simulate(work, cli, rows)
    equal(f"E_MISMATCH: sample {first} phase=after" in (error or ""), True, error)
    return first


def swapped_limits(work, cli, rows):
    swapped = []
    for row in rows:
        pins = row["inputs"]
        swapped.append(row | dict(inputs=pins | dict(minimum=pins["maximum"], maximum=pins["minimum"])))
    # Swapping distinct endpoints always inverts fault. Equal endpoints leave everything intact.
    first = next(i for i, row in enumerate(swapped, 1)
                 if row["inputs"]["minimum"] != row["inputs"]["maximum"])
    error = simulate(work, cli, swapped)
    equal(f"E_MISMATCH: sample {first} phase=after" in (error or ""), True, error)
    return first


def assess(work, template, exe, a, b, draft=None):
    cli = [exe, SOURCE]
    if (a, b) != (3, 2):
        cli.extend(["-P", f"A={a}", "-P", f"B={b}"])
    (work / SOURCE).write_text(template)
    rows = list(vectors(a, b))
    point = dict(vectors=len(rows), template_first_difference=preflight(work, cli, a, b, rows))
    if draft is None:
        return point
    (work / SOURCE).write_text(draft)
    failure = simulate(work, cli, rows)
    if failure:
        return point | dict(diagnostic=failure)
    point["swapped_first_difference"] = swapped_limits(work, cli, rows)
    expected = bench(work, a, b, rows)
    point["combinational"] = {fmt: hardware(work, cli, expected, fmt) for fmt in FORMATS}
    return point


def grade(work, exe, arm, path=None):
    template = (HERE / f"{arm}.xum").read_text()
    report = {}
    draft = None
    if path is not None:
        draft = (path / SOURCE).read_text()
        start, end = (int((path / f).read_text()) for f in ("start", "end"))
        elapsed = end - start
        changes = SequenceMatcher(None, template.splitlines(), draft.splitlines()).get_opcodes()
        head = template.split("    drive command")[0]
        body = re.sub(r"//[^\n]*", "", draft[len(head):])
        report = dict(elapsed_ns=elapsed, bytes=len(draft.encode()),
                      added=sum(j-i for op, _, _, i, j in changes if op != "equal"),
                      removed=sum(j-i for op, i, j, _, _ in changes if op != "equal"),
                      outside_region=not (draft.startswith(head) and draft.endswith("}\n")),
                      extra=json.loads((path / "extra.json").read_text()))
        if not 0 <= elapsed <= 300_000_000_000:
            return report | dict(diagnostic="timeout")
        if report["outside_region"] or report["extra"] or re.search(r"\b(reg|next|inst|fn|for)\b", body):
            return report | dict(diagnostic="outside designated combinational region")
    points = report["points"] = {}
    for a, b in WIDTHS:
        point = assess(work, template, exe, a, b, draft)
        points[f"{a}x{b}"] = point
        if "diagnostic" in point:
            return report | dict(diagnostic=point.pop("diagnostic"))
    return report | dict(diagnostic=None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path)
    parser.add_argument("--preflight", action="store_true")
    args = parser.parse_args()
    exe = args.compiler.resolve(strict=True)
    result = {}
    with TemporaryDirectory() as tmp:
        for arm in ARMS:
            if args.preflight:
                result[arm] = grade(Path(tmp), exe, arm)
                continue
            folder = HERE / "answers" / arm
            attempts = result[arm] = {"first": grade(Path(tmp), exe, arm, folder / "first")}
            if (folder / "repair").exists():
                equal(attempts["first"]["diagnostic"] is not None, True, "spurious repair")
                attempts["repair"] = grade(Path(tmp), exe, arm, folder / "repair")
    print(json.dumps(result, indent=2))
    if args.preflight:
        equal(result["sint"], result["uint"], "templates")
    else:
        for arm, attempts in result.items():
            equal(list(attempts.values())[-1]["diagnostic"], None, arm)


if __name__ == "__main__":
    main()
