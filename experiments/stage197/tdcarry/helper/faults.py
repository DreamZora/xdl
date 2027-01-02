"""Explain two identical rejections without inferring the missing sink from stderr."""
import json
from pathlib import Path
import tomllib

from frames import check


def reached(table, board):
    disabled = set(board["disabled_switches"])
    wires = {"q0"}
    while True:
        new = {s["to"] for s in table["switches"]
               if s["name"] not in disabled and s["from"] in wires}
        if new <= wires:
            break
        wires.update(new)
    return {"CI":"x3y1_b4" in wires, "D1":"x3y2_d1" in wires}


def main():
    table = tomllib.loads(Path("/data/device.toml").read_text())
    base = json.loads(Path("/data/base.json").read_bytes())
    check(all(reached(table, base).values()), "original disconnected")
    states = {}
    diagnostics = {}
    for name in ("no_seed", "no_helper", "busy", "opposed"):
        detail = Path("/", name+".log").read_text()
        check(detail.startswith("E_IMPLEMENT:"), "wrong error")
        diagnostics[name] = detail
        if name.startswith("no_"):
            pins = json.loads(Path("/data", name+".json").read_bytes())
            check(dict(pins, disabled_switches=base["disabled_switches"]) == base, "changed inputs")
            check(set(base["disabled_switches"]) < set(pins["disabled_switches"]), "re-enabled clock")
            states[name] = reached(table, pins)
            check(states[name] == dict(CI=name!="no_seed", D1=name!="no_helper"), "wrong disconnection")
    check("occupied by segment0" in diagnostics["busy"], "missing contention")
    check("helper conflicts with segment0 at configuration bit" in diagnostics["opposed"],
          "missing overlapping write")
    print(json.dumps(dict(reachable=states, ownership="occupied", configuration="conflict",
                          same_diagnostic=diagnostics["no_seed"]==diagnostics["no_helper"]), indent=2))


if __name__ == "__main__":
    main()
