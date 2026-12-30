"""Prepare the same restricted fabric with an explicit or generated response chain."""

import json
from pathlib import Path
from shutil import copyfile, copytree

from experiments.stage78lang.replay import call, require
from experiments.stage92.mask.clients import edit
from experiments.stage167 import check


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ROOTS = ["--library-root", "lib", "--library-root", "stdlib"]
REPLY = ["reply_path.xdl", *ROOTS]


def prepare(work, compiler, variant):
    require(variant in ("hand", "generated"), variant)
    box, args = check.prepare(work, compiler)
    copytree(ROOT / "stdlib", work / "stdlib")
    copyfile(HERE / "reply.json", work / "reply.json")
    # Replace only the response instance. All request pins and the caller are unmodified.
    remote = work / "remote.xdl"
    remote.write_text(edit(remote.read_text(), "inst response = handoff.mailbox[W = 33](",
                           "inst response = reply_path("))
    if variant == "hand":
        copyfile(HERE / "reply_path.xdl", work / "reply_path.xdl")
    else:
        call(work, *box, "wiring", "plan", "reply.json", *ROOTS)
        circuit = call(work, *box, "wiring", "emit", "reply.json", "chain", *ROOTS)
        (work / "reply_path.xdl").write_text(circuit)
    report = json.loads(call(work, *box, "wiring", "check", "reply.json", *REPLY))
    require([s["state_bits"] for s in report["chain"]["steps"]] == [73, 34], report["chain"])
    return [compiler, *args, "--lib", "reply_path.xdl", "--library-root", "stdlib"]
