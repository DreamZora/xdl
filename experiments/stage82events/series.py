"""Replay all windows in chronological groups. Stop solely on eligibility."""
import json

from ..stage74.report import require
from ..stage78perf import choose
from ..stage79events import read
from . import HERE
from .inputs import LENGTHS
from .report import report
from .screen import inspect


def series():
    folders = [HERE, *sorted(p for p in HERE.glob("group*") if p.is_dir())]
    require(len(folders) <= 4, "group limit")
    selected = None
    ref = read(HERE/"1.json.gz")
    uncertain = dict.fromkeys(LENGTHS, "uncertain")
    groups = []
    for i, folder in enumerate(folders, 1):
        require(selected is None, "trial after an eligible pair")
        require(i == 1 or folder.name == f"group{i}", "missing group")
        if i > 1:
            ready = json.loads((folder/"ready.json").read_bytes())
            peak = max(s["load1"] for w in ready["windows"] for s in w["samples"])
            require(not choose(ready)["reasons"] and peak < 5.5, "no quiet launch interval")
        if i == 4:
            quiet = json.loads((folder/"quiet.json").read_bytes())
            choice = choose(quiet)
            peak = max(s["load1"] for w in quiet["windows"] for s in w["samples"])
            require(not choice["reasons"] and peak < 3 and choice["worst_busy"] < .04,
                    "missing fourth-group quiet interval")
        info = inspect(folder)
        require(info == json.loads((folder/"environment.json").read_bytes()), "changed eligibility")
        trial = read(folder/"1.json.gz")
        require(trial["builds"] == ref["builds"] and trial["cases"] == ref["cases"], "changed trial")
        stats = report(folder)
        require(stats == json.loads((folder/"summary.json").read_bytes()), "changed summary")
        if info["eligible"]:
            selected = i
        else:
            require(stats["verdict"] == uncertain, "ineligible trial scored")
        groups.append(dict(group=i, eligibility=info, verdict=stats["verdict"]))
    return dict(groups=groups, selected=selected, verdict=groups[-1]["verdict"])


if __name__ == "__main__":
    print(json.dumps(series(), indent=2, sort_keys=True))
