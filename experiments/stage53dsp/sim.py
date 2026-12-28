"""Replay Product's mapped cells against a separate one-edge integer model."""
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess


HERE = Path(__file__).resolve().parent
BENCH = HERE/"bench.sv"
PAIRS = 65536


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def stimulus():
    # pulse, reset sampled on the rising edge, a, b. The short reset crosses
    # only a falling edge while both the visible and pending results are nonzero.
    yield 0, 1, 0xe7, 0xab
    yield 0, 0, 0xfd, 0xda
    yield 1, 0, 0x80, 0x7f
    yield 0, 0, 3, 5
    yield 0, 1, 0xee, 0x91
    for a in range(256):
        for b in range(256):
            yield 0, 0, a, b
    yield 0, 0, 0, 0  # expose the last product
    yield 0, 0, 0, 0  # confirm the drain


def vectors(signed):
    def integer(x):
        return x - 256 if signed and x >= 128 else x

    output, pending = 0, 0
    for pulse, rst, a, b in stimulus():
        prior = output
        output = 0 if rst else pending
        pending = 0 if rst else (integer(a) * integer(b)) % 65536
        yield f"{2*pulse+rst:x}{a:02x}{b:02x}{prior:04x}{output:04x}\n"


def dsp(cells):
    block, = (c for c in cells.values() if c["type"] == "SB_MAC16")
    return block


def mutate(cells, fault):
    """Change actual JSON pins/parameters. No change to the model or expected data."""
    cells = deepcopy(cells)
    block = dsp(cells)
    if fault == "swap_a":
        a = block["connections"]["A"]
        a[0], a[1] = a[1], a[0]
    elif fault == "drop_high":
        bit = block["connections"]["O"][15]
        sink, = (c for c in cells.values() if c["connections"].get("D") == [bit])
        sink["connections"]["D"] = ["0"]
    elif fault == "flip_a_signed":
        params = block["parameters"]
        params["A_SIGNED"] = params["A_SIGNED"][:-1] + str(1-int(params["A_SIGNED"], 2))
    elif fault == "lost_reset":
        # Only the capture flops ignore reset. The pending 3*5 leaks through.
        for c in cells.values():
            if c["type"] == "SB_DFFSR" and c["connections"]["D"][0] in block["connections"]["O"]:
                c["connections"]["R"] = ["0"]
    elif fault == "async_reset":
        for c in cells.values():
            if c["type"] == "SB_DFFSR":
                c["type"] = "SB_DFFR"
    else:
        raise ValueError(f"unknown fault {fault}")
    return cells


def replay(directory, model, cells, edges):
    def run(*cmd):
        proc = subprocess.run(cmd, cwd=directory, text=True, capture_output=True, timeout=60)
        require(not proc.returncode, proc.stderr[-1000:])
    # The JSON already contains the mapped primitive declarations. Their original
    # behavioural bodies come exclusively from the pinned cells_sim.v at elaboration.
    run("yosys", "-qp", "read_json net.json; check -assert Product; write_verilog -noattr net.v")
    run("iverilog", "-g2012", "-s", "bench", f"-Pbench.ROWS={edges}", "-o", "sim.vvp",
        model, "net.v", BENCH)
    modules = re.findall(r'\.scope module, "[^"]+" "([^"]+)"', (directory/"sim.vvp").read_text())
    require(Counter(modules) == Counter(["bench", "Product", *(c["type"] for c in cells.values())]),
            "unexpected elaborated modules")
    sim = subprocess.run(["vvp", "sim.vvp"], cwd=directory, text=True,
                         capture_output=True, timeout=90)
    if sim.returncode == 0:
        require(sim.stdout == f"PASS {edges} {3*edges+1}\n", "incomplete simulation")
        return None
    found = re.match(r"DIFF (\d+) (\w+) ([0-9a-f]{4}) ([0-9a-fxz]{4})\n", sim.stdout)
    require(found, f"simulation failed: {sim.stdout[:200]} {sim.stderr[:200]}")
    return dict(edge=int(found[1]), phase=found[2], expected=found[3], actual=found[4])


def verify(work: Path, signed: bool, model: Path) -> dict:
    model = model.resolve(strict=True)
    sha = digest(model)
    known = json.loads((HERE.parent/"stage51timing/results.json").read_bytes())["tools"]["model"]
    require(sha == known, "unverified cell model")
    net = (work/"net.json").read_bytes()
    design = json.loads(net)
    top = design["modules"]["Product"]
    cells = top["cells"]
    require(Counter(c["type"] for c in cells.values()) == {"SB_DFFSR": 32, "SB_MAC16": 1},
            "wrong mapped primitives")
    params = dsp(cells)["parameters"]
    require(all(int(params[k], 2) == int(signed) for k in ("A_SIGNED", "B_SIGNED")),
            "wrong input signs")
    small = bool(int(params["MODE_8x8"], 2))
    stream = "".join(vectors(signed)).encode()
    edges = stream.count(b"\n")
    require(edges == PAIRS+7, "incomplete stimulus")
    hashes = dict(net=sha256(net).hexdigest(), bench=digest(BENCH), model=sha,
                  vectors=sha256(stream).hexdigest())
    faults = {}
    first = dict(swap_a=(3, "after"), drop_high=(4 if signed else 3, "after"),
                 flip_a_signed=(3, "after"), async_reset=(3, "assert"), lost_reset=(5, "after"))
    for case in ("original", *first):
        folder = work/"sim"/case
        folder.mkdir(parents=True, exist_ok=True)
        top["cells"] = cells if case == "original" else mutate(cells, case)
        data = net if case == "original" else json.dumps(design, sort_keys=True).encode()
        (folder/"net.json").write_bytes(data)
        (folder/"vectors.hex").write_bytes(stream)
        difference = replay(folder, model, top["cells"], edges)
        hashes[case] = digest(folder/"net.v")
        if case == "original":
            require(difference is None, f"wrong mapped output {difference}")
        elif case == "flip_a_signed" and not small:
            # Changing A's interpretation at 16 bits only changes the upper half
            # of a 32-bit product. The visible low half cannot detect it.
            require(difference is None, f"unexpected low-half difference {difference}")
            faults[case] = dict(status="unobservable", pairs=PAIRS)
        else:
            require(difference is not None, f"missed {case}")
            require((difference["edge"], difference["phase"]) == first[case],
                    f"wrong first difference for {case}: {difference}")
            faults[case] = dict(status="detected", **difference)
    return dict(pairs=PAIRS, edges=edges, observations=3*edges+1, faults=faults,
                reset=dict(boot=1, in_flight=5, between_rising_edges=[3, 4]), sha256=hashes)
