"""Replay both carry paths from a one-byte image, without the compiler's mode table."""
import json
from pathlib import Path

from experiments.stage175.native.verify import require
from experiments.through197.kits.models import PACK, check_bundle, invoke

HERE = Path(__file__).resolve().parent
BOARDS = {"full_sum": "pins.json", "wrapped": "wrapped.json", "increment": "increment.json"}


def replay(image, op):
    word, = image
    wide = op != "wrapped"
    require(word & 0x83 == 3 and word & 0x20, "segment enable, link or reserved bit")
    require(word & 0x50 == (0x50 if wide else 0), "carry output or final switch")
    require(op != "increment" or word & 4 == 0, "unbound second operand")
    vectors = 0
    for a in range(32):
        for b in range(1 if op == "increment" else 32):
            operand = b if word & 4 else 0
            low = (a & 3) + (operand & 3) + ((word >> 3) & 1)
            high = (a >> 2) + (operand >> 2) + (low >> 2)
            q = (low & 3) | ((high & (15 if word & 0x10 else 7)) << 2)
            want = (a + (1 if op == "increment" else b)) % (64 if wide else 32)
            require(q == want, f"{op}({a},{b}): {q} != {want}")
            vectors += 1
    return vectors


def adders(exe):
    data = (HERE / "device.toml").read_bytes()
    _, pack = invoke(exe, {"data/device.toml": data}, "device", "compile", "data", "--out", "out")

    def deliver(model, op, disabled=None, error=None):
        part = PACK if model == pack[PACK] else "device.toml"
        top = op + ".xum"
        pins = (HERE / BOARDS[op]).read_bytes()
        if disabled:
            pins = json.dumps(dict(json.loads(pins), disabled_switches=[disabled])).encode()
        inputs = {"data/" + part: model, top: (HERE / top).read_bytes(), "pins.json": pins}
        result = invoke(exe, inputs, "implement", top, "--device-data", "data", "--pins",
                        "pins.json", "--seed", "1", "--out", "out", error=error)
        if error:
            return result
        report, files = result
        check_bundle(report, files, pins)
        routes = json.loads(files["layout.json"])["routes"]
        hops = sorted(hop for route in routes.values() for hop in route)
        require(hops == ([[16, 0]] if op == "wrapped" else [[16, 0], [18, 0]]), hops)
        return files

    cases = {}
    for op in BOARDS:
        plain = deliver(data, op)
        compiled = deliver(pack[PACK], op)
        for name in ("image.bit", "layout.json", "circuit.json"):
            require(plain[name] == compiled[name], (op, name))
        image = plain["image.bit"]
        cases[op] = dict(image=image.hex(), vectors=replay(image, op))

    rejected = {}
    for switch in ("link", "exit"):
        rejected[switch] = deliver(pack[PACK], "full_sum", switch, "E_IMPLEMENT")
    short = deliver(data, "wrapped", "exit")
    require(short["image.bit"].hex() == cases["wrapped"]["image"], "unused exit")

    # A consistent but incorrect device declaration still produces a valid
    # bundle. Only replay against the fixed physical meaning exposes the bug.
    wrong = data.replace(b"bit=3,value=false", b"bit=3,value=true")
    bad = deliver(wrong, "full_sum")
    try:
        replay(bad["image.bit"], "full_sum")
    except ValueError as error:
        require(str(error) == "full_sum(0,0): 1 != 0", str(error))
        rejected["wrong_initial"] = str(error)
    else:
        raise ValueError("a wrong initial carry passed arithmetic replay")
    restored = deliver(pack[PACK], "full_sum")
    require(restored["image.bit"].hex() == cases["full_sum"]["image"], "carry paths not restored")
    return dict(cases=cases, rejected=rejected)
