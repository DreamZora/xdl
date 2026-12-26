"""Outside the DUT, check the witnesses for arbitration and isolation."""
from hashlib import sha256
import unittest

from ..rv32 import contract
from . import cpu


class Competition(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows, cls.programs = cpu.suite()

    def test_complete_programs_and_independent_ram_images(self):
        self.assertEqual(len(self.rows), 390)
        for prev, curr in zip(self.rows, self.rows[1:]):
            self.assertEqual(prev[1], curr[2])
        fields = ("commits", "cpu", "peer", "default_errors", "target_requests", "fault")
        for name, expected in (("sum", (22, 25, 11, 2, 34, 0)),
                               ("mmio", (9, 17, 11, 2, 26, 5)),
                               ("fetch_decerr", (1, 2, 1, 1, 2, 4))):
            result = self.programs[name]
            self.assertEqual(tuple(result[k] for k in fields), expected)
            self.assertGreater(result["both_pending"], 0)
        ram = contract.FINAL[256:508] + bytes.fromhex("11 77 33 aa")
        self.assertEqual(self.programs["sum"]["ram_sha256"], sha256(ram).hexdigest())
        clear = self.rows[113][2]
        self.assertEqual((clear["pc"], clear["retire"], clear["rd_we"], clear["mem_data"]),
                         (0x80000020, 1, 0, 0x01232323))
        self.assertEqual(self.programs["mmio"]["clears"], 1)

    def test_same_word_different_requesters(self):
        for name, sample, offset, winner in (("mmio", 12, 4, 1), ("sum", 164, 0, 0)):
            self.assertEqual(self.programs[name]["same_address"],
                             dict(accepted=sample, addr=0x80000000+offset,
                                  winner=winner, delivered=sample+4))
            # Fetch and data reads return identical bits. Their PROT tags
            # at the target are an independent witness of the grant order.
            first, second = (self.rows[sample+i][2] for i in (1, 5))
            self.assertEqual((first["s0_arprot"], second["s0_arprot"]),
                             (0, 4) if winner else (4, 0))

    def test_bad_delivery_address_and_commit(self):
        for sample, pin, value, error in (
            (14, "s0_arprot", 4, "sample 16: m1 .* does not own"),
            (24, "m1_bresp", 0, "sample 24: m1 wrong b reply"),
            (59, "m1_rdata", 0, "sample 59: m1 wrong r reply"),
            (111, "s2_araddr", 0x80000000, "sample 111: misrouted"),
            (114, "retire", 0, "commit 7"),
            (159, "m0_rresp", 0, "sample 159: m0 wrong r reply"),
        ):
            with self.subTest(sample=sample, pin=pin):
                rows = self.rows.copy()
                inputs, after, before = rows[sample-1]
                rows[sample-1] = inputs, after, before | {pin: value}
                with self.assertRaisesRegex(ValueError, error):
                    cpu.audit(rows)
