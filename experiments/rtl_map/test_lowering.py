import hashlib
import unittest
from unittest.mock import patch

from . import lowering


def lane(stage):
    # Allocate different bit numbers at each pass even for surviving objects.
    def word(n):
        start = stage * 100 + 8 * n
        return list(range(start, start + 8))

    count, data, first, second, unused = (word(i) for i in range(1, 6))
    if stage:
        second = first
    nets = dict(count=count, value=first, twin=second)
    ports = dict(data=data, value=first, twin=second)
    cells = dict(reg=dict(type="$dff", connections=dict(Q=count), port_directions=dict(Q="output")))

    def add(name, kind, out):
        cells[name] = dict(type=kind, connections=dict(A=count, B=data, Y=out),
                           port_directions=dict(A="input", B="input", Y="output"))

    add("first", "$add", first)
    if stage == 0:
        add("second", "$add", second)
    if stage < 2:
        add("dead", "$xor", unused)
        nets.update(add_a=first, add_b=second, unused=unused)
    return dict(netnames={k: dict(bits=v) for k, v in nets.items()}, cells=cells,
                ports={k: dict(bits=v) for k, v in ports.items()})


class Probe(unittest.TestCase):
    def setUp(self):
        self.snapshots = [lane(i) for i in range(3)]

    def test_only_proven_load_free_xor_is_deleted(self):
        self.assertEqual(lowering._deleted(*self.snapshots), "dead")
        for change in ("name_only", "lost_driver", "one_bit_load", "unknown_cleanup"):
            before, merged, cleaned = [lane(i) for i in range(3)]
            if change == "name_only":
                cleaned["cells"]["renamed"] = merged["cells"]["dead"]
            elif change == "lost_driver":
                del before["cells"]["dead"]
            elif change == "one_bit_load":
                reg = merged["cells"]["reg"]
                reg["connections"]["D"] = merged["netnames"]["unused"]["bits"][:1]
                reg["port_directions"]["D"] = "input"
            else:
                del cleaned["cells"]["reg"]
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "untracked"):
                lowering._deleted(before, merged, cleaned)

    def test_per_bit_projection_not_just_name(self):
        before, merged, cleaned = self.snapshots
        self.assertEqual(lowering._sum_drivers(before, True), ["first", "second"])
        self.assertEqual(lowering._sum_drivers(merged, True), ["first", "first"])
        self.assertEqual(lowering._sum_drivers(cleaned, False), ["first", "first"])
        cleaned["ports"]["value"]["bits"] = cleaned["ports"]["value"]["bits"][::-1]
        with self.assertRaisesRegex(ValueError, "untracked"):
            lowering._sum_drivers(cleaned, False)

    def test_site_and_pin_in_first_mismatch(self):
        cell = dict(type=lowering.LANE, connections=dict(clk=[2], rst=[3], data=list(range(4, 12)),
                                                       value=list(range(12, 20))))
        ports = dict(clk=[2], rst=[3], data_a=list(range(4, 12)), a=list(range(20, 28)))
        top = dict(cells=dict(left=cell), ports={k: dict(bits=v) for k, v in ports.items()})
        with self.assertRaisesRegex(ValueError, r"TraceTop\.left\.value"):
            lowering._check_sites(top, dict(left=dict(definition=lowering.LANE)))

    def test_reject_wrong_artifact_or_lost_origin(self):
        mapping = dict(outputs=dict(sv=dict(sha256=hashlib.sha256(b"dut").hexdigest())))
        with patch.object(lowering, "_snapshots", return_value=[]) as read:
            for rtl, target in (("dut", "v"), ("stale", "sv"), ("dut", "unknown")):
                with self.subTest(target=target), self.assertRaisesRegex(ValueError, "untracked"):
                    lowering.inspect(rtl, target, mapping)
            read.assert_not_called()
            with self.assertRaisesRegex(ValueError, "untracked.*snapshots"):
                lowering.inspect("dut", "sv", mapping)
            read.return_value = self.snapshots
            with self.assertRaisesRegex(ValueError, "untracked.*definitions"):
                lowering.inspect("dut", "sv", mapping)
