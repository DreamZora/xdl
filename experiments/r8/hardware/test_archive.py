"""Reconstruct each bit of the archived output stream without any HDL tools."""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..generate import materialize
from .pins import inspect, testbench

HERE = Path(__file__).resolve().parent


def render(observation):
    start, end = observation["gpio"]
    reset, resume = observation["watchdog"]
    samples = []
    for step in range(24001):
        pad = int(start <= step < end)
        wd = int(reset <= step < resume)
        done = int(step >= observation["done"])
        samples.append(f"1{pad}{pad}{wd}{done}0")
    for byte, offset in zip(b"R8\n", observation["starts"], strict=True):
        pattern = (1 << 9) | (byte << 1)
        for i in range(1000):
            bit = (pattern >> (i//100)) & 1
            samples[offset+i] = str(bit) + samples[offset+i][1:]
    return samples


def trace(samples):
    return "\n".join([*samples, "PASS", ""])


class Archive(unittest.TestCase):
    def test_external_faults(self):
        report = json.loads((HERE/"faults.json").read_bytes())
        result = report["reference"]
        samples = render(result)
        self.assertEqual(inspect(trace(samples)), result)
        self.assertEqual((result["observations"], result["idle_half_cycles"]), (24001, 11616))
        gpio = samples[:687] + ["100001"]*(24001-687)
        dropped = samples.copy()
        for i in range(10385, 11385):
            dropped[i] = "1"+dropped[i][1:]
        for name, rows in (("gpio_low", gpio), ("lost_frame", dropped)):
            observed = trace(rows)
            self.assertEqual(sha256(observed.encode()).hexdigest(), report[name]["trace_sha256"])
            with self.assertRaises(ValueError) as failure:
                inspect(observed)
            self.assertEqual(str(failure.exception), report[name]["error"])

    def test_hardware_archive(self):
        report = json.loads((HERE/"results.json").read_bytes())
        faults = json.loads((HERE/"faults.json").read_bytes())
        self.assertEqual(report["observed"], faults["reference"])
        self.assertEqual(report["tools"]["compiler_sha256"], faults["compiler"])
        project = report["project"]
        self.assertEqual(project["exports"]["v"]["sha256"], faults["verilog"])
        self.assertEqual(sha256(testbench().encode()).hexdigest(), report["bench_sha256"])
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            materialize(work, mode="handoff", div=25, debug=False)
            for key, pattern in (("sources", "*.xdl"), ("images", "*.hex")):
                self.assertEqual(project[key], {p.name: sha256(p.read_bytes()).hexdigest()
                                                for p in work.glob(pattern)})
        targets = {"v", "sv", "rtlil", "gates"}
        self.assertEqual(set(report["targets"]), targets)
        self.assertEqual(set(project["exports"]), targets)
        for target, result in report["targets"].items():
            self.assertEqual(result["cells"], result["flops"]+result["combinational"])
            self.assertEqual(set(result["clocks"]), {"io_clk", "sys_clk"})
            self.assertEqual(sum(result["clocks"].values()), result["flops"])
            for phase in ("raw", "mapped"):
                self.assertEqual(result[phase]["sha256"], report["observed"]["trace_sha256"], target)


if __name__ == "__main__":
    unittest.main()
