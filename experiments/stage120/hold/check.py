"""Independent Xumi / Icarus replays against a third, transaction-level oracle."""
from collections import Counter
import json
import subprocess


def run(*cmd, stdin=None, cwd=None):
    result = subprocess.run(cmd, input=stdin, capture_output=True, text=True, cwd=cwd)
    if result.returncode:
        raise RuntimeError(f"{cmd}: {result.stderr or result.stdout}")
    return result.stdout


def specialize(params):
    return [arg for key, value in params.items() for arg in ("-P", f"{key}={value}")]


def inputs(rows):
    return "".join(json.dumps({"inputs": row}) + "\n" for row, _ in rows)


def model_trace(compiler, path, params, rows):
    out = run(compiler, path, *specialize(params), "--sim", "-", stdin=inputs(rows))
    *samples, summary = map(json.loads, out.splitlines())
    assert summary["status"] == "ok" and summary["samples"] == len(rows)
    return [(s["before"], s["after"]) for s in samples]


def widths(module, params):
    w = params["W"]
    if module == "gated_delay":
        t = params["T"]
        return (dict(rst=1, advance=1, take=1, drop=1, sample=w, tag=t),
                dict(valid=1, reading=w, label=t))
    assert module == "peak"
    return dict(rst=1, put=1, restart=1, sample=w), dict(level=w, changed=1)


def rtl_trace(work, path, params, rows, bound=None):
    """The bench has no access to the candidate's extraction or generated trace."""
    mode = "-g2012" if path.suffix == ".sv" else "-g2005"
    files = [path, bound] if bound else [path]
    top = "xumi_bound_" + path.stem if bound else path.stem
    run("iverilog", mode, "-tnull", "-s", top, *files)
    ports, outputs = widths(path.stem, params)
    lines = ["module bench;", "reg clk;"]
    for kind, pins in [("reg", ports), ("wire", outputs)]:
        lines += [f"{kind} [{n-1}:0] {key};" for key, n in pins.items()]
    overrides = ", ".join(f".{k}({n})" for k, n in params.items())
    names = ", ".join(f".{k}({k})" for k in [*ports, *outputs])
    dut = top if bound else f"{top} #({overrides})"
    lines += [f"{dut} dut (.clk(clk), {names});", "initial begin", "clk=0;"]
    fmt = " ".join("%0d" for _ in outputs)
    observe = f'$display("{fmt}", {", ".join(outputs)});'
    for index, (row, _) in enumerate(rows):
        lines += [f"{k}={n}'d{row[k]};" for k, n in ports.items()]
        lines += ["#2;", observe if index else "", "clk=1; #2;", observe, "clk=0; #2;"]
    lines += ["end", "endmodule"]
    bench = work / "bench.v"
    bench.write_text("\n".join(lines) + "\n")
    binary = work / "bench"
    run("iverilog", mode, "-s", "bench", "-o", binary, *files, bench)
    values = [dict(zip(outputs, map(int, line.split()), strict=True))
              for line in run("vvp", binary).splitlines()]
    assert len(values) == 2 * len(rows) - 1
    return list(zip([None] + values[1::2], values[::2], strict=True))


def first_error(rows, actual):
    before = None
    assert len(rows) == len(actual)
    for i, ((_, after), got) in enumerate(zip(rows, actual), 1):
        for phase, expected, seen in zip(("before", "after"), (before, after), got):
            if expected != seen:
                assert expected and seen and seen.keys() == expected.keys()
                return i, phase, {k: (v, seen[k]) for k, v in expected.items() if seen[k] != v}
        before = after
    return None


def costs(work, compiler, rtl, *models):
    """Compare default configurations after the same generic synthesis."""
    counts = []
    for source in [rtl.read_text(), *(run(compiler, m, "--emit", "v") for m in models)]:
        (work / "dut.v").write_text(source)
        script = (f"read_verilog -sv dut.v; synth -flatten -noabc -top {rtl.stem}; "
                  "write_json dut.json")
        run("yosys", "-Q", "-q", "-p", script, cwd=work)
        cells = json.loads((work / "dut.json").read_text())["modules"][rtl.stem]["cells"]
        types = Counter(c["type"] for c in cells.values())
        assert all(t.startswith("$_") for t in types), types
        ff = sum(n for t, n in types.items() if "DFF" in t)
        counts.append((ff, len(cells) - ff))
    return counts
