"""Generate one fresh bank, connect two buses and check actual pin handshakes."""
import argparse
import json
from pathlib import Path
import re
from shutil import copytree
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from experiments.axi_lite import protocol
from experiments.mcu import bridge
from experiments.stage6a.oracle import vectors_text, verify_trace
from experiments.stage78lang.replay import call, require
from experiments.stage92.mask.clients import edit
from experiments.stage97.protocols.apb.__main__ import hardware
from experiments.stage97.protocols.monitor import trace
from .oracle import suite

HERE = Path(__file__).resolve().parent
PROTOCOLS = HERE.parents[1] / "stage97/protocols"


def faults(work, cmd, case):
    results = {}
    source = work / "lib/io/apb_port.xum"
    original = source.read_text()
    for label, old, new, difference in (
        ("setup", "psel & penable", "psel", "phase=before signal=pready expected=0 actual=1"),
        ("mask", "drive wstrb = pstrb", "drive wstrb = 15",
         "phase=after signal=q_pending expected=3841 actual=1"),
    ):
        source.write_text(edit(original, old, new))
        result = subprocess.run(cmd, cwd=work, capture_output=True, text=True, timeout=30)
        witness = re.search(r"E_MISMATCH: sample (\d+) " + difference + r"\b", result.stderr)
        require(result.returncode == 1 and witness, (label, result.stderr))
        require(len(result.stdout.splitlines()) == int(witness[1]) - 1, label)
        results[label] = witness[0]
        source.write_text(original)
        verify_trace(case, call(work, *cmd))
    return results


def run(work, compiler, axi):
    inputs, outputs, rows = suite(axi)
    case = SimpleNamespace(vectors=rows)
    vectors = vectors_text(case)
    (work / "vectors.jsonl").write_text(vectors)
    top = "axi_panel" if axi else "apb_panel"
    cmd = [compiler, HERE / (top + ".xum"), "--lib", "generated/panel.xum",
           "--library-root", "lib"]
    if axi:
        cmd.extend(("--lib", HERE / "apb_panel.xum", "--lib", PROTOCOLS / "axi_lite/apb_bridge.xum",
                    "--library-root", PROTOCOLS / "axi_lite/lib"))
    failure = call(work, *cmd, "--emit", "ir", fails=True)
    require("E_IMPORT: unbound library io.apb" in failure, failure)
    cmd.extend(("--library-root", PROTOCOLS / "apb/lib"))
    sources = json.loads(call(work, *cmd, "--emit", "sources"))
    banks = [f["path"] for f in sources["files"] if f["name"] == "panel"]
    require(banks == ["generated/panel.xum"], banks)
    sim = [*cmd, "--sim", "vectors.jsonl"]
    stdout = call(work, *sim)
    verify_trace(case, stdout)
    actual = trace(vectors.splitlines(), stdout.splitlines())
    counts = dict(samples=len(rows), apb=bridge.check_apb(actual))
    require(all(counts["apb"][k] for k in ("stalls", "errors", "cancelled")), counts)
    strobes = {p["pstrb"] for ins, _, pre in actual if not ins["rst"]
               and (p := ins | pre)["pwrite"] and p["pready"] and p["paddr"] == 0}
    require(strobes == set(range(16)), strobes)
    counts["masks"] = len(strobes)
    if axi:
        events = protocol.check(actual)
        require(all(events["handshake_order"].values()) and events["stalls"]["r"]
                and events["stalls"]["b"] and events["cancelled"]["write"] == 2, events)
        counts["axi"] = events
    counts["hardware"] = hardware(work, cmd, top, inputs, outputs, rows)
    counts["faults"] = faults(work, sim, case)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        copytree(HERE / "lib", work / "lib")
        subprocess.run([sys.executable, "-m", "xumi_tools.regmap", HERE.parent / "panel.toml",
                        "--out", work / "generated"], stdout=subprocess.PIPE, check=True)
        print(json.dumps({"apb": run(work, compiler, False),
                          "axi_lite": run(work, compiler, True)}, indent=2))


if __name__ == "__main__":
    main()
