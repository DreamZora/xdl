from hashlib import sha256
import re
import unittest

from .random_program import SEEDS, source


class RandomProgramTests(unittest.TestCase):
    def test_frozen_sources(self):
        self.assertEqual(SEEDS, (32, 2026, 65537))
        expected = (
            "11e9d84bd7bb57e49e091c6e81a54148e70cf7d4b7a1bc8398c53379b748b770",
            "eb21c63c41ccabf45247fb446e9a6d8ecc3d177b2914b1c6651450acf3f1ec43",
            "535205d4d6c6c5c3d3ca84ff1caeac5bbf7d14aadbf7a01c0ca31e2816b42ec3",
        )
        self.assertEqual(tuple(sha256(source(seed).encode()).hexdigest() for seed in SEEDS),
                         expected)

    def test_initialized_on_both_branch_paths(self):
        widths = {"lb": 1, "lbu": 1, "lh": 2, "lhu": 2, "lw": 4, "sb": 1, "sh": 2, "sw": 4}
        for seed in (*SEEDS, 1, 2, 3, 4):
            text, data = source(seed).split(".section .data\n")
            self.assertEqual(data.count(".word"), 16)
            self.assertTrue(text.endswith("    addi x1, x0, 1\n    sw x1, -256(x31)\n"
                                          ".globl stop\nstop:\n    jal x0, stop\n"))
            lines = text.splitlines()
            initialized = {"x0"}
            branches = 0
            for i, line in enumerate(lines):
                if not line.startswith("    "):
                    continue
                op = line.split()[0]
                regs = re.findall(r"\bx\d+\b", line)
                if op.startswith("b"):
                    self.assertEqual(lines[i+2], line.split()[-1] + ":")
                    self.assertTrue(lines[i+1].startswith("    xor "))
                    branches += 1
                if op in widths:
                    offset = int(line.split()[-1].split("(")[0])
                    if regs[-1] == "x31":
                        self.assertEqual(line, "    sw x1, -256(x31)")
                    else:
                        self.assertEqual(regs[-1], "x30")
                        self.assertTrue(0 <= offset < 64 and offset % widths[op] == 0)
                if op.startswith("b") or op in ("sb", "sh", "sw"):
                    self.assertTrue(set(regs) <= initialized, line)
                else:
                    self.assertTrue(set(regs[1:]) <= initialized, line)
                    # A skipped instruction cannot define a new register.
                    if lines[i-1].startswith("    b"):
                        self.assertIn(regs[0], initialized)
                    if regs[0] in ("x30", "x31"):
                        self.assertNotIn(regs[0], initialized)
                    initialized.add(regs[0])
            self.assertEqual(branches, 12)
