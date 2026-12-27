import unittest

from . import diff, hierarchy, rebuild


class TestChanges(unittest.TestCase):
    graph = {
        "NativeMcu": {"boot": "BootRom", "ram": "ScratchRam", "bus": "Bus"},
        "Bus": {"a": "Port$W$8", "b": "Port$W$8", "c": "Port$W$4"},
        "BootRom": {}, "ScratchRam": {}, "Port$W$8": {}, "Port$W$4": {},
    }

    def test_shared_instance_and_specialization(self):
        paths = dict(hierarchy(self.graph))
        self.assertEqual(paths["NativeMcu.bus.b"], "Port$W$8")
        self.assertEqual(len(paths), 7)
        changed = rebuild({}, {"Port.xdl": "new"}, self.graph)
        self.assertEqual(changed, {"Port$W$4", "Port$W$8", "Bus", "NativeMcu"})

    def test_image_ownership(self):
        for image, owner in (("code.hex", "BootRom"), ("data.hex", "ScratchRam")):
            files = {image: "before"}
            self.assertEqual(rebuild(files, {image: "after"}, self.graph), {owner, "NativeMcu"})
            self.assertFalse(rebuild(files, files | {"vectors.jsonl": "new"}, self.graph))

    def test_line_deltas(self):
        before = {"Mcu.xdl": "a\nb\nc", "A.xdl": "x", "Keep.xdl": "k", "code.hex": "a"}
        after = {"Mcu.xdl": "a\nz\nc", "B.xdl": "u\nv", "Keep.xdl": "k", "code.hex": "b"}
        change = diff(before, after)
        self.assertEqual(change["modified"], ["Mcu.xdl"])
        self.assertEqual(change["added"], ["B.xdl"])
        self.assertEqual(change["removed"], ["A.xdl"])
        self.assertEqual((change["deleted"], change["inserted"], change["unchanged"]), (2, 3, 1))
