"""Pinned compatibility profile for the existing SG13G2/OpenSTA tools."""

from .common import require

LIBRARIES = {
    "fast_1p32V_m40C": "f191a3132d0f2f59ca2721884cdb1d8360c8fbf3e0012056af62583dd69ae701",
    "typ_1p20V_25C": "7677a8918689f452e80405ad16a83e744709342574f2aedcc507c2758986b396",
    "slow_1p08V_125C": "1ac6a0301184b3a8aa1a4a01910967f624c8e869517777f529985f11f04588c3",
}
LIBRARY_PREFIX = "sg13g2_stdcell_"
INVERTER = "sg13g2_inv_1"
GATES = {INVERTER: ("Y", True), "sg13g2_buf_1": ("X", False)}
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
