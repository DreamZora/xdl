"""Check first-error regressions independently from successful edits."""
import json

from xumi_tools.coverage import require
from ..stage86reuse.__main__ import verify as paired
from . import HERE, PATCH


def decision(result):
    windows = result["windows"]
    require([w["host"]["cpu"] for w in windows] == [10, 12], "missing independent windows")
    require(0 <= windows[0]["host"]["load_start"][0] < 12, "wrong starting load")
    observations = []
    for w in windows:
        for name in ("r6c", "n4b"):
            error = w["systems"][name]["steps"]["error"]
            checks = {}
            for field in ("wall", "cpu"):
                metric = error[field]
                require(metric["status"] in ("faster", "slower", "unproven", "uncertain"),
                        "unresolved first error")
                checks[field] = dict(ratio=metric["ratio"], noise=metric["noise"],
                                     within_noise=metric["ratio"] <= metric["noise"] <= 1.1)
            observations.append(dict(cpu=w["host"]["cpu"], system=name, checks=checks))
    return dict(edit_pass=result["passed"], errors=observations, n4b_within_noise=all(
        metric["within_noise"] for row in observations if row["system"] == "n4b"
        for metric in row["checks"].values()))


if __name__ == "__main__":
    print(json.dumps(decision(paired(HERE / "results", patch=PATCH)), indent=2))
