"""Compare real package cache entries against uncached, locked rebuilds."""
from copy import deepcopy
from time import monotonic_ns

from xumi_tools.project import build, digest, encoded, ProjectError
from ..stage30c.measure import load
from . import configure, expression, require

ALL = ["@root", "left", "right"]
LEFT = ["@root", "left"]


def edit_transform(work, mode):
    """Insert a redundant zero XOR at every implementation of the transform."""
    if mode == "inline":
        sites = {expression(arg, w): arg for arg, w in [("x", 8), ("slice(x, 4, 0)", 5)]}
        targets = ["left/Left.xum", "right/Right.xum"]
    elif mode == "std":
        sites = {"binary ^ slice(cat(z, binary), W, 1)": "binary"}
        targets = ["std/XBinaryToGray.xum"]
    else:
        leaf = "codec" if mode == "user" else "alt"
        sites = {"gray.gray": "x"}
        targets = [leaf+"/Encoder.xum"]
    saved, changes = {}, 0
    for target in targets:
        original = body = saved[target] = (work/target).read_text()
        for text, arg in sites.items():
            body = body.replace(text, text+f" ^ ({arg} & 0)")
        changes += sum(a != b for a, b in zip(original.splitlines(), body.splitlines(), strict=True))
        (work/target).write_text(body)
    require(changes == (6 if mode == "inline" else 1), changes)
    return saved, changes


def content(result):
    report = deepcopy(result.report)
    for item in report["units"].values():
        del item["state"]
    return report


def apply_edits(work, compiler, mode, timings):
    manifest = work/"xumi.toml"
    lock, cache, cases = work/"xumi.lock", work/"cache", {}

    def compare(label, expected, *, update=False):
        start = monotonic_ns()
        hot = build(manifest, compiler, cache=cache, write_lock=update, locked=not update)
        split = monotonic_ns()
        fresh = build(manifest, compiler, locked=True)
        timings[label] = dict(cached=split-start, fresh=monotonic_ns()-split)
        require(content(hot) == content(fresh) and hot.artifacts == fresh.artifacts, label)
        units = hot.report["units"]
        require(sorted(units) == ALL and all(u["state"] in {"rebuilt", "reused"}
                                            for u in units.values()), "unit status")
        rebuilt = sorted(k for k, v in units.items() if v["state"] == "rebuilt")
        require(rebuilt == expected, (label, rebuilt))
        root = units["@root"]
        cases[label] = dict(rebuilt=rebuilt, lock=digest(lock), ir=root["sha256"]["ir"],
                            stream=root["traces"]["stream"]["sha256"])
        return hot

    def snapshot():
        return digest(lock), {p: digest(p) for p in cache.rglob("*") if p.is_file()}

    def failure(label, code, fragment, *, update=False):
        before = snapshot()
        for directory in (cache, None):
            try:
                build(manifest, compiler, cache=directory, write_lock=update, locked=not update)
            except ProjectError as error:
                require(error.code == code and fragment in str(error), (label, error.code, error))
            else:
                raise ValueError(f"unexpected success {label}")
            require(snapshot() == before, f"{label} changed cache or lock")
        cases[label] = {"code": code, "contains": fragment}

    def restore(label):
        restored = compare(label, [], update=True)
        require(content(restored) == content(baseline) and digest(lock) == original, label)

    baseline = compare("prime", ALL, update=True)
    original = digest(lock)
    compare("hit", [])
    left = work/"left/Left.xum"
    source = left.read_text()
    alias = "QA" if mode == "inline" else "A"
    left.write_text(source.replace(f"as {alias}\n", "as Flip\n").replace(f"= {alias}.", "= Flip."))
    failure("stale_alias", "E_LOCK", "left")
    changed = compare("alias", LEFT, update=True)
    require(any(b["local"] == "Flip" for b in changed.report["bindings"]), "new alias missing")
    require(cases["alias"]["stream"] == cases["prime"]["stream"], "alias changed results")
    left.write_text(source)
    restore("undo_alias")
    saved, count = edit_transform(work, mode)
    failure("stale_leaf", "E_LOCK", next(iter(saved)))
    compare("edit_leaf", ALL, update=True)
    cases["edit_leaf"].update(files=list(saved), changed_lines=count)
    require(cases["edit_leaf"]["stream"] == cases["prime"]["stream"], "equivalent body")
    require(cases["edit_leaf"]["ir"] != cases["prime"]["ir"], "IR unchanged")
    for name, body in saved.items():
        (work/name).write_text(body)
    restore("undo_leaf")
    if mode != "user":
        return baseline, cases

    # Forge valid JSON, not a parse failure. Try it against a populated cache.
    saved, bad = lock.read_bytes(), load(lock)
    bad["packages"]["left"]["sha256"]["codec/Encoder.xum"] = "0"*64
    lock.write_bytes(encoded(bad))
    failure("tamper", "E_LOCK", "codec/Encoder.xum")
    lock.write_bytes(saved)
    compare("undo_tamper", [])

    path = work/"left/xumi.toml"
    path.write_text(path.read_text().replace("../codec/", "../alt/"))
    failure("split", "E_LIBRARY", "conflicting library acme.codec")
    trace = work/"rows.jsonl"
    previous = trace.read_bytes()
    configure(work, "swap")
    trace.write_bytes(previous)
    failure("old_lock", "E_LOCK", "left")
    failure("wrong_reference", "E_MISMATCH", "sample 1 phase=after signal=codes expected=32896 actual=32639",
            update=True)
    configure(work, "swap")
    compare("swap", ALL, update=True)
    configure(work, "user")
    restore("return")
    return baseline, cases
