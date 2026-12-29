"""Review the captured development build and report each performance decision separately."""
import json

from ..stage83legacy import read
from . import HERE, edits, profiles, projects
from .build import FINAL
from .delivery import review as delivery
from .hardware import production as hardware
from .projects import mappings
from .replay import report as replay


def playback(arm):
    positions = [case for cases in arm["windows"].values() for case in cases.values()]
    savings = [-case[step]["wall"]["delta_pct"] for case in positions for step in ("long", "again")]
    return {
        **arm["decision"],
        "startup_risks": arm["startup"]["risks"],
        "processes": arm["processes"],
        "requests": arm["timed_requests"],
        "long_savings_pct": [min(savings), max(savings)],
        "worst_p95_change_pct": max(s["tail"]["change_pct"] for case in positions for s in case.values()),
    }


def deliveries():
    root = delivery.HERE / "production"
    outputs = delivery.inspect(root)
    archive = read(root / "summary.json.gz")
    for mode, path in archive["paths"].items():
        if path["selected"] is None:
            continue
        group = path["groups"][path["selected"] - 1]
        elapsed = [case["delivery"]["wall"]["ratio"]
                   for window in group["original"]["windows"] for case in window["results"].values()]
        outputs[mode]["delivery_savings_pct"] = [100 * (1 - max(elapsed)), 100 * (1 - min(elapsed))]
    return outputs


def review():
    build = read(FINAL)
    profiles.validate(read(HERE / "profiles.json.gz"))
    circuits = hardware.review()
    project = projects.review(read(projects.FINAL), production=True)
    session = project["session"]
    sharing = mappings.review(read(mappings.FINAL), production=True)
    edit = edits.review(read(HERE / "production-edits.json.gz"), production=True)
    replay_result = replay.report(production=True)
    return {
        "commit": build["commit"],
        "programs": build["programs"],
        "hardware": circuits,
        "projects": {
            "serial_replays": project["joint"]["hardware"],
            "long_session_requests": session["requests"],
            "shared_file_flags": len(session["paired"]["risks"]),
            "isolated_file_flags": len(session["isolated"]["risks"]),
            "shared_executable_kib": sharing["alone"]["private"] - sharing["same"]["private"],
            "dense_peak_flags": project["dense"]["risks"],
        },
        "edits": {
            "passed": edit["edit_pass"],
            "n4b_first_error_no_regression": edit["n4b_within_noise"],
            "savings_pct": [min(row["min_pct"] for row in edit["edits"]),
                            max(row["max_pct"] for row in edit["edits"])],
        },
        "replay": {
            "passed": replay_result["passed"],
            "bindings": replay_result["bindings"]["risks"],
            "modes": {mode: playback(arm) for mode, arm in replay_result["arms"].items()},
        },
        "delivery": deliveries(),
    }


if __name__ == "__main__":
    print(json.dumps(review(), indent=2, ensure_ascii=False))
