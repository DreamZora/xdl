"""Separate type identity, external layout contracts and selected dependencies."""
from experiments.stage78lang.replay import require
from experiments.stage96.runner import session


def exercise(work, exe, req, cases):
    changes = [dict(req, overlays={str(work / path): text for path, text in files.items()})
               for _, files, _ in cases]
    requests = [req]
    for change in changes:
        requests.extend([change, req])
    baseline, *actual = session(work, exe, requests)
    require(baseline["ok"], baseline.get("diagnostic"))
    report = {}
    for index, (label, _, expectation) in enumerate(cases):
        changed, undo = actual[2*index:2*index+2]
        cold, = session(work, exe, [changes[index]])
        for a, b in ((changed, cold), (undo, baseline)):
            for key in ("ok", "diagnostic", "trace", "artifacts"):
                require(a.get(key) == b.get(key), (label, key))
        if isinstance(expectation, set):
            require(changed["ok"] and changed["trace"] == baseline["trace"], label)
            require(set(changed["rebuilt"]) == expectation, (label, changed["rebuilt"]))
            require(set(undo["rebuilt"]) == expectation, (label, undo["rebuilt"]))
            if not expectation:
                require(changed["artifacts"] == baseline["artifacts"] and changed["plan_reused"], label)
            report[label] = {key: changed[key] for key in ("rebuilt", "reused", "plan_reused")}
        else:
            require(not changed["ok"], label)
            d = changed["diagnostic"]
            if isinstance(expectation, str):
                require(d["code"] == "E_TYPE" and expectation in d["message"], (label, d))
                require(d["primary"]["line"] > 0 and d["secondary"]["line"] > 0, d)
            else:
                require(d["code"] == "E_MISMATCH", (label, d))
                event = d["event"]
                values = tuple(event[k] for k in ("index", "phase", "signal", "expected", "actual"))
                require(values == expectation, (label, values))
            report[label] = d
    return report


def edits(files, source, method):
    def modify(leaf, a, b):
        return (source(leaf, (a, b)) if method == "bound"
                else files[leaf + ".xum"].replace(a, b))

    if "sensor.xum" in files:
        a, b = ("value: uint[3], alarm: bit", "alarm: bit, value: uint[3]")
        leaf = {"choose_sample.xum": modify("choose_sample", a, b)}
        yield "one_order", leaf, "Sample field 1"
        yield "both_orders", {**leaf, "sensor.xum": files["sensor.xum"].replace(a, b)}, (4, "after", "reading", 0, 1)
        yield "width_one_side", {"choose_sample.xum": modify("choose_sample", "uint[3]", "uint[4]")}, "Sample"
    elif "dispatch.xum" in files:
        a, b = ("Hold, Arm, Run", "Hold, Run, Arm")
        leaf = {"buffer_opcode.xum": modify("buffer_opcode", a, b)}
        yield "one_code", leaf, "Opcode code 1"
        yield "both_codes", {**leaf, "dispatch.xum": files["dispatch.xum"].replace(a, b)}, (33, "before", "run_a", 0, 1)
        main = files["dispatch.xum"]
        changed = main.replace("data_in = cmd_a", "data_in = cmd_b")
        yield "same_type", {"dispatch.xum": changed}, (18, "after", "code_a", 0, 3)
    else:
        main = files["mixed.xum"]
        for wrong in ("ta", "ix"):
            changed = main.replace("data_in = co.chosen", f"data_in = {wrong}.chosen")
            yield "wrong_" + wrong, {"mixed.xum": changed}, "Opcode"
        raw = main.replace("data_in = ix.chosen", "data_in = pack(co.chosen)")
        yield "erased", {"mixed.xum": raw}, (11, "after", "num", 2, 3)
        active = {"mixed.xum": main.replace("Arm", "Set")}
        active.update({f + ".xum": modify(f, "Arm", "Set") for f in ("choose_opcode", "buffer_opcode")})
        yield "edit_selected", active, {"mixed", "choose_opcode", "buffer_opcode"}
        passive = {name: modify(name[:-4], "uint[3]", "uint[5]") for name in files if name != "mixed.xum"}
        yield "edit_unused", passive, set()
