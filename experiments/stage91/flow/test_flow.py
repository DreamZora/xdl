import hashlib
import json
import unittest

from . import KINDS, reference, witness, workload
from .__main__ import REPORT, ROOT, sha
from ...legacy_patch import release_tree
from ...example_history import ROOT as HISTORY


class FlowAudit(unittest.TestCase):
    def test_archived_contracts(self):
        with release_tree() as tree:
            stored = sha(tree / "stdlib/std/XStored.xdl")
        data = json.loads(REPORT.read_text())
        self.assertEqual(set(data["cases"]), {"1", "8"})
        for width in (1, 8):
            archive = data["cases"][str(width)]
            self.assertEqual(set(archive["cases"]), set(KINDS))
            self.assertEqual(archive["interface"]["inputs"]["data_in"]["width"], width)
            self.assertEqual(archive["interface"]["outputs"]["data_out"]["width"], width)
            for name, (_, slots, bypass) in KINDS.items():
                item = archive["cases"][name]
                source = stored if name == "XStored" else sha(HISTORY / "experiments/stdlib/std" / f"{name}.xdl")
                self.assertEqual(item["source"], source)
                rows = reference(name, workload(width, name))
                self.assertEqual(item["edges"], len(rows))
                raw = "".join(json.dumps(row) + "\n" for row in rows)
                self.assertEqual(item["stimulus"], hashlib.sha256(raw.encode()).hexdigest())
                self.assertEqual(item["synthesized"], dict(ff_bits=(width + 1) * slots,
                                 ready=name == "XStored", valid=bypass, data=bypass))
                if width == 8:
                    for field, value in witness(rows).items():
                        self.assertEqual(item[field], value)

    def test_common_input_is_not_a_substitution_contract(self):
        cases = json.loads(REPORT.read_text())["cases"]["8"]["cases"]
        self.assertEqual(cases["XStored"]["accepted"], [2, 5, 6, 8, 10])
        self.assertEqual(cases["XCutReady"]["accepted"], [2, 5, 6, 8, 9])
        self.assertEqual(cases["XSkid"]["accepted"], [2, 5, 8])
        self.assertEqual(cases["XSkid"]["delivered"][0], [2, 165])
        self.assertEqual(cases["XStored"]["delivered"][0], [3, 165])
        self.assertIn("sample 2 phase=before signal=valid_out", cases["XSkid"]["against_stored"])
        self.assertIn("sample 3 phase=after signal=data_out", cases["XCutReady"]["against_stored"])

    def test_all_observable_states_and_inputs(self):
        # Check prefix coverage by walking the issued transactions. Reset
        # clears the queue even when both ends advertise a transfer.
        for name, states in (("XSkid", 3), ("XStored", 4), ("XCutReady", 7)):
            visits, queue, last = set(), [], 0
            for row in reference(name, workload(1, name)):
                inputs = row["inputs"]
                if "before" in row:
                    visits.add((tuple(queue), last if name == "XStored" else 0,
                                tuple(inputs.values())))
                if inputs["rst"]:
                    queue, last = [], 0
                    continue
                if inputs["valid_in"] and row["before"]["ready_in"]:
                    last = inputs["data_in"]
                    queue.append(last)
                if inputs["ready_out"] and row["before"]["valid_out"]:
                    self.assertEqual(queue.pop(0), row["before"]["data_out"])
            self.assertEqual(len(visits), states * 16)
