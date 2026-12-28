"""Use the independently retained build and behavior archives, without executing a binary."""
from copy import deepcopy
import unittest

from ..stage75 import recheck
from ..stage76 import fingerprint
from . import HERE, read
from .recover import FAILURE
from .audit import audit


class Receipt(unittest.TestCase):
    def test_wrong_editor_version(self):
        for label in ("rc1", "rc2"):
            data = read(HERE / "results.json")
            data["editor"][label]["source"] = "0" * 64
            with self.assertRaisesRegex(ValueError, f"wrong {label} editor source"):
                audit(data, HERE.parent / "stage83build/rc2")

    def test_contracts(self):
        folder = HERE.parent / "stage83build/rc2"
        data = read(HERE / "results.json")
        tools = audit(data, folder)
        self.assertEqual(len(set(tools.values())), 3)
        timeout = read(HERE / "timeout.json")
        self.assertEqual(timeout["initial"], FAILURE)
        self.assertEqual(set(timeout["suites"]), set(recheck.ALL))
        product = read(recheck.archive("stage46h"))
        product["tools"].update(compiler=tools["compiler"], orc=tools["orc"])
        self.assertEqual(timeout["suites"]["stage46h"], fingerprint(product))
        self.assertEqual(sum(row["checked"] for row in data["points"].values()), 74496)
        for path in (("identity", "orc"), ("cross", "reports", "state"), ("numeric", "stage80extend"),
                     ("migration", "phases", "rollback"), ("library", "stored"),
                     ("mask", "unused", "refused", "default-cold"), ("points", "XNarrow-13")):
            with self.subTest(path=path):
                incomplete = deepcopy(data)
                target = incomplete
                for component in path[:-1]:
                    target = target[component]
                del target[path[-1]]
                with self.assertRaises(ValueError):
                    audit(incomplete, folder)
