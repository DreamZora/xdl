"""Decode Series-7 feedback from X-Ray frame coordinates, without the Xumi device file."""
from functools import cache

from experiments.stage194.targets import xc7_io as io
from experiments.stage194.targets.common import check

SLICE = "CLBLL_L_X2Y25"
INT = "INT_L_X2Y25"
CMT = "HCLK_CMT_X8Y26"
ROW = "CLK_HROW_BOT_R_X60Y26"
BUFG = "CLK_BUFG_BOT_R_X60Y48"
LEAF = "HCLK_L_X11Y26"
GCLK = "CLK_HROW_R_CK_GCLK0"
ENTRY = "CLK_HROW_CK_IN_L0"
BUFH = "BUFHCE.BUFHCE_X0Y8."
CTRL = "BUFGCTRL.BUFGCTRL_X0Y0."
FF = "SLICEL_X1."


class Decoder(io.Reader):
    def __init__(self, inventory, read, grid):
        super().__init__(inventory, read, grid)
        for kind in ("hclk_cmt", "hclk_cmt_l", "hclk_l", "clk_hrow_bot_r",
                     "clk_bufg_bot_r", "clk_bufg_rebuf", "int_r"):
            for key, *fields in map(str.split, read(f"segbits_{kind}.db").splitlines()):
                self.features[key] = fields
        self.enables = {}
        for y in (13, 38, 65, 90, 117, 142):
            for direction in ("ABOVE", "BELOW"):
                field = self.fields(f"CLK_BUFG_REBUF_X60Y{y}", "GCLK0_ENABLE_"+direction)
                (loc, level), = field.items()
                check("REBUF enable polarity", level, 1)
                self.enables[loc] = f"Y{y}.{direction}"
        check("REBUF span", len(self.enables), 12)

    @cache
    def choices(self, tile, mux):
        prefix = self.grid[tile]["type"] + "." + mux + "."
        options = {key[len(prefix):]: self.fields(tile, key.split(".", 1)[1])
                   for key in self.features if key.startswith(prefix)}
        check("published selector " + mux, bool(options), True)
        return options

    def decode(self, values):
        known = set()

        def require(label, fields):
            check(label, io.selected(values, fields), True)
            known.update(p for p, bit in fields.items() if bit)

        def select(tile, mux, drivers):
            options = self.choices(tile, mux)
            selected = sorted(k for k, fields in options.items() if io.selected(values, fields))
            check(mux + " source", len(selected), 1)
            source, = selected
            check(mux + " driver", source in drivers, True)
            require(mux, options[source])
            return source

        def mode(tile, name):
            field = self.fields(tile, name)
            check(name+" polarity", set(field.values()), {1})
            active = io.selected(values, field)
            if active:
                known.update(field)
            else:
                check(name+" partial", len(values.intersection(field)), 0)
            return active

        def tie(y, n):
            options = self.choices(f"INT_R_X23Y{y}", f"IMUX{n}")
            locations = {p for fields in options.values() for p in fields}
            check("IMUX support", len(locations), 10)
            check(f"Y{y} IMUX{n} HARD1", len(values & locations), 0)

        for y in (25, 26):
            require(io.ROWS[y], self.sites[io.ROWS[y]])
            require(io.ROWS[y]+" ILOGIC", self.edges[
                f"ILOGIC_X0Y{y}.D", f"INT_L_X0Y{y}.LOGIC_OUTS_L18"])
        require("CCIO", self.fields(CMT, "HCLK_CMT_CCIO0_ACTIVE", "HCLK_CMT_CCIO0_USED"))
        select(CMT, "HCLK_CMT_MUX_CLK_0", ["HCLK_CMT_CCIO0"])
        require("HROW", self.fields(ROW, ENTRY+"_ACTIVE"))
        route = select(ROW, "CLK_HROW_CK_MUX_OUT_L8", [ENTRY, GCLK])
        global_clock = route == GCLK
        check("BUFG occupied", mode(BUFG, CTRL+"IN_USE"), global_clock)
        check("GCLK active", mode(ROW, GCLK+"_ACTIVE"), global_clock)
        enables = sorted(self.enables[p] for p in self.enables.keys() & values)
        expected = ["Y13.BELOW", "Y38.ABOVE", "Y38.BELOW", "Y65.ABOVE"] if global_clock else []
        check("REBUF enables", enables, expected)
        known.update(self.enables.keys() & values)
        if global_clock:
            select(ROW, "CLK_HROW_BOT_R_CK_BUFG_CASCO0", [ENTRY])
            select(BUFG, "CLK_BUFG_BUFGCTRL0_I0", ["CLK_BUFG_BOT_R_CK_MUXED0"])
            select(BUFG, "CLK_BUFG_BUFGCTRL0_I1", ["CLK_BUFG_IMUX28_0"])
            for n in (0, 4, 8, 12, 16, 20, 28):
                tie(46, n)
            for key in ("ZINV_CE0", "ZINV_CE1", "ZINV_S0", "ZINV_S1",
                        "IS_IGNORE0_INVERTED", "IS_IGNORE1_INVERTED",
                        "INIT_OUT", "ZPRESELECT_I0", "PRESELECT_I1"):
                check(key, mode(BUFG, CTRL+key), key in ("ZINV_CE0", "ZINV_S0", "IS_IGNORE1_INVERTED"))
            select(BUFG, "CLK_BUFG_CK_GCLK0", ["CLK_BUFG_BUFGCTRL0_O"])
            tap = "CLK_BUFG_REBUF_R_CK_GCLK0_"
            check("downward", mode("CLK_BUFG_REBUF_X60Y38", tap+"BOT."+tap+"TOP"), True)
            check("reverse", mode("CLK_BUFG_REBUF_X60Y38", tap+"TOP."+tap+"BOT"), False)
        tie(25, 2)
        for key in ("IN_USE", "ZINV_CE", "CE_TYPE.ASYNC", "INIT_OUT"):
            check(key, mode(ROW, BUFH+key), key in ("IN_USE", "ZINV_CE"))
        for tile in (CMT, "HCLK_CMT_L_X106Y26"):
            require("HCLK distribution", self.fields(tile, "HCLK_CMT_CK_BUFHCLK8_USED"))
        require("HCLK buffer", self.fields(LEAF, "ENABLE_BUFFER.HCLK_CK_BUFHCLK8"))
        select(LEAF, "HCLK_LEAF_CLK_B_TOPL0", ["HCLK_CK_BUFHCLK8"])
        select(INT, "CLK_L0", ["GCLK_L_B6_WEST"])

        select(SLICE, FF+"AFFMUX", ["O6"])
        select(INT, "IMUX_L0", ["LOGIC_OUTS_L0"])
        check("FFSYNC", mode(SLICE, FF+"FFSYNC"), True)
        check("latch", mode(SLICE, FF+"LATCH"), False)
        check("CE pin", mode(SLICE, FF+"CEUSEDMUX"), False)
        falling = mode(SLICE, FF+"CLKINV")
        sync = mode(SLICE, FF+"SRUSEDMUX")
        init = int(not mode(SLICE, FF+"AFF.ZINI"))
        reset = int(not mode(SLICE, FF+"AFF.ZRST"))
        check("physical INIT", init, reset)
        select("INT_L_X0Y25", "EE2BEG0", ["LOGIC_OUTS_L18"])
        if sync:
            select(INT, "BYP_ALT1", ["EE2END0"])
            select(INT, "BYP_ALT4", ["BYP_BOUNCE1"])
            select(INT, "CTRL_L0", ["BYP_BOUNCE4"])
        else:
            check("tied reset", reset, 0)
            select(INT, "IMUX_L9", ["EE2END0"])

        select(INT, "WW2BEG0", ["LOGIC_OUTS_L0"])
        select("INT_L_X0Y25", "NN2BEG1", ["WW2END0"])
        active = [y for y in (27, 28) if io.selected(values, self.sites[io.ROWS[y]])]
        check("enabled outputs", len(active), 1)
        y, = active
        ball, tile = io.ROWS[y], f"INT_L_X0Y{y}"
        require(ball, self.sites[ball])
        if y == 28:
            select("INT_L_X0Y27", "NR1BEG1", ["NN2END1"])
        select(tile, "IMUX_L34", ["NN2END1" if y == 27 else "NR1END1"])
        select(tile, "GFAN1", ["GND_WIRE"])
        select(tile, "IMUX_L15", ["GFAN1"])
        require("OLOGIC", self.edges[f"OLOGIC_X0Y{y}.D1", f"IOB_X0Y{y}.O"])

        table = sum((p in values) << i for i, p in enumerate(self.lut))
        level = reset if sync else (table >> 16 & 1)
        for row, loc in enumerate(self.lut):
            expected = level if not sync and row & 16 else int(not row & 4)
            check(f"A6LUT[{row}]", int(loc in values), expected)
        known.update(values.intersection(self.lut))
        check("foreign data bits", len(values ^ known), 0)
        return dict(falling=falling, sync=sync, level=level, pin=ball, global_clock=global_clock,
                    init=init, reset=reset, table=f"{table:016x}", enables=enables, data_bits=len(known))
