"""Probe both declaration orders, the same wiring in Verilog and a lost ready path.

Standalone research experiment, not a requirement to keep rejecting valid pipes.
"""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage5.runner import edit
from ..stage7a.runner import invoke, success
from ..syntax.verify_rtl import ROOT, ToolFailure, run

HERE = Path(__file__).resolve().parent


def replay(work, top, *files, broken=False):
    run(work, "iverilog", "-g2001", "-tnull", *files)
    if not broken:
        run(work, "yosys", "-q", "-p",
            f"read_verilog {' '.join(files)}; hierarchy -check -top {top}; "
            "proc; flatten; check -assert; scc -expect 0")
    run(work, "iverilog", "-g2012", "-s", "tb", f"-DDUT={top}", "-o", "sim",
        *files, HERE / "tb.sv")
    if broken:
        try:
            run(work, "vvp", "sim", "+ignore_full")
        except ToolFailure as error:
            if error.code == 1 and "FATAL:" in str(error) and " expected=2 saw=9\n" in str(error):
                print("ready tied high: expected=2 saw=9")
                return
            raise
        raise ValueError("lost backpressure went undetected")
    result = run(work, "vvp", "sim").strip()
    if result != "accepted=32 delivered=32 stalled=12 simultaneous=28":
        raise ValueError(f"unexpected handshakes: {result}")
    print(f"{top}: 0 combinational loops, {result}")


def probe(work, binary):
    (work / "Fifo2.xdl").write_bytes((ROOT / "examples/fifo2/next.xdl").read_bytes())
    (work / "Chain.v").write_bytes((HERE / "Chain.v").read_bytes())
    fifo = success(invoke(work, [binary, "Fifo2.xdl"], "--emit", "v"))
    (work / "Fifo2.v").write_text(fifo)
    replay(work, "Chain", "Fifo2.v", "Chain.v")

    source = (HERE / "Pipe.xdl").read_text()
    a, b = [s for s in source.splitlines(keepends=True) if s.lstrip().startswith("inst ")]
    for name, text, col, wire in (
        ("Pipe.xdl", source, 100, "b.ready_in for a.ready_out"),
        ("Reversed.xdl", edit(source, a + b, b + a), 59, "a.valid_out for b.valid_in"),
    ):
        (work / name).write_text(text)
        result = invoke(work, [binary, name, "--lib", "Fifo2.xdl"], "--emit", "v")
        if result.returncode == 0:
            (work / "Pipe.v").write_text(success(result))
            print(f"{name} now compiles. Rechecking the emitted pipe.")
            replay(work, "Pipe", "Pipe.v")
            continue
        expected = f"{name}:6:{col}: E_NAME: unknown or unreadable value {wire} "
        if result.returncode != 1 or result.stdout or not result.stderr.startswith(expected):
            raise ValueError(f"unexpected failure: {result.stderr}")
        print(result.stderr.strip())

    (work / "NoBack.xdl").write_text(edit(source, "b.ready_in", "1"))
    command = [binary, "NoBack.xdl", "--lib", "Fifo2.xdl"]
    (work / "NoBack.v").write_text(success(invoke(work, command, "--emit", "v")))
    replay(work, "Pipe", "NoBack.v", broken=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", required=True, type=Path)
    args = cli.parse_args()
    with TemporaryDirectory() as directory:
        probe(Path(directory), args.compiler.resolve())
