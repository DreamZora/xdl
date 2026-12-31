"""Keep the pipeline in ordinary registers by omitting optional DSP register packing."""
from pathlib import Path
import sys

from engine import mode
from xumi_tools.mapping import require
from xumi_tools.mapping.__main__ import main


def synthesis(top, doc, kinds):
    require(kinds == ["product"], "external requires a hard multiplier")
    require(doc["synth"] == "synth_ice40" and doc["options"] == ["-device", "u"]
            and doc["capabilities"]["product"]["options"] == ["-dsp"], "wrong target profile")
    # Yosys 0.52's -dsp combines multiplication lowering with ice40_dsp.
    # Use its own lowering maps, then continue at coarse without that extra pass.
    base = f"synth_ice40 -device u -top {top}"
    return (f"{base} -run begin:coarse; "
            "techmap -map +/mul2dsp.v -map +/ice40/dsp_map.v "
            "-D DSP_A_MAXWIDTH=16 -D DSP_B_MAXWIDTH=16 -D DSP_A_MINWIDTH=2 "
            "-D DSP_B_MINWIDTH=2 -D DSP_Y_MINWIDTH=11 -D DSP_NAME=$__MUL16X16; "
            f"{base} -run coarse:")


def verify(mapped, matches):
    for name in matches["product"]:
        _, width = mode(mapped["cells"][name])
        require(width == 16, "expected a 16x16 bypass DSP")


if __name__ == "__main__":
    raise SystemExit(main(target=Path(__file__).with_name("up5k.toml"),
                          required="product", adapter=sys.modules[__name__]))
