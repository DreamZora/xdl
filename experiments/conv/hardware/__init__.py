"""Emit and replay one native convolution design before and after synthesis."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ...stage7a.runner import invoke, success
from ...stage8b.system_hw.bench import replay as bench
from ...syntax.verify_rtl import run, yosys_read
from .structure import flattened, inventory


def vectors(inputs, outputs, rows):
    if "clk" in inputs or not rows or rows[0]["inputs"]["rst"] != 1:
        raise ValueError("expected implicit rising-edge vectors starting with reset")
    ports = SimpleNamespace(name="Conv", inputs=dict(clk=1, **inputs), outputs=outputs)
    samples = []
    for n, row in enumerate(rows):
        if (row["before"] is None) != (n == 0):
            raise ValueError(f"sample {n+1}: missing or unexpected pre-edge observation")
        samples.append((row["inputs"], row["after"], row["before"]))
    return SimpleNamespace(ports=ports, rows=samples)


def _synthesize(work, ports, target):
    rtl = target in ("sv", "v")
    read = yosys_read(target, "input") if rtl else "read_rtlil input.il"
    prepare = "proc; memory_share; memory_collect; opt_clean" if rtl else "write_verilog -noattr raw.v"
    script = (f"{read}; hierarchy -check -top Conv; design -save source; {prepare}; "
              "check -assert; write_json hierarchy.json; design -load source; "
              "synth -top Conv -flatten -noabc; check -assert; scc -expect 0; "
              "select -assert-none t:$mem*; write_json cells.json; write_verilog -noattr netlist.v")
    run(work, "yosys", "-q", "-p", script, timeout=600)
    raw = inventory(json.loads((work/"hierarchy.json").read_bytes())["modules"], ports, target)
    mapped = flattened(json.loads((work/"cells.json").read_bytes())["modules"], ports)
    return raw, mapped


def replay(work: Path, command: list[str], target: str, inputs: dict[str, int],
           outputs: dict[str, int], rows: list[dict]) -> dict:
    """Use real DUT exports, checking every known output at both observation points."""
    if target not in ("sv", "v", "rtlil", "gates"):
        raise ValueError(f"unknown target: {target}")
    case = vectors(inputs, outputs, rows)
    code = success(invoke(work, command, "--emit", target, timeout=120)).encode()
    with TemporaryDirectory(dir=work, prefix=f"sim-{target}-") as tmp:
        folder = Path(tmp)
        rtl = target in ("sv", "v")
        source = folder / (f"input.{target}" if rtl else "input.il")
        source.write_bytes(code)
        raw, mapped = _synthesize(folder, case.ports, target)
        for phase, path in [("raw", source if rtl else folder/"raw.v"),
                            ("mapped", folder/"netlist.v")]:
            try:
                bench(path, case)
            except ValueError as error:
                raise ValueError(f"{target} {phase}: {error}") from error
    return dict(bytes=len(code), sha256=sha256(code).hexdigest(), raw=raw, mapped=mapped,
                samples=len(rows), observations_per_replay=2*len(rows)-1)
