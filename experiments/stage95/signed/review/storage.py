"""Cross the signed/bit-pattern boundary of a read-now RAM on actual edges."""
from pathlib import Path
from tempfile import TemporaryDirectory

from ..check import HERE, FORMATS, bits, equal, run, signed, trace
from .__main__ import FIX

INPUTS = dict(rst=1, store=1, payload=3, holes=3, limit=3)
OUTPUTS = dict(observed=3, bigger=1, less_equal=1, shifted=3, pending=3)


def rows():
    def pins(word, limit, prior):
        x, y = signed(word, 3), signed(limit, 3)
        return dict(observed=word, bigger=int(x > y), less_equal=int(x <= y),
                    shifted=(x >> 1) % 8, pending=prior)

    yield dict(rst=1, store=0, payload=0, holes=0, limit=0), None, pins(0, 0, 4)
    prior, old = 4, None
    for value in range(8):
        # Mask unwritten bits. Keep the word across the later reset of prior.
        for write, holes, payload, limit, reset in [
                (1, 0 if old is None else 7, value, 6, 0),
                (0, 7, 0, 7, 0), (0, 7, 0, 3, 1), (0, 7, 0, 0, 0)]:
            mixed = payload | (old & holes) if holes else payload
            before = pins(mixed, limit, prior)
            if write:
                old = payload
            prior = 4 if reset else mixed
            after = pins(payload | (old & holes), limit, prior)
            inputs = dict(rst=reset, store=write, payload=payload, holes=holes, limit=limit)
            yield inputs, before, after


def bench(work, vectors):
    lines = ["module tb;", "reg clk;"]
    for kind, pins in (("reg", INPUTS), ("wire", OUTPUTS)):
        lines.extend(f"{kind} [{w-1}:0] {name};" for name, w in pins.items())
    links = ", ".join(f".{p}({p})" for p in INPUTS | OUTPUTS)
    lines.extend([f"Memory dut(.clk(clk), {links});", "initial begin", "clk=0;"])
    for i, (inputs, before, after) in enumerate(vectors, 1):
        data = bits(inputs, INPUTS)
        lines.append(f"{{{','.join(INPUTS)}}} = {len(data)}'b{data}; #1;")
        for phase, values in (("before", before), ("after", after)):
            if phase == "after":
                lines.append("clk=1; #1;")
            if values is not None:
                expected = bits(values, OUTPUTS)
                lines.append(f"if ({{{','.join(OUTPUTS)}}} !== {len(expected)}'b{expected}) "
                             f'begin $display("bad {phase} sample {i}"); $finish; end')
        lines.append("clk=0; #1;")
    lines.extend(['$display("pass");', "end", "endmodule"])
    (work / "tb.v").write_text("\n".join(lines) + "\n")


def replay(work, fmt, source):
    mode = "-g2012" if fmt == "sv" else "-g2005"
    run(work, "iverilog", mode, "-s", "Memory", "-tnull", source)
    run(work, "iverilog", mode, "-s", "tb", "-o", "test", source, "tb.v")
    equal(run(work, "vvp", "test").splitlines()[0], "pass", source)


def check(work):
    vectors = list(rows())
    cmd = [FIX, HERE / "typed/Memory.xdl"]
    trace(work, cmd, vectors)
    bench(work, vectors)
    for fmt, suffix in FORMATS.items():
        file = "design" + suffix
        (work / file).write_text(run(work, *cmd, "--emit", fmt))
        load = {"v": "read_verilog", "sv": "read_verilog -sv"}.get(fmt, "read_rtlil")
        if fmt in ("v", "sv"):
            replay(work, fmt, file)
        else:
            run(work, "yosys", "-qp", f"{load} {file}; write_verilog -noattr raw.v")
            replay(work, "v", "raw.v")
        run(work, "yosys", "-qp", f"{load} {file}; synth -top Memory -flatten -noabc; "
            "check -assert; scc -expect 0; write_verilog -noattr net.v")
        replay(work, "v", "net.v")
    print(f"{len(vectors)} edges, {2*len(vectors)-1} observations on all outputs")


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        check(Path(tmp))
