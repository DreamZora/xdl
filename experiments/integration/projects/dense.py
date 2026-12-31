"""Run the dense edits and budget faults on two uninstrumented release programs."""
from pathlib import Path
import signal
from tempfile import TemporaryDirectory

from xumi_tools.coverage import require, table
from xumi_tools.project import digest
from ...stage74edits.measure import timeout
from ...stage83legacy import read
from ...stage86bounded import budget
from ...stage86edits import RC2
from ...stage86first import HERE as FIRST
from ...stage86reuse import fanout
from ...stage86scoped import continuous


def collect(rc2: Path, candidate: Path) -> dict:
    rc2, candidate = rc2.resolve(strict=True), candidate.resolve(strict=True)
    programs = dict(rc2=digest(rc2), candidate=digest(candidate))
    require(programs["rc2"] == RC2 and programs["candidate"] != RC2, "wrong dense programs")
    data = dict(fanout=fanout.collect(rc2, candidate), continuous=continuous.collect(rc2, candidate))
    cases = {}
    previous = signal.signal(signal.SIGALRM, timeout)
    try:
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for width in budget.WIDTHS:
                tops, inputs = budget.sources(folder, width)
                reference = budget.replay(folder, rc2, tops)
                rows = budget.replay(folder, candidate, tops)
                require(rows == reference, ("budget reply differs", width))
                cases[str(width)] = dict(inputs=inputs, replies={k: v["raw"] for k, v in rows.items()})
    finally:
        signal.signal(signal.SIGALRM, previous)
    require(programs == dict(rc2=digest(rc2), candidate=digest(candidate)), "changed dense programs")
    return dict(data, budget=dict(programs=programs, cases=cases))


def verify(data: dict, candidate_digest: str) -> dict:
    table(data, "fanout continuous budget", "dense replays")
    frozen = read(FIRST / "checks.json.gz")
    peaks, risks = {}, []
    for key, suite in (("fanout", fanout), ("continuous", continuous)):
        for name, stats in suite.verify(data[key], candidate_digest).items():
            case = data[key]["cases"][str(name)]
            original = frozen["regular"][key]["cases"][str(name)]
            require(case["replies"] == original["replies"], ("changed dense reply", key, name))
            label = f"fanout/{name}" if key == "fanout" else name
            peaks[label] = stats["peak"]
            if stats["risk"]:
                risks.append(label)

    # Compare inputs and complete wire replies. The archived probe markers
    # describe the old build only and are deliberately absent from this run.
    expected = {width: dict(inputs=case["inputs"],
                            replies={k: v["raw"] for k, v in case["rows"].items()})
                for width, case in frozen["eviction"].items()}
    require(candidate_digest != RC2 and data["budget"] == dict(
        programs=dict(rc2=RC2, candidate=candidate_digest), cases=expected), "wrong budget replay")
    return dict(peak_kib=peaks, risks=sorted(risks),
                budget_steps=sum(len(c["replies"]) for c in expected.values()))
