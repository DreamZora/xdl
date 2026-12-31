"""Check a live leaf edit against two independent pin oracles and actual Yosys outputs."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..editor.test_server import COMPILER
from ..rtl_map.audit import require
from ..stage113.synth import measure
from ..stage113.synth.check import first_difference, replay
from .test_impact import Impact, LEAF, ORIGINAL, PIPELINED


def vectors(stages):
    """Incoming data advances independently of the same-cycle combinational busy flag."""
    rows = []
    history = [(0, 0)] * stages
    for cycle in range(259):
        first, second = (cycle * 47) % 128, (cycle * 3 + 87) % 128
        busy = int(first != 0)
        rst = int(cycle in (0, 73, 129, 130, 257))
        row = dict(inputs=dict(rst=rst, first=first, second=second))
        if rows:
            row["before"] = dict(left=history[0][0], right=history[0][1], busy=busy)
        history = [(0, 0)] * stages if rst else [*history[1:], (first, second)]
        row["expect"] = dict(left=history[0][0], right=history[0][1], busy=busy)
        rows.append(row)
    return "readout", dict(clk=1, rst=1, first=7, second=7), dict(left=7, right=7, busy=1), rows


def exercise(client, work):
    pin = client.begin()
    client.change(client.uri, 2, {"text": PIPELINED})
    require(not client.diagnostics(client.uri, 2), "unexpected error on inserted stage")
    report = client.diff(2, pin)
    require(report["status"] == "ok", report)
    changes = report["diff"]
    cases = [vectors(1), vectors(2)]
    first = first_difference(cases[0][-1], cases[1][-1])
    require(first == dict(sample=2, phase="after", signal="left", old=47, new=0), first)
    summary = dict(edit=report["edit"], first=first, warnings=[w["kind"] for w in changes["warnings"]])
    for side, text, case in zip(("old", "new"), (ORIGINAL, PIPELINED), cases):
        root = work / side
        root.mkdir()
        (root / LEAF).write_text(text)
        args = [COMPILER, client.root / "readout.xum", "--lib", root / LEAF,
                "--lib", client.root / "activity.xum", "-P", "W=7"]
        measured = measure(root, args)
        require(not measured["warnings"], measured)
        result = replay(root, args, case)
        live = changes[side]
        require(live["metrics"]["register_bits"] == measured["metrics"]["flop_bits"], side)
        summary[side] = dict(**result, estimated=live["metrics"], pins=live["outputs"],
                             synthesized=measured["metrics"])
    require((client.root / LEAF).read_text() == ORIGINAL, "saved leaf changed")
    client.shutdown()
    return summary


if __name__ == "__main__":
    client = Impact()
    client.setUp()
    try:
        with TemporaryDirectory() as tmp:
            print(json.dumps(exercise(client, Path(tmp)), indent=2, sort_keys=True))
    finally:
        client.doCleanups()
