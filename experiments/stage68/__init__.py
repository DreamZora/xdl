"""Cross-check actual storage writes against the same logical transaction history."""
from hashlib import sha256
import json
from pathlib import Path

from xumi_tools.coverage import decode, require
from xumi_tools.project.manifest import digest
from xumi_tools.replay.writes import compare_writes
from ..evidence import read_bytes
from ..stage64ram import vectors

HERE = Path(__file__).resolve().parent
LATENCY = {"soft": 0, "hard": 1}
CASES = ("normal", "drop", "repeat", "reset")
ARCHIVE_REVISION = "a6404b4e938a3a696c42e28ce7d60f12597c8414a3b8fc1b44afb58231032608"


def capture_reference(mapping):
    return decode(read_bytes(ARCHIVE_REVISION, f"experiments/stage68{mapping}/results.json"))


def reference():
    rows, counts = vectors()
    inputs = sha256()
    edges, accepted, resets, forbidden = [], [], [], []
    prior = None
    for n, row in enumerate(rows, 1):
        i = row["inputs"]
        inputs.update((json.dumps(i, sort_keys=True, separators=(",", ":"))+"\n").encode())
        if prior and not prior["inputs"]["rx_clk"] and i["rx_clk"]:
            edges.append(n)
            before = prior["expect"]
            if i["rx_rst"]:
                resets.append(n)
            if i["take"] and before["pending"]:
                target = forbidden if i["rx_rst"] else accepted
                target.append([n, before["cursor"], i["sample"]])
        prior = row
    require(forbidden == [[338, 255, 3117]] and len(edges) == 3088 and len(accepted) == 405,
            "changed reset or delivery stimulus")
    return dict(input_sha256=inputs.hexdigest(), edges=edges, accepted=accepted, resets=resets,
                forbidden=forbidden, counts=counts)


def inspect(book, ref, mapping):
    require(book["input_sha256"] == ref["input_sha256"] and book["accepted"] == ref["accepted"],
            "different inputs or accepted writes")
    require(book["runs"].keys() == set(CASES), "missing fault coverage")
    observations = {}
    for name, run in book["runs"].items():
        observed = run["writes"]
        result = compare_writes(ref["edges"], ref["accepted"], observed, latency=LATENCY[mapping],
                                depth=256, width=16)
        require((name == "normal") == (result["status"] == "matched"), f"wrong verdict {mapping}/{name}")
        observations[name] = result | dict(first_output=run["first_output"],
                                          at_reset=[r for r in observed if r[0] in ref["resets"]])
    return observations


def combine(paths):
    ref = reference()
    summary, reports = {}, {}
    for key, latency in LATENCY.items():
        folder = paths[key]
        ledger = folder/"ledger.json"
        book = decode(ledger.read_bytes())
        checks = inspect(book, ref, key)
        report = decode((folder/"results.json").read_bytes())
        baseline = capture_reference(key)
        require(report == baseline and digest(ledger) == report["ledger"], f"unbound evidence {key}")
        reports[key] = report
        writes = book["runs"]["normal"]["writes"]
        wrong = compare_writes(ref["edges"], ref["accepted"], writes, latency=1-latency, depth=256, width=16)
        require(wrong["status"] == "failed", "wrong latency accepted")
        summary[key] = dict(ledger=report["ledger"], runs=checks, wrong_latency=wrong)
    for case in CASES:
        a, b = (reports[k]["runs"][case] for k in LATENCY)
        require(all(a[k] == b[k] for k in ("first_output", "outputs_sha256", "sweep_sha256", "changed_outputs")),
                f"different public outputs for {case}")
    return dict(input_sha256=ref["input_sha256"], configurations=summary, edges=len(ref["edges"]),
                reset_edges=ref["resets"], forbidden=ref["forbidden"], counts=ref["counts"])
