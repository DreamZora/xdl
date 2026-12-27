"""Inject isolated observation faults into an actual irq_retry recording."""
import argparse
import json
from pathlib import Path

from ...machine.local import MRET
from . import EXIT, RAM, WORK
from .audit import check


def verify(rows):
    """First check the recording unchanged. Change one field, then restore it."""
    result = check(rows, "irq_retry")
    seen = {}
    for pin, select in (
        ("local_addr", lambda p: p["local_req_valid"] and p["local_write_en"]),
        ("m0_araddr", lambda p: p["m0_arvalid"] and p["m0_arprot"] == 4),
        ("local_rsp_data", lambda p: p["local_rsp_valid"] and p["m0_rvalid"]),
        ("rd_data", lambda p: p["rd_we"]),
        ("mip", lambda p: p["interrupt"]),
        ("mepc", lambda p: p["mcause"] == 0x8000000b),
        ("next_pc", lambda p: p["insn"] == MRET),
        ("mem_data", lambda p: p["wmask"] and p["mem_addr"] == RAM+WORK),
        ("wmask", lambda p: p["retire"] and p["mem_addr"] == EXIT),
    ):
        n, post = next((n, p) for n, (_, p, _) in enumerate(rows, 1) if select(p))
        post[pin] ^= 1
        try:
            check(rows, "irq_retry")
        except ValueError as e:
            if not str(e).startswith(f"sample {n} post {pin}:"):
                raise
            seen[pin] = n
        else:
            raise AssertionError(f"sample {n} {pin}: corruption undetected")
        finally:
            post[pin] ^= 1
    return dict(reference=result, first_rejection=seen)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("vectors", type=Path)
    args = parser.parse_args()
    with args.vectors.open() as stream:
        rows = [(r["inputs"], r["expect"], r.get("before")) for r in map(json.loads, stream)]
    # The final 1,024 samples hold CPU reset while scanning retained RAM.
    if len(rows) <= 1024 or not all(inp["scan"] and inp["rst"] for inp, _, _ in rows[-1024:]):
        raise ValueError("expected the complete irq_retry system recording including RAM scan")
    print(json.dumps(verify(rows[:-1024]), indent=2))


if __name__ == "__main__":
    main()
