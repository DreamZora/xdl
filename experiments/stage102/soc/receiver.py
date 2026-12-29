"""Verify the unmodified PicoRV32 checkout and the receiving CPU's bus events."""
from ...rv32.__main__ import PICO, run
from .external import replay
from .project import HERE


def receive(work, design, tx, source, pico):
    if run(pico, "git", "rev-parse", "HEAD").strip() != PICO:
        raise ValueError(f"expected PicoRV32 revision {PICO}")
    run(pico, "git", "diff", "--exit-code", "HEAD", "--", "picorv32.v", "COPYING")
    result = replay(work, design, tx, source, monitor=(HERE/"monitor.v", pico/"picorv32.v"))
    expected = [f"NODE read {value:02x}" for value in tx]
    expected.extend(["NODE store 00001004 44fc0de0", "NODE store 00001008 00000001"])
    if result["monitor"] != expected:
        raise ValueError(f'unexpected receiving CPU activity: {result["monitor"][:10]}')
    return dict(pico=PICO, **result)
