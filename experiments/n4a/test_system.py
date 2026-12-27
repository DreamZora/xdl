from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import firmware, layout, project, run
from .firmware import audit


class Archive(unittest.TestCase):
    record = json.loads(Path(__file__).with_name("results.json").read_bytes())

    def test_project(self):
        with TemporaryDirectory() as root:
            work = Path(root)
            ports, args = project.prepare(work)
            self.assertEqual(len(ports.outputs), 61)
            self.assertEqual(json.loads((work/"project.json").read_bytes()), self.record["manifest"])
            self.assertEqual(args[0], "PollSoc.xdl")
            with self.assertRaisesRegex(ValueError, "empty"):
                project.prepare(work)
            self.assertEqual((work/"data.hex").read_text(), project.image_text(layout.initial()))
            self.assertEqual((work/"code.hex").read_text(), project.image_text(firmware.image()))
        digest = sha256()
        for inputs in run.inputs():
            digest.update((json.dumps(dict(inputs=inputs))+"\n").encode())
        self.assertEqual(digest.hexdigest(), self.record["vectors_sha256"])

    def test_result_response_cannot_be_replaced(self):
        from .device import BASE
        idle = dict.fromkeys(project.OUTPUTS, 0)
        idle.update(s3_awready=1, s3_wready=1, s3_arready=1, s3_rready=1)
        rows = [({}, idle, None)]

        def upload(offset, data):
            rows.append(({}, idle, dict(idle, s3_awvalid=1, s3_wvalid=1, s3_awaddr=BASE+offset,
                                         s3_wdata=data)))

        upload(256, 0)
        upload(0, 1)
        case = layout.JOBS[0]
        for i, (total, value) in enumerate(zip(case.sums, case.quantized, strict=True)):
            rows.append(({}, idle, dict(idle, store=1, store_index=i,
                                         store_sum=total & 0xffffffff, store_value=value & 255)))
        rows.append(({}, idle, idle))
        rows.append(({}, dict(idle, s3_rdata=2), dict(idle, s3_arvalid=1, s3_araddr=BASE+4)))
        rows.append(({}, idle, dict(idle, s3_arvalid=1, s3_araddr=BASE+1024)))
        rows.append(({}, idle, dict(idle, s3_rvalid=1, s3_rready=0)))
        rows.append(({}, idle, dict(idle, s3_arvalid=1, s3_araddr=BASE+1028)))
        with self.assertRaisesRegex(ValueError, "outstanding result response"):
            run.jobs(rows)

    def test_evidence(self):
        self.assertEqual(self.record["layout"], layout.report())
        self.assertEqual(self.record["orc"], "E_TARGET")
        self.assertEqual(self.record["uart"], "12")
        self.assertEqual(self.record["exit_edge"], 34906)
        self.assertEqual(self.record["scan"], 1024)
        self.assertEqual(self.record["device_transactions"], 964)
        self.assertEqual(self.record["cpu"], audit.check(*audit.trace((42, 42))))
        for task in self.record["jobs"]:
            self.assertEqual((task["inputs"], task["results"], task["stalls"]), (486, 175, 172))
            self.assertEqual(task["last_store"] - task["start"], 2161)

    def test_first_differences(self):
        expected = {"premature": (3139, 4, 1, 2), "identity": (5185, 16, 1, 0),
                    "stale": (22438, 1024, layout.JOBS[1].sums[0] & 0xffffffff,
                              layout.JOBS[0].sums[0] & 0xffffffff)}
        self.assertEqual(self.record["faults"].keys(), expected.keys())
        for name, diff in self.record["faults"].items():
            self.assertEqual((diff["sample"], diff["address"]-layout.DEVICE,
                              diff["expected"], diff["actual"]), expected[name])
            self.assertEqual((diff["phase"], diff["pin"]), ("after", "s3_rdata"))
            word = firmware.image()[diff["pc"] - layout.ROM:][:4]
            self.assertEqual(int.from_bytes(word, "little") & 127, 3)
