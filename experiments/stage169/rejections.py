"""Challenge independent chain edits in the same isolation as the frame matrix."""
import json

from experiments.stage78lang.replay import call, require
from experiments.stage92.mask.clients import edit


def audit(app, box, libs):
    rejected = {}
    for key, path, before, after, why in (
        ("swap", "lanes", "src.data[0]", "src.data[1]", "frame_path.spill_0.src.data"),
        ("ready", "lanes", "pick.src.ready, 0", "pick.src.ready, 1", "frame_path.spill_0.dst.ready"),
        ("cycle", "direct", "dst.ready = dst.ready", "dst.ready = bit_at(pick.src.ready, 0)",
         "E_COMB_LOOP: combinational loop (reads from) -> frame_path.pick.src_ready"),
        ("bypass", "cross", "drive dst.valid = mail.dst.valid", "drive dst.valid = pick.dst.valid",
         "E_CDC: pick.dst.valid belongs to tx, accessed from rx"),
    ):
        source = (app / "generated" / (path + ".xum")).read_text()
        temporary = app / "edited.xum"
        cmd = [*box, "wiring", "check", path + ".json", temporary.name, *libs]
        if key in ("swap", "ready"):
            # Exchange both wires: one copy of each source remains present.
            changed = edit(source, before, "__exchange__")
            changed = edit(edit(changed, after, before), "__exchange__", after)
        else:
            changed = edit(source, before, after)
        temporary.write_text(changed)
        msg = call(app, *cmd, fails=True)
        require("E_WIRING" in msg and why in msg and "edited.xum:" in msg, msg)
        temporary.write_text(source)
        call(app, *cmd)
        rejected[key] = why
    for key, limit, why in (
        ("stage", 19, "frame_path.spill.src -> frame_path.spill.dst: 20 state bits exceed budget 19"),
        ("total", 22, "frame_path.src -> frame_path.dst: no matching chain: 23 state bits exceed budget 22"),
    ):
        spec = json.loads((app / "lanes.json").read_text())
        target = spec["chain"] if key == "total" else spec["chain"]["steps"][0]
        target["max_state"] = limit
        (app / "budget.json").write_text(json.dumps(spec))
        for action in (["plan", "budget.json"], ["emit", "budget.json", "chain"]):
            msg = call(app, *box, "wiring", *action, *libs, fails=True)
            require("E_WIRING" in msg and why in msg, msg)
        rejected[key] = why
    # Do not allow a rejected plan to replace the explicitly selected topology.
    got = call(app, *box, "wiring", "emit", "lanes.json", "chain", *libs)
    require(got == (app / "generated/lanes.xum").read_text(), "stale chain after budget recovery")
    return rejected
