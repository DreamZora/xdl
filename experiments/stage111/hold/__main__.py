"""Run the log and both sealed tag edits; keep replay and timing separate."""
from experiments.holdout import submitted
from argparse import ArgumentParser
from difflib import ndiff
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage7d import engine_errors as edges
from experiments.stage91.types.check import FORMATS, bits, equal, run

from .oracle import FIRST_ERROR, LOG, MARK, vectors

HERE = Path(__file__).resolve().parent


def reject(work, exe, source, rows, step, signal, expected, observed):
    """An injected behavioral failure must not pass as a syntax or engine rejection."""
    (work / "fault.xum").write_text(source)
    proc = subprocess.run([exe, "fault.xum", "--sim", "-"], capture_output=True,
                          cwd=work, input=edges.lines(rows), timeout=30)
    equal(proc.returncode, 1, "fault status")
    message = (f"E_MISMATCH: sample {step} phase=after signal={signal} "
               f"expected={expected} actual={observed} ")
    equal(message in proc.stderr.decode(), True, proc.stderr)
    equal(len(proc.stdout.splitlines()), step - 1, "correct prefix")
    return proc.stderr.decode().strip()


def engines(plain, jit, files, rows, memory):
    src, = files
    top = Path(src).stem
    trace = edges.observations(rows)
    hit, = [(i, line.index(" = ") + 4, line.split()[-1])
            for i, line in enumerate(files[src].splitlines(), 1) if "drive hit =" in line]
    bad, prefix, diagnostic, detail = edges.fault(
        rows, trace, FIRST_ERROR, "hit", edges.span(src, *hit), top, {})
    result = dict(first_error=diagnostic, repaired={})
    for role, exe in (("plain", plain), ("llvm", jit)):
        with edges.session(exe, files, {}) as sim:
            if memory and role == "llvm":
                reason = f"LLVM ORC does not support memory {memory}. Use the interpreter"
                position = edges.span(src, 13, 13, memory)
                failure = dict(code="E_TARGET", instance=top, params={}, primary=position,
                               secondary=None, event=None)
                edges.check_failure(*sim.invoke("orc", "sim", edges.lines(rows)),
                                    failure, b"", reason)
                result["rejection"] = failure | {"message": reason}
            sim.success("interpreter", "sim", rows[:2], trace[:2], False)
            edges.check_failure(*sim.invoke("interpreter", "sim", bad),
                                diagnostic, prefix, detail)
            result["repaired"][role] = sim.success("interpreter", "sim", rows, trace, True)
    if not memory:
        with edges.session(jit, files, {}) as sim:
            sim.success("orc", "sim", rows[:2], trace[:2], False)
            edges.check_failure(*sim.invoke("orc", "sim", bad), diagnostic, prefix, detail)
            result["repaired"]["orc"] = sim.success("orc", "sim", rows, trace, True)
    return result


def hardware(work, exe, top, rows):
    log = top == "journal"
    inputs = LOG if log else MARK
    outputs = dict(hit=1, value=8, cursor=3, committed=1) if log else dict(hit=1, value=5)
    declarations = [f"{kind} [{width-1}:0] {name};"
                    for kind, group in (("reg", inputs), ("wire", outputs))
                    for name, width in group.items()]
    pins = ", ".join(f".{p}({p})" for p in inputs | outputs)
    (work / "tb.v").write_text(f"""module tb;
    reg clk;
    {' '.join(declarations)}
    {top} dut(.clk(clk), {pins});
    integer fd;
    reg [{sum(inputs.values())-1}:0] packed_in;
    initial begin
        clk = 0;
        fd = $fopen("pins", "r");
        while ($fscanf(fd, "%b", packed_in) == 1) begin
            {{{','.join(inputs)}}} = packed_in;
            #1 $display("%b", {{{','.join(outputs)}}});
            clk = 1;
            #1 $display("%b", {{{','.join(outputs)}}});
            clk = 0;
            #1;
        end
        $fclose(fd);
    end
endmodule
""")
    (work / "pins").write_text("".join(bits(r["inputs"], inputs) + "\n" for r in rows))
    expected = [bits(row[key], outputs) for row in rows
                for key in ("before", "expect") if key in row]

    def check(path, mode):
        run(work, "iverilog", mode, "-s", top, "-tnull", path)
        run(work, "iverilog", mode, "-s", "tb", "-o", "trial", path, "tb.v")
        # Do not compare the output before the very first reset in a two-state run.
        actual = run(work, "vvp", "trial").splitlines()[1:]
        for i, (got, want) in enumerate(zip(actual, expected, strict=True), 1):
            equal(got, want, (top, path, "after" if i % 2 else "before", i // 2 + 1))

    results = {}
    for fmt in FORMATS:
        run(work, exe, top + ".xum", "--emit", fmt, "-o", "design")
        read = {"sv": "read_verilog -sv", "v": "read_verilog"}.get(fmt, "read_rtlil")
        if read == "read_rtlil":
            run(work, "yosys", "-qp", "read_rtlil design; write_verilog -noattr raw.v")
            check("raw.v", "-g2005")
        else:
            check("design", "-g2012" if fmt == "sv" else "-g2005")
        run(work, "yosys", "-qp", f"{read} design; synth -top {top} -flatten -noabc; "
            "check -assert; scc -expect 0; write_verilog -noattr net.v; write_json cells.json")
        check("net.v", "-g2005")
        cell_dict = json.loads((work / "cells.json").read_text())["modules"][top]["cells"]
        types = [item["type"] for item in cell_dict.values() if item["type"] != "$scopeinfo"]
        results[fmt] = dict(observations=len(expected), cells=len(types),
                            flip_flops=sum("DFF" in kind for kind in types))
    return results


def assess(plain, jit, arm):
    log = arm == "journal"
    top = "journal" if log else "marker"
    src = top + ".xum"
    project = HERE if log else submitted(HERE / "answers") / arm
    source = (project / src).read_text()
    rows = list(vectors(log))
    memory = {"journal": "log_data", "memory": "words", "regs": None}[arm]
    result = dict(samples=len(rows), hits=sum(r["expect"]["hit"] for r in rows))
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / src).write_text(source)
        if not log:
            starter = (HERE / src).read_text().splitlines()
            answer = source.splitlines()
            equal(answer[:7] + answer[-2:], starter[:7] + starter[-2:], "outside sync")
            equal("ram " in source, arm == "memory", "storage type")
            starts, ends = json.loads((HERE / "answers/times.json").read_text())[arm]
            edits = list(ndiff(starter, answer))
            result["edit"] = dict(add=sum(s.startswith("+ ") for s in edits),
                                  remove=sum(s.startswith("- ") for s in edits),
                                  elapsed_ns=ends - starts)
            public = run(work, plain, src, "--sim", HERE / "public.jsonl")
            equal(json.loads(public.splitlines()[-1])["checked"], 5, "public example")
            result["starter"] = reject(work, plain, (HERE / src).read_text(), rows,
                                       4, "hit", 0, 1)
        else:
            probes = [dict(inputs=rows[0]["inputs"] | dict(clk=clk)) for clk in (0, 1)]
            unknown = dict.fromkeys(rows[0]["expect"])
            trace = run(work, plain, src, "--events", "-", stdin=edges.lines(probes).decode())
            equal([json.loads(s)["after"] for s in trace.splitlines()[:-1]],
                  [unknown, rows[0]["expect"]], "startup")
            result["writes"] = sum(r["expect"]["committed"] for r in rows)
            result["pauses"] = sum(r["inputs"]["pause"] for r in rows)
            result["last_write"] = rows[-9]["inputs"]["sample"]
            result["tail_scan"] = [r["expect"]["value"] for r in rows[-8:]]
            skipped = [i for i, row in enumerate(rows, 1)
                       if row["expect"]["committed"] and row["inputs"]["sample"] == 193
                       and row["inputs"]["slot"] == 7]
            equal(skipped, [len(rows) - 8], "only the final write is suppressed")
            bypass = source.replace("read_old", "read_new")
            paused = source.replace("offer & !pause", "offer")
            dropped = source.replace("sample, push)", "sample, push & !((sample == 193) & (slot == 7)))")
            result["mutants"] = {
                "bypass": reject(work, plain, bypass, rows, 11, "value", 1, 9),
                "pause": reject(work, plain, paused, rows, 13, "cursor", 2, 3),
                "drop": reject(work, plain, dropped, rows, 2099, "value", 193, 121),
            }
        result.update(engines(plain, jit, {src: source}, rows, memory))
        result["hardware"] = hardware(work, plain, top, rows)
    return result


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("plain", type=Path)
    parser.add_argument("jit", type=Path)
    args = parser.parse_args()
    scores = {arm: assess(args.plain.resolve(), args.jit.resolve(), arm)
              for arm in ("journal", "memory", "regs")}
    print(json.dumps(scores, indent=2))


if __name__ == "__main__":
    main()
