"""Keep the same two physical branches while removing passive pad taps."""
import json
from pathlib import Path
import tomllib

from frames import check
from prepare import main, PINS, Q, store
from selection import declaration


def faults():
    data = tomllib.loads(Path("/out/device.toml").read_text())
    mode = data["modes"]["segment0"]
    first, = [s for s in data["sites"] if s["name"] == "segment0"]
    aux, = [s for s in data["sites"] if s["name"] == "helper"]
    check(mode["carry_in"] == "data0" and mode["a"] == ["data1", "data2"] and
          mode["sum"] == ["sum1", "sum2"] and "sum0" not in first["pins"], "first stage")
    check(first["resources"] == ["segment0"] and aux["resources"] == ["helper"], "owner")
    first["resources"].append("helper")
    store("busy.toml", declaration(data))
    first["resources"].remove("helper")
    conflict = aux["writes"][0]
    first["writes"].append(dict(bit=conflict["bit"], value=not conflict["value"]))
    store("opposed.toml", declaration(data))
    for label in ("no_seed", "no_helper"):
        board = json.loads(Path("/data", label+".json").read_bytes())
        check(board["pins"] == PINS | Q, "observation pin inventory")
        store(label+".json", json.dumps(dict(board, pins=PINS)))


if __name__ == "__main__":
    main()
    faults()
