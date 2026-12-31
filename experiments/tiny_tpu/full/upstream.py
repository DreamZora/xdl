"""Observe the unmodified tiny-tpu top, including the public debug arrays."""
from pathlib import Path
from tempfile import TemporaryDirectory

from ..__main__ import REVISION, RTL, digest, run, snapshot

# Column order in upstream.sv. Keep the pin contract independent of the Xumi harness.
INPUTS = dict(clk=1, rst_n=1, start=1, a_in=128, b_in=128)
OUTPUTS = dict(c_buf=512, done=1, dbg_fsm_state=3, dbg_weight=128, dbg_act=128,
               dbg_psum=512, dbg_west=32, dbg_south=128)
BENCH = Path(__file__).with_suffix(".sv")


def stimulus(rows):
    if not rows:
        raise ValueError("empty tiny-tpu trace")
    lines = []
    for i, row in enumerate(rows, 1):
        for key, widths in (("inputs", INPUTS), ("expect", OUTPUTS)):
            pins = row[key]
            if pins.keys() != widths.keys():
                raise ValueError(f"event {i}: missing or extra {key} pins")
            for name, width in widths.items():
                if type(pins[name]) is not int or not 0 <= pins[name] < 1 << width:
                    raise ValueError(f"event {i}: invalid {width}-bit {name}")
        lines.append(" ".join(f"{row['inputs'][pin]:x}" for pin in INPUTS))
    if rows[0]["inputs"]["rst_n"] or rows[0]["inputs"]["clk"]:
        raise ValueError("first event must assert reset with clock low")
    return "\n".join(lines) + "\n"


def compare(rows, lines):
    """Check all input echoes and reject malformed tails even after a mismatch."""
    if len(lines) != len(rows) + 1 or lines[-1] != "DONE":
        raise ValueError("incomplete or extra upstream observations")
    widths = INPUTS | OUTPUTS
    first = None
    for i, row in enumerate(rows, 1):
        fields = lines[i-1].split()
        if len(fields) != len(widths) + 1 or fields[0] != str(i):
            raise ValueError(f"malformed upstream event {i}")
        expected = row["inputs"] | row["expect"]
        for (name, width), field in zip(widths.items(), fields[1:], strict=True):
            if (len(field) != (width + 3) // 4 or set(field.lower()) - set("0123456789abcdef")
                    or int(field, 16) >= 1 << width):
                raise ValueError(f"bad upstream event {i} {name}={field}")
            got = int(field, 16)
            if got != expected[name]:
                detail = f"event {i} {name} expected={expected[name]:x} actual={field}"
                if name in INPUTS:
                    raise ValueError("upstream stimulus changed: " + detail)
                if first is None:
                    first = detail
    if first:
        raise ValueError(first)


def run_upstream(checkout: Path, rows: list[dict]) -> dict:
    vectors = stimulus(rows)
    with TemporaryDirectory(prefix="tiny-tpu-full-") as work:
        root = Path(work)
        files = snapshot(checkout, root)
        sources = ["rtl/" + name for name in RTL]
        bench = root / BENCH.name
        bench.write_bytes(BENCH.read_bytes())
        inputs, outputs = root / "stimulus.txt", root / "trace.txt"
        inputs.write_text(vectors)
        run(root, "verilator", "--binary", "--timing", "-j", "3", "--top-module", "replay",
            *sources, bench.name)
        run(root, "obj_dir/Vreplay", f"+count={len(rows)}")
        compare(rows, outputs.read_text().splitlines())
        return dict(revision=REVISION, source="https://github.com/tinycomputers/tiny-tpu",
                    license="MIT", upstream_sha256={p: files[p] for p in ("LICENSE", *sources)},
                    verilator=run(root, "verilator", "--version"), events=len(rows),
                    stimulus_sha256=digest(inputs), trace_sha256=digest(outputs),
                    testbench_sha256=digest(bench))
