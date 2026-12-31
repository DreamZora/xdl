"""Demonstrate why the Fabric substitution is not an unrestricted Inbox replacement."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..evidence import read_bytes
from ..rtl_map.audit import require
from ..stage5.runner import edit
from ..stage7a.runner import invoke, success
from ..stage46a.projects import BIND
from ..syntax.verify_rtl import ROOT
from . import REVISION, bus
from .runner import materialize


def witness(binary, engine):
    with TemporaryDirectory() as temp:
        work = Path(temp)
        materialize(work, bus, "Fabric", "join")
        path = work / "AxiInbox.xdl"
        candidate = path.read_text()
        base = read_bytes(REVISION, "examples/interconnect/AxiInbox.xdl").decode()
        blank = dict.fromkeys(("rst awvalid awaddr awprot wvalid wdata wstrb bready arvalid araddr "
                               "arprot rready take return_read return_write code value").split(), 0)
        stimuli = [dict(rst=1), dict(wvalid=1, wdata=37, wstrb=5),
                   dict(awvalid=1, awaddr=4096), dict(take=1),
                   dict(return_write=1, bready=1), {}]
        file = work / "half.jsonl"
        file.write_text("".join(json.dumps({"inputs": blank | s})+"\n" for s in stimuli))

        def replay(src, libs):
            path.write_text(src)
            text = success(invoke(work, [binary, path.name, *libs], "--sim", file.name, "--engine", engine))
            *edges, last = map(json.loads, text.splitlines())
            require(last["engine"] == engine and len(edges) == last["samples"] == 6, "incomplete run")
            return edges

        reference = replay(base, [])
        actual = replay(candidate, BIND)
        for i, (old, new) in enumerate(zip(reference, actual, strict=True), 1):
            for phase in ("before", "after"):
                if i == 1 and phase == "before":
                    continue
                a, b = old[phase], new[phase]
                if i - int(phase == "before") in (2, 5, 6):
                    require(not a["pending"] and a["data"] == 37 and a["mask"] == 5, "missing stale W")
                    a = dict(a, data=0, mask=0)
                require(a == b, f"unexpected {phase} difference at {i}")
        relaxed = edit(candidate, "drive awready = !have_aw", "drive awready = pair_slot.ready_a")
        incorrect = replay(relaxed, BIND)
        require(incorrect[:4] == actual[:4] and incorrect[4]["before"]["awready"] == 1 and
                actual[4]["before"]["awready"] == 0, "expected premature AWREADY on B delivery")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=ROOT / "target/release/xumi")
    cli.add_argument("--orc", type=Path)
    args = cli.parse_args()
    for kind, binary in (("interpreter", args.compiler), ("orc", args.orc)):
        if binary:
            witness(binary.resolve(), kind)
            print(kind, "unused W differs after edge 2, premature AWREADY before edge 5")
