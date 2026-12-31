from pathlib import Path
import unittest

from .scale import LANES, SIZES, generate, widths, workload


class TestScale(unittest.TestCase):
    def test_adjacency(self):
        for n in SIZES:
            layout = widths(n)
            self.assertEqual(len(layout) + sum(layout), n)
            self.assertLessEqual(abs(layout[-1] - LANES), 1)
            good, graph = generate(n)
            bad, other = generate(n, exchange=True)
            self.assertEqual(graph, other)
            self.assertEqual([name for name in good if good[name] != bad[name]], ["DmaMatrix.xum"])

    def test_every_leaf_has_its_own_address_and_selection_history(self):
        # Read each scalar port in temporal order without using the packed oracle.
        for n in (100, 9999, 10000, 10001):
            rows, _ = workload(n)
            identities = set()
            for bank, width in enumerate(widths(n)):
                for lane in range(width):
                    prefer, signature = False, []
                    for pins, post, pre in rows[1:]:
                        bit = 1 << lane
                        cpu = bool(pins[f"c{bank}"] & bit)
                        dma = bool(pins[f"d{bank}"] & bit)
                        ready = bool(pins[f"r{bank}"] & bit)
                        if cpu != dma:
                            signature.append(dma)
                        for observed in (pre, post):
                            accepted = ready and (cpu or dma)
                            owner = accepted and dma and (prefer or not cpu)
                            if (bool(observed[f"grant{bank}"] & bit) != accepted
                                    or bool(observed[f"dma{bank}"] & bit) != owner):
                                self.fail((n, bank, lane, pins))
                            if observed is pre and accepted:
                                prefer = not owner
                    identities.add(tuple(signature))
            self.assertEqual(len(identities), sum(widths(n)))


class TestCapacity(unittest.TestCase):
    def test_compiler_archive(self):
        from importlib.util import module_from_spec, spec_from_file_location

        from ...evidence import snapshot

        # The capacity record covers the original generator, including its file names.
        revision = "0496c7391714ada5fe491c87c66ce7e74896452c13dd9fba32948229537e3953"
        folder = Path("experiments/r6c/edits")
        with snapshot(revision, folder/"scale.py", folder/"Turn.xdl", folder/"capacity.json") as root:
            spec = spec_from_file_location(f"{__package__}.original_scale", root/folder/"scale.py")
            generator = module_from_spec(spec)
            spec.loader.exec_module(generator)
            self._check_archive(generator, root/folder/"capacity.json")

    def _check_archive(self, generator, archive):
        import json

        from ...r5.edits import fingerprint
        from ...stage7d.long_session import encode
        from ...stage7d.measure import digest
        from . import capacity

        report = json.loads(archive.read_text())
        self.assertEqual(report["generator_sha256"], digest(Path(generator.__file__)))
        self.assertEqual(set(report["projects"]), set(map(str, capacity.SIZES)))
        for size in capacity.SIZES:
            result = report["projects"][str(size)]
            files, _, manifest, want = capacity.inputs(size, generator=generator)
            self.assertEqual(result["records"], capacity.check_cost(size, result["counts"]))
            self.assertEqual(result["manifest_sha256"], fingerprint(files["project.json"]))
            self.assertEqual(result["sources"], manifest["sources"])
            self.assertEqual(result["vectors_sha256"], manifest["vectors"])
            expected = {"signature", "ir", "map", "timing", "sv", "v", "rtlil", "gates"}
            if size != capacity.EDGE[1]:
                expected.add("interpreter")
                trace = "".join(encode(row)+"\n" for row in want)
                self.assertEqual(result["cold"]["interpreter"]["sha256"], fingerprint(trace))
                self.assertIn("sample 14 phase=before signal=dma0", result["exchanged"])
            self.assertEqual(set(result["cold"]), expected)
            for item in result["cold"].values():
                self.assertTrue(all(item[k] > 0 for k in ("peak_kib", "ns", "bytes")))
        good, error, restore = report["edge"]
        self.assertEqual((good["children"], error["children"]), capacity.EDGE)
        self.assertEqual(error["code"], "E_TARGET")
        self.assertEqual(restore["children"], good["children"])
        self.assertEqual(restore["sv_sha256"], good["sv_sha256"])
        self.assertEqual(restore["rebuilt"], ["DmaMatrix", "GrantTail"])
