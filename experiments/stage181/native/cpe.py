"""Recover CCGM1A1 logic from gmunpack tile words for host-only replay."""


def _uses(table, pin):
    # A LUT2 uses a pin iff the two cofactors at that pin differ.
    if pin == 0:
        return (table & 0b0101) != ((table >> 1) & 0b0101)
    return (table & 0b0011) != (table >> 2)


def _halves(tiles):
    for (bx, by), tile in sorted(tiles.items()):
        for slot in range(1, 5):
            prefix = f"CPE{slot}."
            fields = {k[len(prefix):]: v for k, v in tile.items() if k.startswith(prefix)}
            if not fields:
                continue
            # Inverse of die.py get_tile_info, before any tool coordinate offset.
            x = 2 * bx - 1 + (slot - 1) // 2
            y = 2 * by - 1 + (slot - 1) % 2
            if not (1 <= x <= 160 and 1 <= y <= 128):
                raise ValueError(f"CPE outside core at ({x},{y})")
            for half, indices in ((1, ("02", "03", "11")), (2, ("00", "01", "10"))):
                mux = fields.get(f"C_O{half}", 0)
                tables = tuple(fields.get(f"INIT_L{i}", 0) for i in indices)
                # C_O=0 points to the flop even on an unused half. The native
                # DFF mode always programs a data tree; clock fields are shared.
                if mux == 0 and not any(tables):
                    continue
                name = f"cpe_{x}_{y}_{half}"
                if mux not in (0, 3):
                    raise ValueError(f"{name}: unsupported output mux {mux}")
                for key in ("C_FUNCTION", "C_BR", "C_I1", "C_I2", "C_I3", "C_I4"):
                    if fields.get(key, 0):
                        raise ValueError(f"{name}: unsupported {key}")
                yield x, y, half, name, fields, tables, mux == 0


def _lut(view, x, y, half, name, fields, tables):
    upper = half == 2
    left, right, root = tables
    tail = fields.get("INIT_L20", 0)
    if not upper and _uses(tail, 0):
        raise ValueError(f"{name}: lower tree needs upper COMBIN")
    active = upper or _uses(tail, 1)
    inputs = []
    for i in range(4):
        branch, pin = divmod(i, 2)
        if active and _uses(root, branch) and _uses(tables[branch], pin):
            number = (1 if upper else 5) + i
            inputs.append(view.signal((x, y, f"CPE.IN{number}_int")))
        else:
            inputs.append("1'bx")
    view.lines.append(
        f"CPE_L2T4 #(.INIT_L00(4'h{left:x}), .INIT_L01(4'h{right:x}), "
        f".INIT_L10(4'h{root:x}), .INIT_L20(4'h{tail:x}), "
        f".L2T4_UPPER(1'b{int(upper)})) {name}_lut ("
        f".IN1({inputs[0]}), .IN2({inputs[1]}), .IN3({inputs[2]}), .IN4({inputs[3]}), "
        f".CINY1(1'bx), .PINY1(1'bx), .CINX(1'bx), .PINX(1'bx), .COMBIN(1'bx), "
        f".OUT({name}_comb));"
    )
    view.counts["lut"] += 1


def _dff(view, x, y, half, name, fields):
    for key in ("C_L_D", "C_EN_SR", "C_CLKSEL", "C_ENSEL"):
        if fields.get(key, 0):
            raise ValueError(f"{name}: unsupported {key}")
    if half == 2 and fields.get("C_2D_IN", 0) != 1:
        raise ValueError(f"{name}: upper FF must use its own data tree")
    clk = fields.get("C_CPE_CLK", 0)
    init = fields.get("FF_INIT", 0)
    if clk != 2 or init not in (0, 2, 3):
        raise ValueError(f"{name}: unsupported C_CPE_CLK={clk}, FF_INIT={init}")
    for key in ("C_CPE_EN", "C_CPE_RES", "C_CPE_SET"):
        if fields.get(key, 0) != 3:
            raise ValueError(f"{name}: unsupported {key}={fields.get(key, 0)}")
    data = view.signal((x, y, f"CPE.DIN{half}_int"))
    clock = view.signal((x, y, "CPE.CLK"))
    view.lines.append(
        f"CPE_FF #(.C_CPE_CLK(2'b{clk:02b}), .C_CPE_EN(2'b11), .C_CPE_RES(2'b11), "
        f".C_CPE_SET(2'b11), .FF_INIT(2'b{init:02b})) {name}_ff ("
        f".DIN({data}), .CLK({clock}), .EN(1'bx), .SR(1'bx), .CINY2(1'bx), "
        f".PINY2(1'bx), .DOUT({name}_q));"
    )
    view.counts["dff"] += 1


def recover(view):
    """Register all endpoints before resolving paths, including state feedback."""
    halves = list(_halves(view.tiles))
    for x, y, half, name, _, _, registered in halves:
        view.lines.append(f"wire {name}_comb;")
        view.drive((x, y, f"CPE.COMBOUT{half}_int"), f"{name}_comb")
        if registered:
            view.lines.append(f"wire {name}_q;")
            view.drive((x, y, f"CPE.DOUT{half}_int"), f"{name}_q")
    for x, y, half, name, fields, tables, registered in halves:
        _lut(view, x, y, half, name, fields, tables)
        if registered:
            _dff(view, x, y, half, name, fields)
            view.sites.append(("dff", x, y, half))
        elif not fields.get(f"C_RAM_O{half}", 0):
            view.counts["logic_lut"] += 1
            view.sites.append(("lut", x, y, half))
