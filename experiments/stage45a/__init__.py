"""F15. Qualify sampled digital inputs with asymmetric persistence."""
from pathlib import Path

from ..stage39c import Design, require

HERE = Path(__file__).resolve().parent
HOLDS = (4, 255, 256)
FORMATS = ("sv", "v", "rtlil", "gates")


def design(hold):
    return Design("DualFilter", "Qualifier",
                  dict(rst=1, en_a=1, raw_a=1, fast_a=1, en_b=1, raw_b=1, fast_b=1),
                  dict(a=1, event_a=1, pending_a=hold.bit_length(),
                       b=1, event_b=1, pending_b=(hold+1).bit_length()), "raw_a", "a")


def sources():
    plain, typed = ((HERE/name).read_text() for name in ("Qualifier.xum", "Typed.xum"))
    require(plain.replace(
        "        let zero = run_q & 0\n"
        "        let limit = fast ? (raw ? zero | 2 : 1) : (raw ? zero | HOLD : LOW)",
        "        let limit: uint[bits(HOLD)] = fast ? (raw ? 2 : 1) : (raw ? HOLD : LOW)"
    ) == typed != plain, "migration changed another expression")
    return plain, typed
