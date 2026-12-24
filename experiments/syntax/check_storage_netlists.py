"""Replay independent storage testbenches on zero-delay generic Yosys netlists."""

from pathlib import Path
from subprocess import TimeoutExpired
from tempfile import TemporaryDirectory

from . import check, check_channels, check_fifo, check_ram
from .frontend import compile_source
from .verify_rtl import ROOT, run


def cases():
    for depth in (5, 8):
        for mode in ("read_old", "read_new"):
            yield "ram", 8, depth, mode
    for depth in check_fifo.DEPTHS:
        yield "fifo", 8, depth, ""
    yield "event", 1, 1, ""
    for depth in (2, 4, 8):
        yield "async_fifo", 8, depth, ""


def replay(work, name, width, depth, mode):
    text = (ROOT / "examples/storage" / f"{name}.xdl").read_text()
    if name == "ram":
        if text.count("read_old(") != 1:
            raise ValueError("expected one read_old port")
        text = text.replace("read_old(", f"{mode}(")
    params = {} if name == "event" else {"W": width, "D": depth}
    design = compile_source(text, params)
    # The original RTL is never passed to Icarus. Require mapped storage.
    (work / "source.sv").write_text(design.rtl())
    run(work, "yosys", "-q", "-p",
        f"read_verilog -sv source.sv; synth -top {design.name} -noabc; check -assert; "
        "select -assert-none t:$mem*; select -assert-any t:$_DFF*; write_verilog -noattr dut.sv")

    if name == "fifo":
        check.simulate(work, design, list(check_fifo.vectors(width, depth)))
        return
    if name == "ram":
        bench, _ = check_ram.testbench(width, depth, mode == "read_new")
    else:
        bench = check_channels.testbench(design.name, width, depth)
    (work / "tb.sv").write_text(bench)
    run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", "dut.sv", "tb.sv")
    if "PASS" not in run(work, "vvp", "sim").splitlines():
        raise RuntimeError("netlist replay did not finish")


def main():
    count = 0
    for name, width, depth, mode in cases():
        label = "event" if name == "event" else f"{name} W={width} D={depth} {mode}".strip()
        with TemporaryDirectory() as tmp:
            try:
                replay(Path(tmp), name, width, depth, mode)
            except (OSError, ValueError, RuntimeError, TimeoutExpired) as exc:
                raise SystemExit(f"{label}: {exc}") from exc
        print(f"{label}: netlist replay passed")
        count += 1
    print(f"Storage: {count} generic netlists passed")


if __name__ == "__main__":
    main()
