"""Remove only the passive Q pads, never the internal register conductors."""
import json
from pathlib import Path
import tomllib

from frames import check
from selection import declaration

PINS = {"clk":"34", "key_n":"50", "led":"23"}
Q = {f"q[{i}]": f"q{i}" for i in range(23)}


def store(name, content):
    with (Path("/out") / name).open("x") as out:
        out.write(content)


def main():
    data = tomllib.loads(Path("/data/device.toml").read_text())
    before = data["sites"]
    taps = [s for s in before if s.get("pad") in Q.values()]
    check(len(taps) == 23 and {s["name"] for s in taps} == set(Q.values()), "observation sites")
    for s in taps:
        wire = s["name"]
        check(s["mode"] == "exit" and s["pins"] == {"p":wire} and s["resources"] == [wire]
              and s["pad"] == wire and not s["writes"], "active pad")
    data["sites"] = [s for s in before if s not in taps]
    data["resources"] = [r for r in data["resources"] if r not in Q.values()]
    data["revision"] = "three-port-1"
    check({s["name"]:s["pad"] for s in data["sites"] if "pad" in s} == PINS, "package pins")
    check(set(Q.values()) <= set(data["wires"]), "internal wires")
    store("device.toml", declaration(data))
    for name in ("base", "all", "restore", "open"):
        board = json.loads(Path("/data", name+".json").read_bytes())
        check(board["pins"] == PINS | Q, "original bindings")
        board["pins"] = PINS
        store(name+".json", json.dumps(board))
        if name == "base":
            store("missing.json", json.dumps(dict(board, pins={"clk":"34", "key_n":"50"})))
    print(json.dumps(dict(pads=PINS, removed=len(taps), sites=len(data["sites"]),
                          wires=len(data["wires"]), switches=len(data["switches"]))))


if __name__ == "__main__":
    main()
