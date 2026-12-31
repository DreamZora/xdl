"""Exercise the native binder and replay its delivered files without a host toolchain."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from .sandbox import isolate

EXAMPLE = Path("examples/stage54bind")
IV, VVP = "/usr/bin/iverilog", "/usr/bin/vvp"
BIND = ["/xumi", "bind", "Bank.xum", "--extension", "local", "--device", "lab"]
VERIFY = ["--verify", "--iverilog", IV, "--vvp", VVP]


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def run(cmd, *args, error=None):
    result = subprocess.run([*cmd, *args], text=True, capture_output=True, timeout=90)
    if error:
        require(result.returncode == 1 and not result.stdout
                and all(term in result.stderr for term in error), (args, result))
        return result.stderr
    require(not result.returncode and not result.stderr, (args, result))
    return result.stdout


def inspect(out, checked):
    report = json.loads((out / "binding.json").read_text())
    status = "passed" if checked else "not_run"
    require(report["format"] == "xumi-physical-bind-v1" and report["top"] == "Bank"
            and report["device"] == "lab" and report["physical_verification"] == status, report)
    expect = {"Bank.left.stage": "LabReg", "Bank.right.stage": "LabReg", "Bank.choose": "LabGate"}
    require(report["instances"].keys() == expect.keys() and len(report["definitions"]) == 2, report)
    for name, cell in expect.items():
        site = report["instances"][name]
        leaf = report["definitions"][site["definition"]]
        check = leaf["verification"]
        cases = 16 if cell == "LabReg" else 4
        require(leaf["cell"] == cell and site["physical"] == name + ".physical", site)
        require(check["status"] == status and check["cases"] == (cases if checked else 0), check)
        if checked:
            require(check["rtl"] == ["v", "sv"], check)
        model = leaf["model"]
        require(model["path"] == f"/work/local/{cell}.v" and
                (out / model["file"]).read_bytes() == (EXAMPLE / "local" / f"{cell}.v").read_bytes(), model)
        for lang, row in (("v", "rtl_line"), ("sv", "sv_line")):
            for kind, field in (("model", "connections"), ("bound", "bound_connections")):
                lines = (out / f"{kind}.{lang}").read_text().splitlines()
                if kind == "bound":
                    require(f"{cell} physical(" in lines[site[row] - 1], site)
                for pin in site[field].values():
                    span = pin[lang]
                    line = lines[span["line"] - 1]
                    require(line[span["column"] - 1:span["end_column"] - 1] == span["name"], span)
    return report


def replay(cmd, work, report):
    """Check the top and both independent lanes, in addition to xumi's leaf checks."""
    stimulus, expected = [], []
    for row in (EXAMPLE / "short.jsonl").read_text().splitlines():
        sample = json.loads(row)
        stimulus.extend(f"{k} = {v};" for k, v in sample["inputs"].items())
        for phase, level in (("before", 0), ("expect", 1)):
            stimulus.append(f"clk = {level}; #1;")
            if phase in sample:
                stimulus.append('$display("%b%b%b %0d", q_l, q_r, grant, product);')
                s = sample[phase]
                expected.append(f"{s['q_l']}{s['q_r']}{s['grant']} {s['product']}")
    (work / "bench.v").write_text("""module Test;
reg clk, rst, en_l, en_r, d_l, d_r;
reg [7:0] a, b;
wire q_l, q_r, grant;
wire [15:0] product;
Bank dut(clk, rst, en_l, en_r, d_l, d_r, a, b, q_l, q_r, grant, product);
initial begin
""" + "\n".join(stimulus) + "\nend\nendmodule\n")
    models = ["checked/" + d["model"]["file"] for d in report["definitions"].values()]
    for lang, mode in (("v", "-g2005"), ("sv", "-g2012")):
        for kind in ("model", "bound"):
            rtl = f"checked/{kind}.{lang}"
            inputs = models if kind == "bound" else []
            run(cmd, IV, mode, "-s", "Test", "-o", "sim", rtl, *inputs, "bench.v")
            actual = run(cmd, VVP, "sim").splitlines()
            require(actual == expected, (rtl, actual, expected))
    return len(expected)


def check(args, work):
    shutil.copy(EXAMPLE / "Bank.xum", work)
    local = shutil.copytree(EXAMPLE / "local", work / "local")
    basic = isolate(args.xumi, work)
    path = run(basic, *BIND, "--out", "static")
    require(path.strip() == "static/binding.json", path)
    static = inspect(work / "static", False)
    verify = [*BIND, *VERIFY, "--out", "checked"]
    out = work / "checked"
    run(basic, *verify, error=("E_TOOL", IV))
    require(not out.exists(), "partial output with no Icarus installation")
    cmd = isolate(args.xumi, work, iverilog=args.iverilog, vvp=args.vvp)
    # 0011: old=0, reset=0, enabled write of 1. 01: only the low flag is active.
    for path, before, after, first in [
        (local / "LabReg.v", "posedge CK", "negedge CK",
         ("Bank.left.stage", "Bank.right.stage", "case=3 pulse=2 phase=after ", "q expected=1 actual=0")),
        (local / "package.toml", '"flags[0]", "flags[1]"', '"flags[1]", "flags[0]"',
         ("Bank.choose", "case=1 ", "y expected=0 actual=1")),
    ]:
        data = path.read_text()
        require(data.count(before) == 1, path)
        path.write_text(data.replace(before, after))
        run(cmd, *verify, error=("E_SIM", *first))
        require(not out.exists(), f"partial output after {path} mismatch")
        print(f"E_SIM: {', '.join(term.strip() for term in first)}")
        path.write_text(data)
    run(cmd, *verify)
    verified = inspect(out, True)
    require(verified["lock"] == static["lock"], "changed package lock after recovery")
    for stem in ("bound", "model"):
        for lang in ("v", "sv"):
            file = f"{stem}.{lang}"
            require((out / file).read_bytes() == (work / "static" / file).read_bytes(), file)
    samples = replay(cmd, work, verified)
    print(f"Bank: 2 definitions, 3 instances, 16 + 4 cases; {samples} top samples per RTL file")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("xumi", "iverilog", "vvp"):
        parser.add_argument(arg, type=Path)
    with TemporaryDirectory() as tmp:
        check(parser.parse_args(), Path(tmp))
