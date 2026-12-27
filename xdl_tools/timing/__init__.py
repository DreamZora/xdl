"""SG13G2 mapping and checked, single-clock OpenSTA runs."""

from experiments.stage9b import identifier, require
from experiments.stage10.constraints import ns
from experiments.sta_probe.ihp.check import CASES

LIBRARIES = {name: sha for name, sha, *_ in CASES}
TYPICAL = "typ_1p20V_25C"
REGISTER = dict(cell="sg13g2_dfrbpq_1", clock="CLK", data="D", output="Q", inactive={"RESET_B": "1"})


def settings(lock):
    """Accept only the characterized target and the register pins we check."""
    device, primitive, tool = (lock["packages"][lock["selected"][role]]["config"]
                               for role in ("device", "primitive", "toolchain"))
    expected = dict(revision="e73adb4045731ddec21634146d536380057f6a26", corners=list(LIBRARIES),
                    map_corner=TYPICAL, time_unit="ns", capacitance_unit="pF")
    require(device == expected, "E_TARGET", "expected pinned SG13G2 corners, revision, map, ns and pF")
    require(primitive == REGISTER, "E_PIN", f"expected {REGISTER}, got {primitive}")
    require(set(tool) == {"sta_version", "source_edges", "input_transition_ns", "output_load_pf"}
            and tool["source_edges"] == ["rising"] and tool["sta_version"] == "2.0.17",
            "E_TOOLCHAIN", "expected OpenSTA 2.0.17 and rising edges only")
    return tool
