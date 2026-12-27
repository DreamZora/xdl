"""Perturb architectural pins independently of ROM bytes and decoded AHB transfers."""
from types import SimpleNamespace
import unittest

from ..interrupts import firmware
from ..stage8b import system as storage
from . import ahb, model, retirement


def run(poll, fast):
    image = firmware.expected(polling=poll)
    raw = model.trace(image, fast=fast)
    reference = SimpleNamespace(rom=image.ljust(1024, b"\0"), final=firmware.ram())
    rows = storage._rows(raw, reference)[:len(raw)]
    return rows, ahb.decode(rows)[0], image


class Retirement(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows, cls.completed, cls.image = run(False, True)

    def test_both_firmware_and_return_paths(self):
        for poll in (False, True):
            for fast in (False, True):
                with self.subTest(poll=poll, fast=fast):
                    retirement.check(*run(poll, fast))

    def corrupt(self, n, field, error):
        rows = self.rows.copy()
        inputs, post, pre = rows[n-1]
        rows[n-1] = inputs, post, pre | {field: pre[field] ^ 1}
        with self.assertRaisesRegex(ValueError, f"sample {n} {error}"):
            retirement.check(rows, self.completed, self.image)

    def first(self, field):
        return next(n for n, (_, _, pre) in enumerate(self.rows, 1) if pre and pre[field])

    def test_elf_registers_and_side_effects(self):
        first = self.first("retire")
        for sample, field, error in (
            (2, "wmask", "wmask without retirement"),
            (2, "rd_we", "rd_we without retirement"),
            (first, "insn", "instruction"),
            (first, "mem_data", "non-memory"),
            (first, "rd_data", "writeback"),
            (first, "next_pc", "next PC"),
            (self.first("csr_read"), "csr_read", "CSR access"),
            (self.first("rmask"), "mem_addr", "load"),
            (self.first("rmask"), "rd_data", "destination"),
            (self.first("wmask"), "wmask", "store"),
            (self.first("interrupt"), "rd_we", "interrupt"),
            (self.first("interrupt"), "htrans", "AHB active"),
            (len(self.rows), "mem_data", "store"),
        ):
            with self.subTest(sample=sample, field=field):
                self.corrupt(sample, field, error)

    def test_transfer_count_timing_and_identity(self):
        fetch = min(self.completed)
        for sample in (fetch, fetch+1, self.first("retire")):
            with self.subTest(sample=sample):
                broken = dict(self.completed)
                if sample == fetch:
                    del broken[fetch]
                else:
                    broken[sample] = broken[fetch]
                with self.assertRaisesRegex(ValueError, f"sample {sample} AHB completion"):
                    retirement.check(self.rows, broken, self.image)
        for kind in ("F", "R", "W"):
            sample = next(n for n, t in self.completed.items() if t[0] == kind)
            commit = next(n for n in range(sample+1, len(self.rows)+1) if self.rows[n-1][2]["retire"])
            op, addr, mask, data, resp = self.completed[sample]
            wrong = (op, addr, mask, data ^ 1, resp)
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, f"sample {commit} AHB transfers"):
                retirement.check(self.rows, self.completed | {sample: wrong}, self.image)

    def test_truncation_at_otherwise_valid_retirement(self):
        count = self.first("retire")
        with self.assertRaisesRegex(ValueError, "exit word"):
            retirement.check(self.rows[:count], {n: t for n, t in self.completed.items() if n <= count},
                             self.image)
