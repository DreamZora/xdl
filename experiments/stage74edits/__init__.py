"""The pinned V1 feedback workload. Nothing is inferred from the compiler under test."""
from hashlib import sha256
import json
from pathlib import Path

from xdl_tools.coverage import require

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
VERSIONS = ("reference", "candidate")
STEPS = ("width", "width_back", "image", "image_back", "budget", "budget_back",
         "leaf", "leaf_back", "error", "repair")
FORMAL = 101


def wire(obj):
    return (json.dumps(obj, sort_keys=True, separators=(",", ":"))+"\n").encode()


def sha(data):
    return sha256(data).hexdigest()


def fixture():
    request = dict(version=1, top="Probe.xdl", libs=["Counter.xdl", "Table.xdl"],
                   timing=["budget.xdlt"], images=dict(DATA="data.hex"), emit=["timing"],
                   sim="sample.jsonl", params=dict(W=8))
    source = (ROOT/"examples/counter/next.xdl").read_bytes()
    budget = (HERE/"budget.xdlt").read_bytes()
    image = b"1\n2\n3\n"
    files = {"Probe.xdl": (HERE/"Probe.xdl").read_bytes(), "Counter.xdl": source,
             "Table.xdl": (ROOT/"experiments/stage31editor/fixture/table/Table.xdl").read_bytes(),
             "budget.xdlt": budget, "data.hex": image,
             "sample.jsonl": wire(dict(inputs=dict(rst=1, run=1, addr=1)))}
    edits = {
        "image": ("data.hex", b"1\nB\n3\n"), "image_back": ("data.hex", image),
        "budget": ("budget.xdlt", budget.replace(b"output count relative rising(clk) min 0ns max 1ns",
                                                b"output count relative rising(clk) min 0ns max 2ns")),
        "budget_back": ("budget.xdlt", budget),
        "leaf": ("Counter.xdl", source.replace(b"[W] = 0", b"[W] = 1")),
        "leaf_back": ("Counter.xdl", source),
        "error": ("Counter.xdl", source.replace(b"enable ?", b"unknown ?")),
        "repair": ("Counter.xdl", source),
    }
    for name in ("image", "budget", "leaf", "error"):
        file, replacement = edits[name]
        require(replacement != files[file], f"missing edit: {name}")
    requests = {name: wire(dict(request, params=dict(W=9)) if name == "width" else request)
                for name in ("first", "initial", *STEPS)}
    return files, edits, requests


def inputs():
    files, edits, requests = fixture()
    return dict(files={k: sha(v) for k, v in files.items()},
                edits={k: [p, sha(v)] for k, (p, v) in edits.items()},
                requests={k: sha(v) for k, v in requests.items()})


def schedule(rounds):
    """A single continuous hot stream per build. Interleave both builds and both modes."""
    yield from ((0, "initial", v, "hot") for v in VERSIONS)
    for i in range(rounds):
        for j, step in enumerate(("first", *STEPS)):
            versions = VERSIONS[::-1] if (i+j) % 2 else VERSIONS
            modes = ("fresh",) if not j else ("fresh", "hot")
            if (i//2+j) % 2:
                modes = modes[::-1]
            for mode in modes:
                for version in versions:
                    yield i+1, step, version, mode


def validate(raw, step, mode):
    """Independent one-sample check and exact invalidation contract."""
    require(raw.endswith(b"\n") and raw.count(b"\n") == 1, "missing or split response")
    reply = json.loads(raw)
    require(reply["version"] == 1, "wrong protocol")
    if step == "error":
        d = reply["diagnostic"]
        require(set(reply) == {"ok", "version", "diagnostic"} and reply["ok"] is False
                and d["code"] == "E_NAME" and "unknown" in d["message"]
                and d["params"] == dict(W=8) and d["instance"] == "Probe.timer"
                and d["primary"] == dict(file="Counter.xdl", line=7, column=35, end_column=42)
                and d["secondary"] == dict(file="Probe.xdl", line=6, column=14, end_column=19),
                "wrong leaf diagnostic")
        return reply
    width = 9 if step == "width" else 8
    after = dict(count=int(step == "leaf"), data=11 if step == "image" else 2)
    expected = [dict(before=None, after=after, sample=1),
                dict(checked=0, engine="interpreter", samples=1, status="ok")]
    require(reply["ok"] is True and reply["top"] == "Probe" and reply["trace"] == expected
            and all(type(x) is int for x in reply["trace"][0]["after"].values()), "stale sample")
    report = reply["artifacts"]["timing"]
    budgets = {row["port"]: row for row in report["io_budgets"]}
    require(report["parameters"] == dict(W=width) and report["sta"] == "not_run"
            and not report["unconstrained_io"] and not report["unconstrained_clocks"]
            and report["clocks"][0]["period_ns"] == "10" and len(report["clocks"]) == 1
            and budgets.keys() == {"rst", "count", "data", "addr", "run"}
            and budgets["rst"]["register_bits"] == budgets["count"]["width"] == width
            and budgets["count"]["max_ns"] == ("2" if step == "budget" else "1"), "stale timing")
    counter = f"Counter$W${width}"
    all_defs = [counter, "Table", "Probe"]
    if mode == "fresh" or step == "initial":
        built = all_defs
    elif step.startswith(("width", "leaf")):
        built = [counter, "Probe"]
    elif step.startswith("image"):
        built = ["Table", "Probe"]
    else:
        built = []
    require(reply["rebuilt"] == built and reply["reused"] == [d for d in all_defs if d not in built]
            and reply["timing_rebound"] is (mode == "fresh" or step != "repair")
            and reply["plan_reused"] is (not built), f"wrong invalidation at {step}/{mode}")
    return reply
