from collections import Counter
from unittest import TestCase

from . import DOCS, audit, check


class Inventory(TestCase):
    def setUp(self):
        self.text = (DOCS / "feedback-83.md").read_text()

    def test_handoffs(self):
        records = audit()
        self.assertEqual(set(records), {f"F{n:02d}" for n in range(1, 54)})
        self.assertEqual(Counter(row["stage"] for row in records.values()),
                         {79: 3, 80: 5, 81: 11, 82: 14, 83: 14, 89: 6})
        for code, boundary in (("F17", "PatchTop.xdl:16:49"), ("F31", "OPT_DFF"),
                               ("F39", "恒零"), ("F49", "未触发"), ("F49", "#0"),
                               ("F51", "私有根"), ("F52", "父进程"), ("F53", "E_RESET")):
            self.assertIn(boundary, records[code]["criterion"])
        self.assertEqual(set(records["F49"]["groups"]), {"mig", "projects"})

    def test_missing_or_reassigned(self):
        row = next(line for line in self.text.splitlines() if line.startswith("| F49 |"))
        for replacement in ("", row+"\n"+row, row.replace("迁移 工程", "工程"),
                            row.replace("迁移 工程", "系统 工程"), row.replace("迁移 工程", "迁移 迁移 工程"),
                            row.replace("调度限定", "修复"), row.rsplit(" | ", 1)[0]+" |  |"):
            with self.subTest(change=replacement), self.assertRaises(ValueError):
                check(self.text.replace(row, replacement))

    def test_rc1_decision_does_not_change(self):
        with self.assertRaisesRegex(ValueError, "historical decision: F01"):
            check(self.text.replace("| F01 | 限定 |", "| F01 | 修复 |"))
