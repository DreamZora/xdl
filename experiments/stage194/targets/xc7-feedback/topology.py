"""Cross-check the regional and global clock trees against the raw Artix-7 database."""
from collections import Counter, defaultdict
import csv
from functools import cache
import json

from experiments.stage194.targets.common import check


def validate(read, grid):
    """Start at the ILOGIC output checked by xc7_io; stop at the physical slice CLK."""
    pairs = defaultdict(list)
    for row in json.loads(read("xc7a50t/tileconn.json")):
        pairs[(*row["tile_types"], *row["grid_deltas"])].extend(row["wire_pairs"])
    at = {(cell["grid_x"], cell["grid_y"]): name for name, cell in grid.items()}
    aliases = set()
    pips = Counter()
    missing = []

    @cache
    def tile(kind):
        spec = json.loads(read("tile_type_" + kind + ".json"))
        check("tile type", spec["tile_type"], kind)
        return spec

    @cache
    def tags(kind):
        return dict(line.split() for line in read("ppips_" + kind.lower() + ".db").splitlines())

    def site(name, physical, kind, local, pins):
        entry = grid[name]
        check(physical, entry["sites"][physical], kind)
        check("prohibited " + physical, physical in entry["prohibited_sites"], False)
        slot, = [s for s in tile(entry["type"])["sites"] if s["type"] == kind and s["name"] == local]
        for pin, wire in pins.items():
            check(f"{physical}.{pin}", slot["site_pins"][pin]["wire"], wire)

    def conductor(path):
        # Check both orientations; a tileconn pair is a single wire, never a switch.
        for (a, x), (b, y) in zip(path, path[1:]):
            left, right = grid[a], grid[b]
            dx = right["grid_x"] - left["grid_x"]
            dy = right["grid_y"] - left["grid_y"]
            matches = (pairs[left["type"], right["type"], dx, dy].count([x, y])
                       + pairs[right["type"], left["type"], -dx, -dy].count([y, x]))
            check(f"{a}.{x} = {b}.{y}", matches, 1)
            aliases.add((a, x, b, y))

    def pip(name, source, dest, mode="selector"):
        kind = grid[name]["type"]
        raw = tile(kind)["pips"]
        # REBUF lists BOT first, whereas this clock propagates from TOP to BOT.
        if mode == "reverse":
            row = raw[f"{kind}.{dest}<<->>{source}"]
            expected = (dest, source, "0", "0", "0")
        else:
            row, = [raw[key] for arrow in ("->", "->>") if (key := f"{kind}.{source}{arrow}{dest}") in raw]
            expected = (source, dest, "1", "0", "1" if mode == "pseudo" else "0")
        label = f"{name}.{source} -> {dest}"
        check(label, tuple(row[k] for k in ("src_wire", "dst_wire", "is_directional", "can_invert", "is_pseudo")),
              expected)
        if mode in ("always", "pseudo", "default"):
            check(label + " tag", tags(kind).get(f"{kind}.{dest}.{source}"),
                  "default" if mode == "default" else "always")
        if row["dst_to_src" if mode == "reverse" else "src_to_dst"]["delay"] is None:
            missing.append(label)
        pips[mode] += 1

    io, cmt = "LIOI3_X0Y25", "HCLK_CMT_X8Y26"
    hrow, bufg = "CLK_HROW_BOT_R_X60Y26", "CLK_BUFG_BOT_R_X60Y48"
    package = csv.DictReader(read("xc7a35tcpg236-1/package_pins.csv").splitlines())
    clock, = [row for row in package if row["pin"] == "L17"]
    check("L17 positive MRCC", (clock["site"], clock["bank"], clock["pin_function"]),
          ("IOB_X0Y26", "14", "IO_L12P_T1_MRCC_14"))
    site(io, "ILOGIC_X0Y26", "ILOGICE3", "X0Y1", {"O": "IOI_ILOGIC0_O"})
    pip(io, "IOI_ILOGIC0_O", "LIOI_I2GCLK_TOP0", "always")
    conductor([(io, "LIOI_I2GCLK_TOP0"), ("HCLK_IOI3_X1Y26", "HCLK_IOI_I2IOCLK_TOP0"),
               ("HCLK_TERM_X2Y26", "HCLK_TERM_CCIO0"), ("HCLK_INT_INTERFACE_X3Y26", "HCLK_INT_INTERFACE_CCIO0"),
               ("HCLK_L_X4Y26", "HCLK_CCIO0"), ("HCLK_R_X5Y26", "HCLK_CCIO0"),
               ("HCLK_INT_INTERFACE_X6Y26", "HCLK_INT_INTERFACE_CCIO0"), ("HCLK_FIFO_L_X7Y26", "HCLK_FIFO_CCIO0"),
               (cmt, "HCLK_CMT_CCIO0")])
    pip(cmt, "HCLK_CMT_CCIO0", "HCLK_CMT_MUX_CLK_0")

    # CK_IN goes east; BUFHCLK returns west. The configuration column
    # crosses through CFG_CENTER_MID six rows above the otherwise level run.
    def horizontal(x, lane):
        name = at[x, 124 if x == 46 else 130]
        kind = grid[name]["type"]
        if kind == "HCLK_VBRK" and lane == "CK_IN0":
            return name, "HCLK_VBRK_MUX_CLK0"
        prefix = {"CFG_CENTER_MID": "CFG_CENTER", "HCLK_DSP_R": "HCLK_DSP",
                  "HCLK_L": "HCLK", "HCLK_R": "HCLK"}.get(kind, kind)
        return name, prefix + "_" + lane

    entry = "CLK_HROW_CK_IN_L0"
    mux = "CLK_HROW_CK_MUX_OUT_L8"
    conductor([(cmt, "HCLK_CMT_MUX_CLK_0"), *(horizontal(x, "CK_IN0") for x in range(9, 60)),
               (hrow, entry)])
    pip(hrow, entry, mux)
    pip(hrow, entry, "CLK_HROW_BOT_R_CK_BUFG_CASCO0")

    # The same feedthrough tiles carry two different conductors. The
    # cascade stays continuous inside Y38; the GCLK return requires a PIP.
    middle = "CLK_BUFG_REBUF_X60Y38"
    spine = [at[60, y] for y in range(109, 126) if y != 117]
    check("rebuffer on spine", spine[8], middle)
    cascade = [(t, "CLK_BUFG_REBUF_R_CK_BUFG_CASC0" if t == middle else "CLK_FEED_R_CK_BUFG_CASC0")
               for t in reversed(spine)]
    conductor([(hrow, "CLK_HROW_BOT_R_CK_BUFG_CASCO0"), *cascade,
               (bufg, "CLK_BUFG_BOT_R_CK_MUXED0")])
    inputs = {pin: "CLK_BUFG_R_BUFGCTRL0_" + pin for pin in ("CE0", "CE1", "IGNORE0", "IGNORE1", "S0", "S1")}
    site(bufg, "BUFGCTRL_X0Y0", "BUFGCTRL", "X0Y0",
         dict(inputs, I0="CLK_BUFG_BUFGCTRL0_I0", I1="CLK_BUFG_BUFGCTRL0_I1", O="CLK_BUFG_BUFGCTRL0_O"))
    pip(bufg, "CLK_BUFG_BOT_R_CK_MUXED0", "CLK_BUFG_BUFGCTRL0_I0")
    pip(bufg, "CLK_BUFG_BUFGCTRL0_I0", "CLK_BUFG_BUFGCTRL0_O", "pseudo")
    pip(bufg, "CLK_BUFG_BUFGCTRL0_O", "CLK_BUFG_CK_GCLK0")
    upper, lower = "CLK_BUFG_REBUF_R_CK_GCLK0_TOP", "CLK_BUFG_REBUF_R_CK_GCLK0_BOT"
    conductor([(bufg, "CLK_BUFG_CK_GCLK0"), *((t, "CLK_FEED_R_CK_GCLK0") for t in spine[:8]),
               (middle, upper)])
    pip(middle, upper, lower, "reverse")
    conductor([(middle, lower), *((t, "CLK_FEED_R_CK_GCLK0") for t in spine[9:]),
               (hrow, "CLK_HROW_R_CK_GCLK0")])
    pip(hrow, "CLK_HROW_R_CK_GCLK0", mux)

    # A zero selection is a physical VCC path, not a disconnected terminal.
    # The separate feature decoder must still check selection and inversion.
    def vcc(y, number, sink, wire):
        switch = f"INT_R_X23Y{y}"
        site(switch, f"TIEOFF_X24Y{y}", "TIEOFF", "X0Y0", {"HARD1": "VCC_WIRE"})
        pip(switch, "VCC_WIRE", f"IMUX{number}", "default")
        conductor([(switch, f"IMUX{number}"), (f"INT_INTERFACE_R_X23Y{y}", f"INT_INTERFACE_IMUX{number}"),
                   (sink, wire)])

    ties = {"CE0": 20, "CE1": 16, "IGNORE0": 12, "IGNORE1": 8, "S0": 4, "S1": 0, "I1": 28}
    for pin, number in ties.items():
        wire = f"CLK_BUFG_IMUX{number}_0"
        vcc(46, number, bufg, wire)
        if pin == "I1":
            pip(bufg, wire, "CLK_BUFG_BUFGCTRL0_I1")
        else:
            pip(bufg, wire, inputs[pin], "always")
    vcc(25, 2, hrow, "CLK_HROW_IMUX2_4")
    pip(hrow, "CLK_HROW_IMUX2_4", "CLK_HROW_CE_INT_TOP2", "always")
    pip(hrow, "CLK_HROW_CE_INT_TOP2", "CLK_HROW_BUFHCE_CE_L8", "always")
    site(hrow, "BUFHCE_X0Y8", "BUFHCE", "X0Y8",
         {"CE": "CLK_HROW_BUFHCE_CE_L8", "I": mux, "O": "CLK_HROW_CK_HCLK_OUT_L8"})
    pip(hrow, mux, "CLK_HROW_CK_HCLK_OUT_L8", "pseudo")
    pip(hrow, "CLK_HROW_CK_HCLK_OUT_L8", "CLK_HROW_CK_BUFHCLK_L8", "always")

    leaf, switch, sink = "HCLK_L_X11Y26", "INT_L_X2Y25", "CLBLL_L_X2Y25"
    conductor([(hrow, "CLK_HROW_CK_BUFHCLK_L8"), *(horizontal(x, "CK_BUFHCLK8") for x in range(59, 10, -1))])
    check("leaf location", at[11, 130], leaf)
    pip(leaf, "HCLK_CK_BUFHCLK8", "HCLK_LEAF_CLK_B_TOPL0")
    conductor([(leaf, "HCLK_LEAF_CLK_B_TOPL0"), (switch, "GCLK_L_B6")])
    pip(switch, "GCLK_L_B6", "GCLK_L_B6_WEST", "always")
    pip(switch, "GCLK_L_B6_WEST", "CLK_L0")
    conductor([(switch, "CLK_L0"), (sink, "CLBLL_CLK0")])
    pip(sink, "CLBLL_CLK0", "CLBLL_L_CLK", "always")
    site(sink, "SLICE_X1Y25", "SLICEL", "X1Y0",
         {"CLK": "CLBLL_L_CLK", "SR": "CLBLL_L_SR", "AQ": "CLBLL_L_AQ"})
    # Return the registered result to A3 and to the same westbound
    # conductor used by the original combinational experiment.
    pip(sink, "CLBLL_L_AQ", "CLBLL_LOGIC_OUTS0", "always")
    conductor([(sink, "CLBLL_LOGIC_OUTS0"), (switch, "LOGIC_OUTS_L0")])
    pip(switch, "LOGIC_OUTS_L0", "IMUX_L0")
    pip(switch, "LOGIC_OUTS_L0", "WW2BEG0")
    pip(switch, "EE2END0", "BYP_ALT1")
    pip(switch, "BYP_ALT1", "BYP_BOUNCE1", "always")
    pip(switch, "BYP_BOUNCE1", "BYP_ALT4")
    pip(switch, "BYP_ALT4", "BYP_BOUNCE4", "always")
    pip(switch, "BYP_BOUNCE4", "CTRL_L0")
    conductor([(switch, "CTRL_L0"), (sink, "CLBLL_CTRL0")])
    pip(sink, "CLBLL_CTRL0", "CLBLL_L_SR", "always")
    return dict(aliases=len(aliases), pips=sum(pips.values()), modes=dict(pips),
                region="BUFHCE_X0Y8", global_buffer="BUFGCTRL_X0Y0", rebuffer=middle,
                default_high=dict(BUFGCTRL=ties, BUFHCE={"CE": 2}),
                missing_delays=missing, timing="not_verified")
