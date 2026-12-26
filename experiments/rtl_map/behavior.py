"""Check the two TraceTop return paths without consulting the origin map."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ..stage6a.oracle import vectors_text, verify_trace
from ..syntax.check import simulate
from ..syntax.verify_rtl import ToolFailure, run, write_dut


DOMAIN = SimpleNamespace(clock="clk", reset="rst", active_high=True, edge="rising",
                         async_sync=False)
PORTS = SimpleNamespace(name="TraceTop", latch=None, domains={"default": DOMAIN},
                        inputs=dict(clk=1, rst=1, data_a=8, data_b=8),
                        outputs=dict(a=8, b=8, copy_a=8, copy_b=8))
FIRST = dict(sample=2, phase="before", signal="a", expected=255, actual=37)


def vectors(right_step, swapped=False):
    # Keep time as an unbounded integer. Check wraparound by reducing the
    # observable sums, independently of the two hardware counters.
    age = 0
    for cycle in range(260):
        rst = int(cycle in (0, 258))
        data_a = (13 * cycle - 14) % 256 if cycle else 0
        data_b = (37 * cycle) % 256

        def observe(edges):
            left = (data_a + edges) % 256
            right = (data_b + edges * right_step) % 256
            a, b = (right, left) if swapped else (left, right)
            return dict(a=a, b=b, copy_a=left, copy_b=right)

        before = observe(age)
        age = 0 if rst else age + 1
        yield dict(rst=rst, data_a=data_a, data_b=data_b), observe(age), before


def _require_fault(action, tool, marker):
    try:
        action()
    except ToolFailure as exc:
        if exc.tool == tool and exc.code == 1 and marker in str(exc):
            return
        raise
    raise ValueError(f"{tool}: swapped a and b went undetected")


def check(compiler: Path, folder: Path, right_step: int, outputs: dict[str, str],
          *, swapped: bool = False) -> dict:
    """For a swap, require the precise failure and then check both full traces."""
    compiler = compiler.resolve(strict=True)
    reference = list(vectors(right_step))
    case = SimpleNamespace(vectors=list(vectors(right_step, True)) if swapped else reference)
    payload = vectors_text(case)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        path = work / "samples.jsonl"

        def interpret():
            return run(folder, compiler, "TraceTop.xdl", "--lib", "TraceLane.xdl",
                       "--timing", "board.xdlt", "--timing", "right.xdlt",
                       "-P", f"RIGHT_STEP={right_step}", "--sim", path)

        if swapped:
            path.write_text(vectors_text(SimpleNamespace(vectors=reference)))
            _require_fault(interpret, compiler, "E_MISMATCH: sample 2 phase=before "
                           "signal=a expected=255 actual=37 inputs=")
        path.write_text(payload)
        verify_trace(case, interpret())
        for target in ("sv", "v"):
            # Parse the standalone design in its own dialect before linking the TB.
            write_dut(work, outputs[target], target)
            if swapped:
                _require_fault(lambda: simulate(work, PORTS, reference, target), "vvp",
                               "sample 2: a=00100101 before_a=11111111 inputs=")
            simulate(work, PORTS, case.vectors, target)
    return dict(samples=len(case.vectors), right_step=right_step,
                paths=["interpreter", "sv", "v"], first_mismatch=FIRST if swapped else None,
                vectors_sha256=sha256(payload.encode()).hexdigest())
