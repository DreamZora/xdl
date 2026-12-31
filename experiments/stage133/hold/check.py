"""Independent minimum-over-accepted-samples oracle and delivered-path test."""
import json
from pathlib import Path
from shutil import copy, which
import subprocess
import sys
import tempfile


HERE = Path(__file__).resolve().parent
IP = (HERE / "sensor.sv").read_text()
MANIFEST = (HERE / "ip.toml").read_text()
OUTPUTS = {"left": "low_a", "right": "low_b"}
LIBS = ["gauges.xum", "--lib", "probe.xum", "--lib", "valley.xum"]


def vectors(bits):
    half = 1 << (bits - 1)
    pattern = [
        (1, 0, 1, 1, -half, -half),
        (0, 0, 1, 1, -2, -1),
        (0, 1, 1, 1, -4, -3),
        (1, 1, 1, 1, half-1, half-1),
        (0, 0, 1, 1, 1, half-1),
        (0, 0, 1, 0, -half, -half),
        (0, 0, 0, 1, 0, -half),
        (1, 0, 0, 0, -1, -1),
    ]
    values = [-half, -half+1, -2, -1, 0, 1, 2, half-1]
    for i in range(64):
        pattern.append((int(i % 11 == 10), int(i % 7 == 6), i & 1, (i >> 1) & 1,
                        values[(i * 3 + i // 8) % 8], values[(5 * i + i // 8) % 8]))

    def minima():
        return {f"low_{pin}": min(log) % (2 * half) for pin, log in history.items()}

    for i, (rst, pause, ae, be, a, b) in enumerate(pattern):
        pins = dict(rst=rst, pause=pause, a_en=ae, b_en=be,
                    a=a % (2 * half), b=b % (2 * half))
        row = dict(inputs=pins)
        if i:
            row["before"] = minima()
        if rst:
            history = {"a": [0], "b": [0]}
        elif not pause:
            for pin, value in (("a", a), ("b", b)):
                if pins[f"{pin}_en"]:
                    history[pin].append(value)
        row["expect"] = minima()
        yield row


def run(work, *args):
    result = subprocess.run(args, cwd=work, capture_output=True, text=True, timeout=60)
    if result.returncode:
        raise RuntimeError(f"{args}: {result.stderr} {result.stdout}")
    return result.stdout


def check_delivery(work, bits, side, rows):
    """Clamp the external cell alone; only the selected subtree may change."""
    bench = [f"""module bench;
reg clk, rst, pause, a_en, b_en;
reg [{bits-1}:0] a, b;
wire [{bits-1}:0] low_a, low_b;
gauges dut(.*);
initial begin
  clk=0;"""]
    samples = []
    for i, row in enumerate(rows, 1):
        for pin, value in row["inputs"].items():
            width = bits if pin in {"a", "b"} else 1
            bench.append(f"{pin}={width}'d{value};")
        if i != 1:
            bench.append('#1; $display("%0d %0d", low_a, low_b);')
            samples.append((i, "before", row["before"]))
        bench.append('#1; clk=1; #1; $display("%0d %0d", low_a, low_b); clk=0;')
        samples.append((i, "after", row["expect"]))
    bench.append("$finish(0); end endmodule")
    (work / "bench.sv").write_text("\n".join(bench))
    (work / "clamp.sv").write_text(IP.replace("assign Q = state;", "assign Q = 0;"))
    for implementation in ("sensor.sv", "clamp.sv"):
        run(work, "iverilog", "-g2012", "-s", "bench", "-o", "sim",
            "bound.v", implementation, "bench.sv")
        observed = run(work, "vvp", "sim").splitlines()
        for (i, phase, expected), line in zip(samples, observed, strict=True):
            want = dict(expected)
            if implementation == "clamp.sv":
                want[OUTPUTS[side]] = 0
            assert line == f"{want['low_a']} {want['low_b']}", (
                bits, side, implementation, i, phase, want, line)


def count_cells(work, design):
    run(work, "yosys", "-q", "-p", f"read_verilog -sv {design}; "
        "synth -flatten -noabc -top gauges; check -assert; write_json net.json")
    cells = json.loads((work / "net.json").read_bytes())["modules"]["gauges"]["cells"]
    gates = [c["type"] for c in cells.values() if c["type"] != "$scopeinfo"]
    flops = sum("DFF" in kind for kind in gates)
    return flops, len(gates) - flops


def check(xumi, work):
    for name in ("sensor.sv", "ip.toml", "gauges.xum", "probe.xum", "valley.xum"):
        copy(HERE / name, work)

    def invoke(status, *args):
        code = {"error": 2, "mismatch": 1}.get(status, 0)
        result = subprocess.run([xumi, "rtl_ip", "--yosys", which("yosys"), *args],
                                cwd=work, text=True, capture_output=True, timeout=90)
        assert result.returncode == code, (args, result.stderr, result.stdout)
        report = json.loads(result.stdout)
        assert report["status"] == status, report
        return report

    raw = invoke("inspected", "--rtl", "sensor.sv", "--module", "sensor")
    assert "samples" not in raw and raw["parameters"] == {"TOP_BIT": 4}, raw
    bound = work / "bound.v"
    for width, side in ((1, "left"), (31, "right"), (3, "left"), (3, "right")):
        bits = width + 2
        rows = list(vectors(bits))
        (work / "samples.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        site = f"gauges.{side}.monitor"
        args = [*LIBS, "-P", f"W={width}", "--instance", site, "--manifest", "ip.toml",
                "--iverilog", which("iverilog"), "--vvp", which("vvp"), "--sim", "samples.jsonl",
                "--out", "bound.v"]
        lock = f"{side}-{width}.lock"
        report = invoke("sampled", *args, "--write-lock", lock)
        assert report["instance"] == site and report["samples"] == len(rows), report
        assert report["parameters"] == {"TOP_BIT": bits-1}, report
        for name, direction in (("X", "input"), ("Q", "output")):
            assert report["ports"][name] == dict(direction=direction, signed=True, width=bits)
        assert "sensor" in bound.read_text().splitlines()[report["binding_line"]-1]
        check_delivery(work, bits, side, rows)
        print(f"{site} BITS={bits}: {len(rows)} samples, normal and clamped")
        if width == 3 and side == "right":
            model = run(work, xumi, *LIBS, "-P", "W=3", "--emit", "v")
            (work / "model.v").write_text(model)
            for files in ("model.v", "sensor.sv bound.v"):
                ff, logic = count_cells(work, files)
                assert ff == 2 * bits, (files, ff)
                print(f"{files}: {ff} FF, {logic} other generic cells")
        bound.unlink()

    def reject(code, *extra):
        report = invoke("error", *args, *extra)
        assert code in report["error"] and not bound.exists(), report
        print(code, report["error"][:160])

    rtl = work / "sensor.sv"
    rtl.write_text(IP + "// changed dependency\n")
    reject("E_LOCK", "--lock", lock)
    rtl.write_text(IP.replace("input signed", "input"))
    reject("E_PORT")
    rtl.write_text(IP)
    manifest = work / "ip.toml"
    manifest.write_text(MANIFEST.replace("BITS - 1", "W - 1"))
    reject("E_PARAM")
    manifest.write_text(MANIFEST.replace("BITS - 1", "BITS"))
    reject("E_PORT")
    manifest.write_text(MANIFEST)

    for fault, old, new, sample, phase, view, want, got in (
        ("early", "assign Q = state;", "assign Q = VALID && !CLEAR ? X : state;",
         2, "before", "rtl", 0, 31),
        ("reset", "if (CLEAR)", "if (CLEAR && VALID)", 4, "after", "rtl", 0, 31),
        ("synth", "else if (VALID && X < state) state <= X;",
         "`ifdef SYNTHESIS\n        else if (X < state) state <= X;\n`else\n"
         "        else if (VALID && X < state) state <= X;\n`endif",
         3, "after", "synth", 31, 29),
    ):
        rtl.write_text(IP.replace(old, new))
        first = invoke("mismatch", *args)["first"]
        assert not bound.exists()
        expected = dict(sample=sample, phase=phase, signal="low_b", expected=want,
                        actual=got, view=view, inputs=rows[sample-1]["inputs"])
        assert all(first[key] == value for key, value in expected.items()), first
        print(fault, first)

    rtl.write_text(IP)
    invoke("sampled", *args, "--lock", lock)
    print("restored original files; lock accepted")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="sensor probes ") as tmp:
        check(Path(sys.argv[1]).resolve(strict=True), Path(tmp))
