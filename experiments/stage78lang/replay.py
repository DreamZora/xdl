"""Compare an explicit engine trace and each RTL independently, including unknown bits."""
from hashlib import sha256
import json
import subprocess

from . import HERE, OLD, pins, require, vectors, word


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def fingerprint(data):
    return sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def call(work, *args, fails=False):
    run = subprocess.run(args, cwd=work, capture_output=True, text=True, timeout=75)
    require(run.returncode == int(fails), (work, args, run.returncode, run.stderr[:500]))
    if fails:
        require(not run.stdout and run.stderr, "bad or partial artifact on failure")
        return run.stderr.strip()
    require(not run.stderr, (work, args, run.stderr[:500]))
    return run.stdout


def interpreter(work, cmd, outputs, rows):
    text = "".join(json.dumps({"inputs": row})+"\n" for row, _ in rows)
    (work/"events.jsonl").write_text(text)
    raw = call(work, *cmd, "--events", "events.jsonl", "--known-bits")
    (work/"interpreter.log").write_text(raw)
    data = [json.loads(line) for line in raw.splitlines()]
    expected = dict(engine="interpreter", events=len(rows), status="ok", checked=0)
    require(data.pop() == expected and len(data) == len(rows), "missing interpreter observation")
    trace = []
    for event, record in enumerate(data, 1):
        result = {}
        require(record["event"] == event and set(record["after"]) == set(outputs), event)
        for name, width in outputs.items():
            pin = record["after"][name]
            v, k = pin["value"], pin["known"]
            require(type(k) is int and type(v) is int and 0 <= k < 1 << width and
                    v >= 0 and (v & ~k) == 0, (event, name, pin))
            result[name] = "".join(bit if known == "1" else "x" for bit, known in
                                   zip(word(v, width), word(k, width), strict=True))
        trace.append(result)
    return trace


def bench(inputs, outputs, name, count):
    lines = ["module bench;"]
    for direction, ports in (("reg", inputs), ("wire", outputs)):
        for port, width in ports.items():
            lines.append(f"  {direction} [{width-1}:0] {port};")
    connections = ", ".join(f".{pin}({pin})" for pin in (*inputs, *outputs))
    fmt = " ".join("%b" for _ in outputs)
    lines.extend([f"  {name} dut({connections});",
                  f"  reg [{sum(inputs.values())-1}:0] rows[0:{count-1}];",
                  "  integer n;", "  initial begin",
                  '    $readmemb("rows.txt", rows);',
                  f"    for (n = 0; n < {count}; n = n + 1) begin",
                  "      {" + ", ".join(inputs) + "} = rows[n];",
                  f'      #1; $display("{fmt}", {", ".join(outputs)});',
                  "    end", "  end", "endmodule", ""])
    return "\n".join(lines)


def hardware(work, cmd, fmt, outputs, count):
    source = "dut."+fmt
    (work/source).write_text(call(work, *cmd, "--emit", fmt, "--no-source-comments"))
    flag = {"v": "-g2005", "sv": "-g2012"}[fmt]
    call(work, "iverilog", flag, "-s", "bench", "-o", fmt+".vvp", source, "bench.v")
    text = call(work, "vvp", fmt+".vvp")
    (work/(fmt+".log")).write_text(text)
    trace = []
    for line in text.splitlines():
        row = dict(zip(outputs, line.split(), strict=True))
        for name, w in outputs.items():
            require(len(row[name]) == w and not set(row[name])-set("01x"), line)
        trace.append(row)
    require(len(trace) == count, f"{fmt}: missing RTL rows")
    return trace


def compare(rows, actual):
    """Record all affected pins, including wrong known bits, without treating X as a wildcard."""
    differences = {}
    for event, ((_, wanted), observed) in enumerate(zip(rows, actual, strict=True), 1):
        for pin, bits in wanted.items():
            if observed[pin] != bits:
                fault = differences.setdefault(pin, dict(first=event, expected=bits, observed=observed[pin],
                                                         events=0, bits=0))
                fault["events"] += 1
                fault["bits"] += sum(a != b for a, b in zip(bits, observed[pin], strict=True))
    return differences


def legacy(rows):
    """Predict the exact RC1 witness independently of the pass/fail specification."""
    result = []
    for inputs, expected in rows:
        merged = "".join("x" if old == "x" else selected
                         for old, selected in zip(expected["prior"], expected["direct"], strict=True))
        result.append(dict(expected, library_value=merged))
    return result


def run(work, compiler, name, width, library=None, edit=None):
    work.mkdir()
    inputs, outputs = pins(name, width)
    rows, counts = vectors(name, width)
    path = work/(name+".xdl")
    source = (HERE/path.name).read_text()
    if edit:
        before, after = edit
        require(source.count(before) == 1, "ambiguous edit")
        source = source.replace(before, after)
    path.write_text(source)
    cmd = [compiler, path.name, "-P", f"W={width}"]
    old = False
    if name == "Masked":
        cmd += ["--library-root", library]
        origin = library/"trial/XMaskMerge.xdl"
        old = digest(origin) == OLD
        manifest = json.loads(call(work, compiler, path.name, "--library-root", library, "--emit", "sources"))
        body, = [x for x in manifest["files"] if x["name"] == "XMaskMerge"]
        require(body["path"] == str(origin) and body["sha256"] == digest(origin)
                and body["key"] == "std.bits", "unexpected library selection")
    sig = json.loads(call(work, *cmd, "--emit", "signature"))
    for kind, contract in (("inputs", inputs), ("outputs", outputs)):
        require({k: v["width"] for k, v in sig[kind].items()} == contract, (name, width, kind))
    (work/"rows.txt").write_text("".join("".join(word(row[k], w) for k, w in inputs.items())+"\n"
                                         for row, _ in rows))
    (work/"bench.v").write_text(bench(inputs, outputs, name, len(rows)))
    check = dict(interpreter=interpreter(work, cmd, outputs, rows))
    for fmt in ("sv", "v"):
        check[fmt] = hardware(work, cmd, fmt, outputs, len(rows))
    mismatches = {engine: compare(rows, got) for engine, got in check.items()}
    require(all(check[engine] == check["interpreter"] for engine in ("sv", "v")),
            (work, "engine disagreement", str(mismatches)[:1000]))
    first = mismatches["interpreter"]
    if old:
        require(set(first) == {"library_value"} and check["interpreter"] == legacy(rows),
                ("different library fault", width, first))
    elif edit is None:
        require(not first, (work, first))
    return dict(status="contract_failed" if old else "mutant" if edit else "passed", differences=first,
                events=len(rows), coverage=counts, independent=fingerprint(rows), source=digest(path),
                outputs={engine: fingerprint(got) for engine, got in check.items()},
                rtl={fmt: digest(work/("dut."+fmt)) for fmt in ("sv", "v")})
