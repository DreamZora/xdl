"""Review semantic expectations and all four recorded streams without an executable."""
from xumi_tools.coverage import decode, require, table
from ..stage86edges.__main__ import compilers
from ..stage86edits import sha, wire
from ..stage86first import PATCH
from . import PATHS, SUITES

# For failures, check first code, instance, primary file and line, and related file.
FAILURES = {
    "parent_loop": ("E_COMB_LOOP", "Top", 0, 1, 1),
    "child_loop": ("E_COMB_LOOP", "Top.b", 1, 1, 2),
    "both_loop": ("E_COMB_LOOP", "Top", 0, 1, 1),
    "duplicate": ("E_MODULE", None, 2, 2, 3),
    "first_error": ("E_NAME", None, 3, 1, None),
    "conflict": ("E_MODULE", None, 0, 1, 1),
    "conflict_reverse": ("E_MODULE", None, 0, 1, 1),
    "bad_body": ("E_NAME", "Top.b.u", 2, 1, 1),
    "renamed": ("E_MODULE", "Top.b", 0, 1, None),
}
# SHA-256 of concatenated raw replies, including line endings.
STREAMS = {
    "edits": {"hot": "cd178d45725aac883c8e203781ccb869a78bdd0e08e8ada8937c8343e634dd63",
              "cold": "a2a338f3ff7d8db223f1a285c58273e48724af6f7a92ffafec905d17a9fceb2a"},
    "batch": {"hot": "2ac78438fef5034005889d100aed9f27a4c9e652bcca38031ee7ec191e8a05e6",
              "cold": "2aac62bf8e1c5f47e769a274b4f14f84175ee0f65460278b08b6dc4def6d0c58"},
}


def expected(req, name):
    """Compute child-first definition order and the subset reusable after this edit."""
    step = name.split("/")[-1]
    params = req["params"]
    if req["top"] == PATHS[0]:
        params = dict(A=2, B=3) | params
        children = ("Wrap",) if step == "rotate" else ("Leaf", "Wrap")
        order = [f"{child}$P${value}" for value in dict.fromkeys((params["B"], params["A"]))
                 for child in children] + ["Leaf" if step == "rotate" else "Top"]
    else:
        order = ["Leaf"] if req["top"] == PATHS[2] else [f"Leaf$P${params['P']}", "Wrap"]
    reuse = []
    if step in {"reorder", "unreachable", "shift_again", "restore", "negate_again",
                "leaf_1", "wrap_1", "back_1"} or name in {"1/base", "2/base", "3/base"}:
        reuse = order
    elif name in {"4/base", "5/base"}:
        reuse = order[:2]
    elif name in {"4/return", "5/return"}:
        # The old top Leaf[P=9] moves below Wrap with a specialized export name.
        reuse = ["Leaf$P$9"]
    return params, order, reuse


def compare(name, req, hot, cold):
    step = name.split("/")[-1]
    if step in FAILURES:
        require(hot == cold and hot["ok"] is False, f"changed first error {name}")
        code, instance, first, line, second = FAILURES[step]
        d = hot["diagnostic"]
        related = d["secondary"] and d["secondary"]["file"]
        require((d["code"], d["instance"], d["primary"]["file"], d["primary"]["line"], related)
                == (code, instance, PATHS[first], line, PATHS[second] if second is not None else None),
                f"wrong first error {name}")
        return

    params, order, reuse = expected(req, name)
    for frame, cached in ((hot, reuse), (cold, [])):
        rebuilt = [k for k in order if k not in cached]
        require(frame == dict(version=1, ok=True, top=order[-1], artifacts=cold["artifacts"],
                              rebuilt=rebuilt, reused=cached, timing_rebound=bool(rebuilt),
                              plan_reused=False), f"wrong artifacts or reuse {name}")
    artifacts = cold["artifacts"]
    table(artifacts, "signature sv v", "artifacts")
    sig = artifacts["signature"]
    require(sig["module"] == order[-1] and sig["parameters"] == params and sig["source"] == req["top"],
            f"wrong signature {name}")
    line = 2 if step in ("shift", "shift_again") else 1
    for target in ("sv", "v"):
        text = artifacts[target]
        require([s.split("(")[0][7:] for s in text.splitlines() if s.startswith("module ")] == order,
                f"wrong RTL order {name}")
        require(f"// xdl:{req['top']}:{line}:8" in text, f"wrong source line {name}")
        negated = step in ("negate", "negate_again")
        require(text.count("assign q = (!x);") == (2 if negated else 0), f"wrong polarity {name}")


def verify(data):
    table(data, "compilers suites replies", "archive")
    require(data["compilers"] == compilers(PATCH), "wrong compiler")
    require(set(data["suites"]) == set(SUITES), "missing suite")
    replies = data["replies"]
    require(all(sha(raw.encode()) == key for key, raw in replies.items()), "wrong reply fingerprint")
    used = set()
    for suite, schedule in SUITES.items():
        rows = data["suites"][suite]
        for (name, req), row in zip(schedule(), rows, strict=True):
            table(row, "label request hot cold", "row")
            require(row["label"] == name and row["request"] == sha(wire(req)), "wrong order or input")
            pair = (row["hot"], row["cold"])
            require(all(key in replies for key in pair), "missing reply")
            used.update(pair)
            compare(name, req, *(decode(replies[key]) for key in pair))
        for mode, expected_digest in STREAMS[suite].items():
            raw = "".join(replies[row[mode]] for row in rows)
            require(sha(raw.encode()) == expected_digest, f"wrong {suite} {mode} stream")
    require(used == replies.keys(), "unused replies")
