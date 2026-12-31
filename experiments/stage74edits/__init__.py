"""The pinned V1 feedback workload. Nothing is inferred from the compiler under test."""
from hashlib import sha256
import json
from pathlib import Path

from xumi_tools.coverage import require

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
    from ..holdout import recorded

    source = recorded(ROOT/"examples/counter/next.xdl")
    budget = recorded(HERE/"budget.xdlt")
    image = b"1\n2\n3\n"
    files = {"Probe.xdl": recorded(HERE/"Probe.xdl"), "Counter.xdl": source,
             "Table.xdl": recorded(ROOT/"experiments/stage31editor/fixture/table/Table.xdl"),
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
    counter = f"Counter$W${width}"
    pins = [("Probe.timer", counter), ("Probe.lookup", "Table")]
    require([(b["instance"], b["definition"]) for b in report["clock_bindings"]] == pins
            and all(b["port"] == b["root_port"] == "clk" for b in report["clock_bindings"]),
            "stale clock bindings")
    budgets = {row["port"]: row for row in report["io_budgets"]}
    limits = {"rst": (1, "1/10", "1/5"), "addr": (2, "1/10", "3/10"), "run": (1, "1/10", "3/10"),
              "count": (width, "0", "2" if step == "budget" else "1"), "data": (4, "0", "1")}
    require(report["parameters"] == dict(W=width) and report["sta"] == "not_run"
            and not report["unconstrained_io"] and not report["unconstrained_clocks"]
            and [(c["port"], c["period_ns"]) for c in report["clocks"]] == [("clk", "10")]
            and len(report["io_budgets"]) == len(limits)
            and {p: (b["width"], b["min_ns"], b["max_ns"]) for p, b in budgets.items()} == limits
            and all(b["clock"] == "clk" and b["edge"] == "rising" for b in budgets.values())
            and budgets["rst"]["active_high"] is True and budgets["rst"]["register_bits"] == width,
            "stale timing")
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
