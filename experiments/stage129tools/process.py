"""Host-side acceptance of xumi process with trusted Linux tools, without Python inside."""
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory

from xumi_tools.process import execute, replay


def isolated(root, compiler, yosys, iverilog, vvp):
    ivl = iverilog.parent.parent / "lib/x86_64-linux-gnu/ivl"
    tools = {"/xumi": compiler, "/bin/yosys": yosys, "/bin/iverilog": iverilog, "/bin/vvp": vvp,
             "/bin/sh": Path("/bin/sh"), "/bin/sleep": Path("/bin/sleep"),
             "/usr/bin/time": Path("/usr/bin/time"), "/ivl": ivl}
    headers = subprocess.check_output(["readelf", "-lW", compiler], text=True)
    readers = [f for f in tools.values() if f.is_file() and (f != compiler or "INTERP" in headers)]
    readers += [ivl / "ivl", ivl / "ivlpp", ivl / "vvp.tgt", *ivl.glob("*.vpi")]
    libraries = subprocess.check_output(["ldd", *readers], text=True)
    for path in re.findall(r"(/\S+) \(0x[0-9a-f]+\)", libraries):
        tools[path] = Path(path)
    cmd = ["bwrap", "--die-with-parent", "--unshare-all", "--clearenv", "--proc", "/proc",
           "--dev", "/dev", "--tmpfs", "/tmp"]
    for dest, source in tools.items():
        cmd += ["--ro-bind", source.resolve(strict=True), dest]
    cmd += ["--bind", root, "/project", "--chdir", "/project", "/xumi", "process"]

    def run(*args, expected="ok"):
        result = subprocess.run([*cmd, *args], capture_output=True, timeout=20)
        if result.returncode != int(expected != "ok") or result.stderr or not result.stdout:
            raise ValueError((args, result.returncode, result.stderr, result.stdout))
        report = json.loads(result.stdout)
        if report["status"] != expected:
            raise ValueError((args, expected, report, (directory(report) / "stderr").read_text()))
        return report

    def directory(report):
        return root / Path(report["record"]).relative_to("/project")

    return run, directory


def check(root, options):
    run, directory = isolated(root, **options)
    start = ("run", "--records", "records")
    shutil.copyfile("examples/adder/next.xum", root / "design.xum")
    compile_v = run(*start, "--input", "design.xum", "--output", "design.v",
                    "--", "/xumi", "design.xum", "--emit", "v", "-o", "design.v")
    run("publish", compile_v["record"], "rtl")
    synth = (*start, "--directory", "rtl", "--input", "design.v", "--output", "net.json",
             "--", "/bin/yosys", "-q", "-p")
    script = "read_verilog design.v; hierarchy -check -top Adder; check -assert"
    stale = root / "rtl/net.json"
    stale.write_text("stale")
    missing = run(*synth, script, expected="missing_output")
    if missing["returncode"] != 0 or stale.read_text() != "stale":
        raise ValueError(missing)
    mapped = run(*synth, script + "; write_json net.json")
    run("verify", mapped["record"])
    run("publish", mapped["record"], "delivery")
    adder = json.loads((root / "delivery/net.json").read_bytes())["modules"]["Adder"]
    if len(adder["ports"]["sum_out"]["bits"]) != 8 or not adder["cells"]:
        raise ValueError(adder)

    # Simulate the exact generated RTL. An intentionally wrong reference
    # makes vvp report ERROR and PASS together with exit code 0.
    bench = """module tb;
        wire [7:0] sum_out;
        wire carry;
        Adder dut(8'd255, 8'd1, 1'b1, sum_out, carry);
        initial begin
            #1;
            if ({carry, sum_out} !== 9'd257) $error("bad result");
            $display("PASS");
        end
    endmodule
    """
    for value, status in ((256, "diagnostic"), (257, "ok")):
        (root / "rtl/tb.sv").write_text(bench.replace("9'd257", f"9'd{value}"))
        rtl = run(*start, "--directory", "rtl", "--input", "design.v", "--input", "tb.sv",
                  "--output", "sim", "--", "/bin/iverilog", "-B/ivl", "-g2012", "-s", "tb",
                  "-o", "sim", "design.v", "tb.sv")
        sim = run(*start, "--directory", rtl["record"] + "/work", "--input", "sim",
                  "--runtime-file", "/ivl/system.vpi", "--expected-stdout", "PASS",
                  "--", "/bin/vvp", "sim", expected=status)
        if sim["returncode"] != 0 or "PASS" not in (directory(sim) / "stdout").read_text().splitlines():
            raise ValueError(sim)

    interrupted = run(*start, "--timeout", ".02", "--sample-resources",
                      "--", "/bin/sleep", ".1", expected="timeout")
    recovered = run("replay", interrupted["record"], "--timeout", "2")
    if not recovered["resources"]["samples"] or recovered["record"] == interrupted["record"]:
        raise ValueError(recovered)
    signal = run(*start, "--output", "cost", "--time-report", "cost",
                 "--", "/usr/bin/time", "-f", "%M", "-o", "cost", "/bin/sh", "-c",
                 "kill -TERM $$", expected="signal")
    if (signal["returncode"], signal["signal"]) != (143, 15):
        raise ValueError(signal)

    # Produce and consume historical requests on the host only.
    py = execute(root, "/bin/sh", "-c", "read a < design.xum; echo ok", records=root / "records",
                 inputs=["design.xum"], expected_stdout="ok")
    run("replay", "/project/records/" + py.directory.name)
    native = run(*start, "--input", "design.xum", "--expected-stdout", "ok",
                 "--", "/bin/sh", "-c", "read a < design.xum; echo ok")
    if replay(directory(native)).status != "ok":
        raise ValueError(native)
    return {"sum": 257, "stale": "missing_output", "vvp_zero_exit": ["diagnostic", "ok"],
            "timeout_replay": "ok", "wrapped_signal": signal["signal"], "legacy_both_ways": True}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("compiler", "yosys", "iverilog", "vvp"):
        parser.add_argument(field, type=Path)
    with TemporaryDirectory() as tmp:
        print(json.dumps(check(Path(tmp), {k: f.resolve(strict=True)
                                          for k, f in vars(parser.parse_args()).items()})))
