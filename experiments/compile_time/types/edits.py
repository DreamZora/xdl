"""Separate schema errors, bit-order faults and edits to an unrelated layout."""
from experiments.stage78lang.replay import require
from experiments.stage96.runner import session
from .specialize import SOURCE, specialize

REORDER = ("upper: uint[5], lower: uint[3]", "lower: uint[3], upper: uint[5]")


def mutations(name):
    if name == "sort":
        swap = ("frame_pair.xdl", *REORDER)
        yield "leaf-order", [swap], ("E_TYPE", "Pair field 1")
        yield "both-orders", [swap, ("Exchange.xdl", *REORDER)], (4, "after", "keys_out", 0xffffffff, 0xbbbb3333)
        yield "tag", [("Exchange.xdl", "ta = ta", "ta = tb")], (4, "after", "tags_out", 0x01234567, 0)
        yield "padding", [("Sort8.xdl", "pad = size_in <= 5", "pad = size_in < 5")], (
            5, "after", "keys_out", 0x000ffc31, 0x000fc310)
    elif name == "stream4":
        yield "enum-name", [("frame_mark.xdl", "Mark", "Kind")], ("E_TYPE", "expected Kind")
        yield "enum-order", [("frame_mark.xdl", "Start, Data", "Data, Start")], ("E_TYPE", "Mark code 0")
        yield "payload", [("stream.xdl", "tb = tb", "tb = ta")], (4, "after", "frame", 63, 55)
        yield "priority", [("stream.xdl", "push ? !take_b", "(req != 0) ? !take_b")], (
            4, "before", "grant", 2, 1)
    elif name == "mixed":
        yield "equal-width", [("mixed.xdl", "a = x", "a = a")], ("E_TYPE", "expected Flags")
        yield "order", [("frame_flags.xdl", "ok: bit, fresh: bit", "fresh: bit, ok: bit")], (
            "E_TYPE", "Flags field 1")


def check_edits(work, exe, name, request):
    cases = list(mutations(name))
    if not cases:
        return {}
    original = dict(request, emit=["netmap", "signature", "sv"])
    requests = [original]
    for label, edits, _ in cases:
        overlays = {}
        for file, old, new in edits:
            source = (work / file).read_text()
            require(old in source, label)
            overlays[str(work / file)] = source.replace(old, new)
        requests.extend([dict(original, overlays=overlays), original])
    first, *outputs = session(work, exe, requests)
    require(first["ok"], name)
    report = {}
    for i, (label, _, expected) in enumerate(cases):
        failure, recovery = outputs[2*i:2*i+2]
        require(not failure["ok"], label)
        d = failure["diagnostic"]
        require(recovery["ok"] and recovery["trace"] == first["trace"] and
                recovery["artifacts"] == first["artifacts"], label)
        if d["code"] == "E_TYPE":
            require(expected[0] == "E_TYPE" and expected[1] in d["message"], (label, d))
        else:
            require(d["code"] == "E_MISMATCH", (label, d))
            got = tuple(d["event"][k] for k in ("index", "phase", "signal", "expected", "actual"))
            require(got == expected, (label, got, expected))
        report[label] = d
    return report


def propagation(work, exe, request):
    template = SOURCE.read_text()
    revised = template.replace("upper: uint[5]", "upper: uint[6]")
    results = {}
    for key, prune in (("all", False), ("selected", True)):
        def packet(text):
            edits = {str(work / filename): specialize(text, kind, prune=prune)
                     for filename, kind in zip(request["libs"], ("Mark", "Flags"), strict=True)}
            return dict(request, overlays=edits, emit=["v", "sv", "rtlil", "gates", "signature"])
        cold, edit, undo = session(work, exe, [packet(template), packet(revised), packet(template)])
        for test in (edit, undo):
            require(test["ok"] and test["trace"] == cold["trace"] and
                    test["artifacts"] == cold["artifacts"], key)
            require(test["plan_reused"] == prune and len(test["rebuilt"]) == (0 if prune else 3), key)
        results[key] = {n: edit[n] for n in ("rebuilt", "reused", "plan_reused")}
    return results
