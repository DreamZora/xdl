"""Check the packed-table model against the locked binary records, not chip.py."""
import os
from pathlib import Path
from struct import Struct
from zlib import decompress


# Peppercorn 1.15 timing.py: values precede conf_mux and a length-prefixed
# name. CPE propagation records are 80 bytes, scalar setup records 48 bytes.
ARC = Struct("<6i4x24p28x")
LIMIT = Struct("<3i4x24p8x")
INPUTS = {
    "_SEQ_IN1_FF2_D": (1915728, (428, 486, 545, 421, 487, 554)),
    "_SEQ_IN2_FF2_D": (1916528, (386, 452, 519, 400, 453, 507)),
    "_SEQ_IN5_FF1_D": (1918848, (328, 361, 394, 326, 373, 420)),
    "_SEQ_IN6_FF1_D": (1919648, (278, 329, 380, 295, 326, 358)),
}
OUTPUTS = {
    "_SEQ_CLK_FF1_Q": (1922048, (175, 185, 195, 220, 226, 232)),
    "_SEQ_CLK_FF2_Q": (1922128, (175, 185, 195, 220, 226, 232)),
    "Q1_OUT1": (12815252, (237, 240, 243, 218, 227, 236)),
    "Q2_OUT2": (12815572, (225, 228, 231, 209, 217, 226)),
}


def verify(observed):
    path = Path(os.environ["XUMI_GM_ROOT"]) / "delay/cc_worst_spd_dly.dly"
    source = decompress(path.read_bytes())
    records = {}

    def read(layout, name, offset, columns):
        *values, label = layout.unpack_from(source, offset)
        if label != name.encode("ascii") or tuple(values) != columns:
            raise ValueError(("unexpected timing record", offset, name, label, values))
        records[name] = dict(offset=offset, values=values)
        return values

    limit = read(LIMIT, "Setup_time_D_L_to_CL", 12809764, (100, 100, 100))[-1]
    delay = {}
    for name, (offset, columns) in (INPUTS | OUTPUTS).items():
        row = read(ARC, name, offset, columns)
        delay[name] = max(row[2], row[5])
    setup = {
        "I0": limit + max(delay["_SEQ_IN1_FF2_D"], delay["_SEQ_IN5_FF1_D"]),
        "I1": limit + max(delay["_SEQ_IN2_FF2_D"], delay["_SEQ_IN6_FF1_D"]),
    }
    tcq = max(delay["_SEQ_CLK_FF1_Q"] + delay["Q1_OUT1"],
              delay["_SEQ_CLK_FF2_Q"] + delay["Q2_OUT2"])
    expected = dict(setup=setup, tcq={"Q": tcq})

    def compare(actual):
        if expected != actual:
            raise ValueError(f"expected {expected}, got {actual}")

    # Same wrong values and pin identity as in the original failed assertion.
    try:
        compare(dict(setup={"I0": 654, "I1": 614}, tcq={"Q": 475}))
    except ValueError as error:
        if setup["I1"] == 614:
            raise
        rejected = str(error)
    else:
        raise AssertionError("accepted adjacent-record estimate")
    compare(observed)
    return dict(source=path.name, records=records, rejected=rejected, verified=expected)
