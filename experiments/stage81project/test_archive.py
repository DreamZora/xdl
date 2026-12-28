"""Replay the archived evidence checks without starting XDL or an EDA tool."""

from copy import deepcopy
from hashlib import sha256
import json
import unittest

from . import EXAMPLE, FILES, HERE, LOCK, TOP, digest, require
from .oracle import frames

PASSES = {"first", "odd", "recovered", "bad_member_back", "ignore_ready_back", "accepted_model", "final"}
FAILS = {"unknown": "E_IMPORT", "no_package": "E_EXTENSION", "stale": "E_LOCK",
         "restored_with_new_lock": "E_LOCK", "conflict": "E_LIBRARY", "old_vectors": "E_MISMATCH",
         "ignore_ready": "E_MISMATCH", "bad_member": "E_NAME"}


def verify(record):
    hashes = {p.relative_to(EXAMPLE).as_posix(): digest(p) for p in EXAMPLE.rglob("*")
              if p.is_file() and "build" not in p.relative_to(EXAMPLE).parts}
    require(record["inputs"] == hashes, "project changed")
    steps = record["steps"]
    require(set(steps) == PASSES | set(FAILS), "missing step")
    for step, code in FAILS.items():
        require(steps[step]["code"] == code, (step, code))
    require(steps["bad_member"]["secondary"] == dict(file=TOP, line=18, column=14, end_column=19),
            "missing caller")
    for key in ("restored_with_new_lock", "stale"):
        require(steps[key]["primary"]["file"] == LOCK, "wrong lock")
    for step, sample in (("ignore_ready", 3), ("old_vectors", 4)):
        require(steps[step]["event"]["index"] == sample, "wrong first disagreement")
    initial = steps["first"]
    require(initial == steps["final"], "rollback")
    for step in PASSES:
        case = steps[step]
        require(set(case["artifacts"]) == set(FILES), "missing build output")
        require(case["lines"] == dict(v=dict(logical=63, bound=55, cell=29),
                                      sv=dict(logical=54, bound=46, cell=23)), "caller mismatch")
        if step not in {"odd", "accepted_model"}:
            require(case["artifacts"] == initial["artifacts"], "stale files")
        if step not in {"first", "odd", "accepted_model", "final"}:
            continue
        mode = "odd" if step == "odd" else "even"
        evidence, coverage = frames(EXAMPLE, mode)
        require(case["mode"] == mode and len(evidence) == case["edges"] == 412 and
                coverage == case["coverage"], "input coverage")
        data = "".join(json.dumps(row if row["before"] is not None else
                                  {"inputs": row["inputs"], "expect": row["expect"]},
                                  sort_keys=True)+"\n" for row in evidence)
        require(sha256(data.encode()).hexdigest() == case["stimulus"], "stimulus")
        hw = case["hardware"]
        require(set(hw) == {"logical.v", "logical.sv", "bound.v", "bound.sv"}, "hardware views")
        for name, check in hw.items():
            require(check["rtl"] == case["artifacts"][name], "hardware artifact")
            if step == "accepted_model" and name.startswith("bound"):
                require(check["first"] == dict(sample=8, phase="after", expected="00", actual="01")
                        and check["wrong"] == 140 and check["trace"] != hw["logical.v"]["trace"],
                        "missed bad reset")
            else:
                require(not check["wrong"] and check["first"] is None and
                        check["trace"] == hw["logical.v"]["trace"], "hardware discrepancy")
    require(steps["odd"]["hardware"]["logical.v"]["trace"] != initial["hardware"]["logical.v"]["trace"],
            "root selection not visible")


class Archive(unittest.TestCase):
    def setUp(self):
        self.report = json.loads((HERE/"results.json").read_bytes())

    def test_complete(self):
        verify(self.report)

    def test_omitted_or_stale(self):
        steps = self.report["steps"]
        for edit in (lambda r: r.pop("odd"),
                     lambda r: r["odd"].update(steps["first"]),
                     lambda r: r["recovered"]["lines"]["sv"].update(bound=54),
                     lambda r: r["accepted_model"]["hardware"]["bound.v"].update(wrong=0),
                     lambda r: r["final"]["artifacts"].pop("verified"),
                     lambda r: r["old_vectors"]["event"].update(index=5)):
            copy = deepcopy(self.report)
            edit(copy["steps"])
            with self.assertRaises(ValueError):
                verify(copy)
