import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from . import FILES, TASKS, WIDTHS, material, prepare
from .grade import method
from .oracle import aligned, corrupt, original, packet, vectors


class Packets(unittest.TestCase):
    def test_public_files_and_restrictions(self):
        for task in TASKS:
            with TemporaryDirectory() as directory:
                path = Path(directory)/"packet"
                prepare(task, path)
                self.assertEqual({p.name for p in path.iterdir()}, {FILES[task[0]], "TASK.txt"})
                with self.assertRaises(FileExistsError):
                    prepare(task, path)
                code = (path/FILES[task[0]]).read_text()
                self.assertFalse(method(task, code.replace("reg ", "let ")))
                if task.endswith("short"):
                    self.assertFalse(method(task, code))
        for name in "ab":
            pair = [material(task)[FILES[name]].split("\n\n") for task in TASKS if task.startswith(name)]
            self.assertEqual(pair[0][::2], pair[1][::2])
            self.assertNotEqual(pair[0][1], pair[1][1])

    def test_range_and_sign(self):
        for width in WIDTHS:
            sign = 1 << (width-1)
            mask = 2*sign-1
            for k in range(32):
                for word in (0, 1, sign-1, sign, sign+1, mask):
                    self.assertEqual(aligned(word, k, False, width), (word << k) & mask)
                    self.assertEqual(aligned(word, k, True, width), word >> k)
                    for inv in (0, 1):
                        pins = dict(label=6, reading=word, distance=k, half=0, invert=inv)
                        signed = word - (1 << width) if word & sign else word
                        payload = ((signed >> k) & mask) ^ (mask if inv else 0)
                        self.assertEqual(packet(pins, width), (0b110110110 << width) | payload)

    def test_faults_are_observable(self):
        for kind in "ab":
            for width in WIDTHS:
                rows, coverage = vectors(kind, width)
                self.assertGreater(min(coverage.values()), 0)
                self.assertNotEqual(original(kind, rows, width), rows)
                for label, faulty in corrupt(kind, rows):
                    held, prev = 0, None
                    mismatch = False
                    for row in faulty:
                        inputs = row["inputs"]
                        if kind == "a":
                            if inputs["rst"]:
                                held = 0
                            elif inputs["take"]:
                                held = aligned(inputs["data_in"], inputs["distance"],
                                               inputs["right"], width)
                            mismatch = held != row["expect"]["value"]
                        else:
                            value = 0 if inputs["rst"] or prev is None else packet(prev, width)
                            mismatch = value != row["expect"]["packet"]
                            prev = inputs if inputs["valid"] and not inputs["rst"] else None
                        if mismatch:
                            break
                    self.assertTrue(mismatch, label)
