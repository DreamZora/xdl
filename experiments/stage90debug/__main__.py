"""Reproduce the 90c Capture edit, failure, diagnosis and repair."""
import argparse
import json
from pathlib import Path

from xumi_tools.coverage import require
from xumi_tools.project import digest, encoded
from ..stage86projects import LEAF, oracle
from . import HERE, MEASURE, TOP
from .editor import Editor
from .snapshot import inspect, locate, token


def run(exe, ivl):
    editor = Editor()
    editor.setUp()
    try:
        editor.begin(exe)
        editor.missing_source()
        initial, original = inspect(editor, exe, ivl, probe=True)
        rename = editor.refactor()
        renamed, prior = inspect(editor, exe, ivl, previous=original["netmap"])
        require(renamed["trace"] == initial["trace"] and renamed["wave"] == initial["wave"],
                "changed by rename or formatting")

        # The new requirement excludes equality. No edit has implemented it yet.
        mismatch, _ = inspect(editor, exe, ivl, strict=True, error="E_MISMATCH")
        diag = mismatch["diagnostic"]
        event = diag["event"]
        wanted = list(oracle(strict=True))[1]["inputs"]
        require(event == dict(index=2, phase="after", kind="sample", signal="ready_in",
                              expected=1, actual=0, inputs=wanted)
                and diag["instance"] == "Capture" and diag["primary"]["file"] == TOP
                and token(editor.live[TOP], diag["primary"]) == "can_take"
                and diag["secondary"]["file"] == "trace.jsonl" and diag["secondary"]["line"] == 2,
                diag)
        require(all(mismatch[k] == renamed[k] for k in ("sources", "versions", "inputs")),
                "mixed failure and waveform")
        mismatch["location"] = locate(editor, prior, event, False)
        issue = editor.break_leaf()
        broken, _ = inspect(editor, exe, ivl, strict=True, error="E_NAME")
        diag = broken["diagnostic"]
        require(diag["instance"] == issue["data"]["instance"] and diag["event"] is None
                and diag["primary"] == dict(file=LEAF, line=2, column=27, end_column=34)
                and diag["secondary"] == dict(file=MEASURE, line=10, column=14, end_column=21)
                and token(editor.live[LEAF], diag["primary"]) == "missing", diag)
        broken["lsp"] = dict(code=issue["code"], data=issue["data"], range=issue["range"],
                             related=issue["relatedInformation"][0]["location"]["range"])

        editor.update(LEAF, editor.live[LEAF].replace(">= missing", "> limit"))
        repaired, current = inspect(editor, exe, ivl, strict=True, previous=prior["netmap"])
        repaired["location"] = locate(editor, current, event, True)
        require(repaired["stimulus"] == broken["stimulus"] == mismatch["stimulus"], "changed test")
        path = "Capture." + event["signal"]
        for version, key in ((renamed, "actual"), (repaired, "expected")):
            require(version["wave"]["sample2"][event["phase"]][path] == event[key], key)
        editor.restore()
        restored, final = inspect(editor, exe, ivl, previous=current["netmap"])
        require(all(restored[k] == initial[k] for k in initial.keys() - {"versions", "guards"})
                and final == original,
                "incomplete rollback")
        return dict(compiler=digest(exe), editor=editor.guards, initial=initial, rename=rename, renamed=renamed,
                    mismatch=mismatch, broken=broken, repaired=repaired, restored=restored)
    finally:
        editor.doCleanups()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path)
    parser.add_argument("--ivl-dir", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = run(args.compiler.resolve(strict=True), args.ivl_dir and args.ivl_dir.resolve(strict=True))
    if args.check:
        require(result == json.loads((HERE/"results.json").read_bytes()), "changed debug replay")
    print(encoded(result).decode(), end="")
