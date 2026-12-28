"""A consistent pair of old editor windows must not pass as the deployed revision."""
import unittest

from ..stage90resident import HERE as PREVIOUS
from ..stage90reuse import digest
from ..stage90reuse.review import read
from . import HERE, load, resident, review


class Windows(unittest.TestCase):
    def test_archived_pair(self):
        self.assertEqual([digest(HERE / "resident" / f"window{i}.json.gz") for i in (1, 2)],
                         ["a7e84b77d192a2f9cba3b4a20c0dce6f21d99c218bc5b97ccc80c87da328e73b",
                          "0db97f01ea3937a0560de95268d70089ff4f00d95a9e31280ab6460f090be215"])
        result = review(HERE)
        self.assertEqual(result["historical_memory"]["plain"]["server"]["first_growth"], 2228)
        paired = result["resident"]
        self.assertEqual(paired["stops"], [])
        self.assertEqual(paired["repeated_memory_risk"], dict(A=[], R=[], P=[]))
        self.assertEqual([w["memory"]["extra_kib"] for w in paired["windows"]], [4582, 4646])

    def test_runtime_changed_between_probes_and_windows(self):
        plain = load(HERE / "memory", ["plain"])["plain"]
        plain["python"] += "-changed"
        with self.assertRaisesRegex(ValueError, "runtime"):
            resident(read(HERE / "resident"), plain)

    def test_previous_pair(self):
        plain = load(HERE / "memory", ["plain"])["plain"]
        with self.assertRaisesRegex(ValueError, "window sources"):
            resident(read(PREVIOUS / "rc2"), plain)
