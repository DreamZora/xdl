"""Host-only independent stimuli. Run every IP operation inside a fresh network namespace."""
from pathlib import Path
from shutil import copy, which
from tempfile import TemporaryDirectory
import json
import subprocess
import sys

from experiments.stage120.public import vectors
from experiments.stage120.public.__main__ import (
    HERE as PUBLIC, interface, interface_faults, replay_faults,
)
from experiments.stage133bind.sandbox import isolate, libs

HERE = Path(__file__).resolve().parent
SIM = ["--iverilog", "/usr/bin/iverilog", "--vvp", "/usr/bin/vvp"]


def sandbox(xumi, work):
    yosys = Path(which("yosys")).resolve(strict=True)
    abc = yosys.with_name("yosys-abc")
    techmap = yosys.parent.parent / "share/yosys/techmap.v"
    return [
        *isolate(xumi, work, iverilog=which("iverilog"), vvp=which("vvp")),
        "--ro-bind", yosys, "/usr/bin/yosys", "--ro-bind", abc, "/usr/bin/yosys-abc",
        "--ro-bind", techmap, "/usr/share/yosys/techmap.v", *libs([yosys, abc]),
    ]


def invoke(cmd, *args, status, error=None, yosys="/usr/bin/yosys"):
    call = [*cmd, "/xumi", "rtl_ip", "--yosys", yosys, *args]
    result = subprocess.run(call, capture_output=True, text=True, timeout=90)
    code = {"error": 2, "mismatch": 1}.get(status, 0)
    if result.returncode != code or result.stderr:
        raise RuntimeError((args, result.returncode, result.stdout, result.stderr))
    report = json.loads(result.stdout)
    assert report["status"] == status, report
    if error:
        assert error in report["error"], report
    return report


def standalone(cmd, work):
    blink = Path("examples/blink")
    for file in ("Blink.xum", "Blink.sv"):
        copy(blink / "compare" / file, work)
    copy(blink / "cycle.jsonl", work)
    (work / "blink.toml").write_text((HERE / "blink.toml").read_text().replace(
        "../../examples/blink/compare/", ""))
    ip = ["--manifest", "blink.toml", "-P", "CLK_HZ=12"]
    invoke(cmd, *ip, status="error", error="E_PROCESS", yosys="/missing")
    inspect = invoke(cmd, *ip, status="inspected")
    assert inspect["parameters"] == {"CLK_HZ": 12, "BLINK_HZ": 2}
    assert not inspect["model"] and inspect["simulation"] == "not_run"
    invoke(cmd, *ip, "--sim", "cycle.jsonl", status="error", error="E_MODEL")
    sampled = invoke(cmd, *ip, *SIM, "--cosim", "cycle.jsonl", status="external_sampled")
    assert sampled["samples"] == 7 and sampled["simulation"] == "external_only"
    args = ["Blink.xum", *ip, *SIM, "--sim", "cycle.jsonl", "--out", "bound.v"]
    rtl = work / "Blink.sv"
    original = rtl.read_text()
    rtl.write_text(original.replace("posedge", "negedge"))
    invoke(cmd, *args, status="error", error="unsupported clock")
    rtl.write_text(original)
    report = invoke(cmd, *args, status="sampled")
    assert report["top"] == "xumi_bound_Blink" and report["samples"] == 7
    delivered = (work / "bound.v").read_text()
    assert "Blink #(.BLINK_HZ(2), .CLK_HZ(12)) physical" in delivered.splitlines()[report["binding_line"]-1]
    invoke(cmd, *args, status="error", error="File exists")
    assert (work / "bound.v").read_text() == delivered
    rtl.write_text("module ip #(parameter [1:0] W=1)(input [W-1:0] a,output [W-1:0] y); assign y=a; endmodule")
    invoke(cmd, "--module", "ip", "--rtl", "Blink.sv", "-P", "W=5", status="error", error="E_PARAM")
    print("Blink: external-only and model 7 samples each; missing tool/model, clock, overwrite, truncation rejected")


def public(cmd, work, top, width):
    meter = top == "packet_meter"
    ip = "legacy_bytes.v" if meter else "legacy_median.sv"
    for name in (ip, top + ".xum", "byte_counter.xum"):
        copy(PUBLIC / name, work)
    rows = list(getattr(vectors, top)(width))
    (work / "vectors.jsonl").write_text(vectors.jsonl(rows))
    args = [top + ".xum", "-P", f"W={width}", "--module", Path(ip).stem, "--rtl", ip,
            *SIM, "--sim", "vectors.jsonl", "--out", "bound.v"]
    if meter:
        args += ["--lib", "byte_counter.xum", "--instance", "packet_meter.u"]
    bound = work / "bound.v"
    if width == 3:
        if meter:
            model = work / "packet_meter.xum"
            source = model.read_text()
            model.write_text(source.replace("body=payload, overhead=header", "body=header, overhead=payload"))
            error = invoke(cmd, *args, status="error", error="E_MISMATCH")
            first = json.loads(error["error"])["event"]
            assert (first["index"], first["phase"], first["signal"], first["actual"]) == (2, "after", "bytes_seen", 7)
            assert not bound.exists()
            model.write_text(source)
        rtl = work / ip
        source = rtl.read_text()
        for name, fault, keys in interface_faults(top, source):
            rtl.write_text(fault)
            error = invoke(cmd, *args, status="error")
            assert all(key.lower() in error["error"].lower() for key in keys), (name, error)
            assert not bound.exists()
        for name, fault, expected in replay_faults(top, source):
            rtl.write_text(fault)
            first = invoke(cmd, *args, status="mismatch")["first"]
            keys = ("sample", "phase", "signal", "expected", "actual", "view")
            assert tuple(first[k] for k in keys) == expected, (name, first, expected)
            assert first["inputs"] == rows[first["sample"] - 1]["inputs"] and not bound.exists()
        rtl.write_text(source)
    report = invoke(cmd, *args, status="sampled")
    assert report["samples"] == len(rows) and report["ports"] == interface(top, width)
    assert report["simulation"] == "interpreter+external" and report["model"]
    mode = "-g2001" if meter else "-g2012"
    subprocess.run([*cmd, "/usr/bin/iverilog", mode, "-s", top, "-tnull", "bound.v", ip],
                   check=True, timeout=30)
    print(top, width, len(rows), "samples")


def selective(cmd, work):
    for file in ("sensor.sv", "gauges.xum", "ip.toml", "probe.xum", "valley.xum"):
        copy(HERE / "hold" / file, work)
    copy(HERE / "short.jsonl", work)
    args = ["gauges.xum", "--lib", "probe.xum", "--lib", "valley.xum", "-P", "W=3",
            "--instance", "gauges.right.monitor", "--manifest", "ip.toml"]
    checked = invoke(cmd, *args, "--write-lock", "ip.lock", status="checked")
    assert checked["simulation"] == "not_run"
    args += [*SIM, "--sim", "short.jsonl", "--lock", "ip.lock", "--out", "bound.v"]
    rtl = work / "sensor.sv"
    original = rtl.read_text()
    rtl.write_text(original + "// modified\n")
    invoke(cmd, *args, status="error", error="E_LOCK")
    assert not (work / "bound.v").exists()
    rtl.write_text(original)
    report = invoke(cmd, *args, status="sampled")
    assert report["samples"] == 8 and report["parameters"] == {"TOP_BIT": 4}
    lines = (work / "bound.v").read_text().splitlines()
    for name, item in report["bound_connections"].items():
        span = item["v"]
        line = lines[span["line"]-1]
        assert line[span["column"]-1:span["end_column"]-1] == name, (item, line)
        pin = report["connections"][name]["pin"]
        assert f".{pin}({name})" in lines[report["binding_line"]-1]
    print("gauges.right.monitor: lock rejected, restored, checked physical locations and 8 samples")


def main(xumi):
    for case in (standalone, selective):
        with TemporaryDirectory(prefix="Xumi IP ") as temp:
            work = Path(temp)
            case(sandbox(xumi, work), work)
    for name in ("impulse_filter", "packet_meter"):
        for width in (1, 3, 9, 65):
            with TemporaryDirectory(prefix="Xumi IP ") as temp:
                work = Path(temp)
                public(sandbox(xumi, work), work, name, width)


if __name__ == "__main__":
    main(sys.argv[1])
