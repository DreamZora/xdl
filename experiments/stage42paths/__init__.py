"""Stage 42b target evidence. The two devices consume the exact same emitted bytes."""
from hashlib import sha256
import json
from pathlib import Path

from ..stage33b.__main__ import digest, run
from ..stage39b.shared import FULL, VARIANTS, prepare, require, transactions, word

HERE = Path(__file__).resolve().parent
CASES = [(depth, variant, image) for depth in (8, 256) for variant in VARIANTS
         for image in ("original", "edited")]


def expected(depth, image):
    """Model the edited cells without changing the write traffic."""
    cells = [word(i) for i in range(depth)]
    require(image in ("original", "edited"), "unknown image")
    if image == "edited":
        cells[0] = 0
    before = None
    samples, pins = [], []
    for cycle, (_, stimulus) in enumerate(transactions(depth), 1):
        def observe(phase, row):
            pins.append(f"{cycle} {phase} {row['q']:016b} {row['delayed']:016b}\n")

        if before:
            observe("P", before)
        if stimulus["rst"]:
            after = dict(q=0, delayed=0)
        else:
            if stimulus["we"]:
                a, mask = stimulus["waddr"], stimulus["mask"]
                cells[a] = (cells[a] & (FULL ^ mask)) | (stimulus["wdata"] & mask)
            data = cells[stimulus["raddr"]] if stimulus["re"] else before["q"]
            after = dict(q=data, delayed=before["q"])
        observe("S", after)
        row = dict(inputs=stimulus, expect=after)
        if before:
            row["before"] = before
        samples.append(json.dumps(row, separators=(",", ":"))+"\n")
        before = after
    pins.append(f"END {cycle}\n")
    return "".join(samples), "".join(pins)


def compare(actual, golden, name):
    if actual != golden:
        for got, want in zip(actual.splitlines(), golden.splitlines(), strict=True):
            require(got == want, f"{name}: expected {want}, got {got}")
        raise ValueError(f"{name}: trailing bytes")
    return sha256(actual.encode()).hexdigest()


def compile_case(work, depth, variant, image, compilers):
    work.mkdir()
    counts = prepare(work, depth, variant == "manual_sv")
    checks, trace = expected(depth, image)
    if image == "edited":
        path = work/"data.hex"
        require(path.read_text()[:4] == "5a91", "unexpected initial word")
        path.write_text("0000"+path.read_text()[4:])
        (work/"checks.jsonl").write_text(checks)
    else:
        require((work/"checks.jsonl").read_text() == checks, "unexpected original input")
    compiler = compilers[variant if variant.startswith("forward") else "default"]
    cmd = [compiler, "Ram.xdl", "--image", "DATA=data.hex"]
    result = run(work, *cmd, "--sim", "checks.jsonl")
    require(json.loads(result.splitlines()[-1]) == dict(status="ok", engine="interpreter",
            samples=counts["cycles"], checked=counts["cycles"]), "wrong interpreter count")
    sv = variant.endswith("_sv")
    fmt, output = ("sv", "ram.sv") if sv else ("rtlil", "ram.il")
    run(work, *cmd, "--emit", fmt, "-o", output)
    run(work, *cmd, "--emit", "netmap", "-o", "map.json")
    verified = json.loads(run(work, *cmd, "--verify-map", "map.json", "--verify-"+fmt, output))
    require(verified["ok"] and verified["verified"] == ["map", fmt], "wrong map")
    row = dict(depth=depth, variant=variant, image=image, compiler_sha256=digest(compiler),
               source_sha256=digest(work/"Ram.xdl"), image_sha256=digest(work/"data.hex"),
               output_sha256=digest(work/output), stimulus_sha256=digest(work/"stimulus.txt"),
               trace_sha256=sha256(trace.encode()).hexdigest(), cycles=counts["cycles"])
    return row, trace, "read_verilog -sv ram.sv" if sv else "read_rtlil ram.il"
