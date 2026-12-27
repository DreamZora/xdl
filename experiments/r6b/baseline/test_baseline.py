"""Pin-only mutations and replay of the frozen non-overlapped baseline."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ...mcu import replay
from ...stage6a.oracle import vectors_text
from . import BASE, HANDLER, RX, TX, audit, local, old_rows, synthetic


class MultiCycle(unittest.TestCase):
    def test_two_engines_and_independent_schedule(self):
        result = json.loads(Path(__file__).with_name("results.json").read_text())
        self.assertEqual(result["top"], "IrqCore32")
        for scenario, length in (("dependencies", 53), ("load_irq", 48)):
            project = result["projects"][scenario]
            self.assertEqual(project["engines"], ["interpreter", "orc"])
            with TemporaryDirectory() as temp:
                work = Path(temp)
                top, _, _ = replay.leaf(work, local, directory="rv32")
                self.assertEqual(replay.files(work), project["sources"])
                top.vectors = old_rows(irq=scenario == "load_irq")
                self.assertEqual(sha256(vectors_text(top).encode()).hexdigest(),
                                 project["vectors_sha256"])
            seen = audit(top.vectors, scenario=scenario)
            self.assertEqual(project["samples"], length)
            self.assertEqual(project["observations"], seen)
            self.assertEqual(seen["speculative"], [])
            self.assertEqual(len(seen["commits"]), 8)
            if scenario == "dependencies":
                self.assertEqual(seen["effects"], [[33, "pop", 90], [49, "send", 100]])
                self.assertEqual(seen["stalled"], [31, 32, 47, 48])
            else:
                self.assertEqual(seen["interrupts"], [[38, BASE+24]])
                self.assertEqual(seen["commits"][-1], [48, BASE+24, 6, 232])

    def test_stalled_payload_early_commit_and_bad_dependency(self):
        for n, field, value in ((32, "addr", TX), (47, "wdata", 10), (42, "rd_data", 90)):
            rows = old_rows()
            rows[n-1][2][field] = value
            with self.subTest(n=n), self.assertRaisesRegex(ValueError, f"sample {n} {field}"):
                audit(rows)
        rows = old_rows()
        rows[34] = rows[36]  # Load retirement substituted for a response wait.
        with self.assertRaisesRegex(ValueError, "sample 35 retire: .*missing"):
            audit(rows)


class Synthetic(unittest.TestCase):
    def test_redirects_and_interrupts(self):
        seen = audit(synthetic.redirects(), overlap=True)
        self.assertEqual(seen["discarded"], [[14, BASE+16, 0], [19, BASE+24, 1]])
        self.assertEqual(seen["effects"], [[23, "pop", 90], [31, "send", 100]])
        self.assertEqual(len(seen["speculative"]), 6)
        for stalled in (True, False):
            rows = synthetic.interrupted(stalled=stalled)
            seen = audit(rows, scenario="cancel_irq", overlap=True)
            self.assertEqual(seen["interrupts"], [[18, BASE+24]])
            self.assertEqual(seen["discarded"], [[21 if stalled else 18, BASE+24, int(not stalled)]])
            self.assertEqual([r[2] for r in seen["requests"][-3:]], [BASE+24, HANDLER, BASE+24])

    def test_no_withdrawal_or_replacement_of_held_offer(self):
        for n, field, value in ((11, "req_valid", 0), (11, "addr", BASE+20),
                                (11, "strb", 3), (11, "retire", 1), (13, "rsp_ready", 0)):
            rows = synthetic.redirects()
            rows[n-1][2][field] = value
            with self.subTest(n=n, field=field), self.assertRaisesRegex(ValueError, f"sample {n} "):
                audit(rows, overlap=True)
        rows = synthetic.interrupted(stalled=True)
        rows[17][2]["addr"] = HANDLER
        with self.assertRaisesRegex(ValueError, "sample 18 addr"):
            audit(rows, scenario="cancel_irq", overlap=True)

    def test_wrong_path_mmio_rejected_at_offer(self):
        for n, port in ((15, RX), (20, TX)):
            rows = synthetic.redirects()
            rows[n-1][2].update(fetch=0, addr=port, write_en=int(port == TX))
            with self.subTest(port=port), self.assertRaisesRegex(ValueError, f"sample {n} fetch"):
                audit(rows, overlap=True)

    def test_late_reply_cannot_supply_the_next_instruction(self):
        rows = synthetic.redirects()
        del rows[14:16]  # Correct target fetch and response removed after BEQ.
        with self.assertRaisesRegex(ValueError, "sample 15 retire: .*missing"):
            audit(rows, overlap=True)
        rows = synthetic.interrupted(stalled=True)
        del rows[-3:-1]  # Even identical bytes at the same PC must be refetched.
        with self.assertRaisesRegex(ValueError, "sample 25 retire: .*missing"):
            audit(rows, scenario="cancel_irq", overlap=True)
        rows = synthetic.redirects()
        rows[19] = rows[18]  # Duplicated cancelled response without a request.
        with self.assertRaisesRegex(ValueError, "sample 20 rsp_ready"):
            audit(rows, overlap=True)
