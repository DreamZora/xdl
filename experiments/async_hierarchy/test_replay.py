"""Check the hand-written trajectories and negative cases without EDA tools."""
import json
import unittest

from .__main__ import SOURCE, check_controls, vectors, verify_trace


class Trajectories(unittest.TestCase):
    def test_example_prefix(self):
        lines = (SOURCE / "short.jsonl").read_text().splitlines()
        self.assertEqual(len(lines), 14)
        self.assertEqual(list(map(json.loads, lines)), list(vectors(True, False))[:14])

    def test_old_values_and_controls(self):
        for rising in (True, False):
            for high in (False, True):
                rows = list(vectors(rising, high))
                self.assertEqual(len(rows), 28)
                history = [None] * 3
                previous = None
                for i, row in enumerate(rows, 1):
                    p = row["inputs"]
                    active = previous == (not rising) and p["clk"] == rising
                    if p["rst_n"] == high:
                        history = [0, 0, 3]
                    elif active and p["run"]:
                        history = [p["data_in"], *history[:2]]
                    self.assertEqual(list(row["expect"].values()), history, f"event {i}")
                    previous = p["clk"]

    def test_fault_requires_first_difference_and_complete_output(self):
        rows = list(vectors(True, False))[:4]
        trace = "1 xx xx xx\n2 00 00 11\n3 00 00 11\n4 01 01 00\nDONE\n"
        verify_trace(rows, trace, "bypass")
        for bad in (trace[:-5], trace.replace("2 00", "2 10"), trace.replace("4 01 01", "4 01 00")):
            with self.assertRaises(ValueError):
                verify_trace(rows, bad, "bypass")


def ports(inputs, outputs):
    return {p: dict(bits=bits, direction="input" if p in inputs else "output")
            for p, bits in (inputs | outputs).items()}


def cells(value):
    return {f"reg{i}": dict(type=f"$_DFF_PN{value}_", connections=dict(C=[2], R=[3], Q=[i]))
            for i in (7, 8)}


class Controls(unittest.TestCase):
    def test_check_physical_child_pins_and_reset_values(self):
        top = ports(dict(clk=[2], rst_n=[3], run=[4], data_in=[5, 6]),
                    dict(first=[9, 10], second=[11, 12], data_out=[7, 8]))
        child = ports(dict(c=[2], clear_n=[3], enable=[4], d=[5, 6]), dict(q=[7, 8]))
        calls = {k: dict(type="Stage", connections=dict(c=[2], clear_n=[3])) for k in ("a", "b")}
        graph = dict(Pipeline=dict(ports=top, cells=calls | cells(1)),
                     Stage=dict(ports=child, cells=cells(0)))
        check_controls(graph, True, False)
        calls["b"]["connections"]["clear_n"] = [4]
        with self.assertRaisesRegex(ValueError, "b.clear_n"):
            check_controls(graph, True, False)
        calls["b"]["connections"]["clear_n"] = [3]
        graph["Stage"]["cells"]["reg7"]["type"] = "$_DFF_PN1_"
        with self.assertRaisesRegex(ValueError, "Stage"):
            check_controls(graph, True, False)
