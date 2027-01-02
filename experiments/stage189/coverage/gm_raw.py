"""Cross-check GateMate timing records against decoded controls, not just net names."""
from dataclasses import asdict, replace

from experiments.stage181.native.connect import connections, selectors
from experiments.stage181.native.frames import unpack
from .links import require

# Physical port families from nextpnr's NOECC timing lookup. The numerical
# clock IDs in the raw file are distinct from the pin names in that lookup.
_A_PORT = {2: "DOA", 4: "ADDRA0", 6: "DIA", 8: "ENA", 10: "GLWEA", 12: "WEA"}


def _reject(reason, check, *args):
    try:
        check(*args)
    except ValueError as error:
        require(reason in str(error), error)
        return str(error)
    raise ValueError(f"accepted corrupt {reason}")


def _triple(row):
    return [row.min, row.typ, row.max]


def _ram_columns(ram, ps):
    # chip.get_timings() discards which clocks and edges a RAM entry references.
    width = ram.del_entry[14]
    require((width.key, width.edge1, width.edge2) == (4, 2, 0), "RAM width edge tags")
    require(_triple(width.time1) == [ps] * 3 and _triple(width.time2) == [0] * 3,
            "RAM width timing columns")
    clocks = [*range(1, 9), *range(329, 333)]
    rows = [(row.pins.i, row.pins.o_or_clk, row.entry_no) for row in ram.width[1:] if row.entry_no]
    require(ram.width[0].pins.i == len(clocks) and rows == [(0, pin, 14) for pin in clocks],
            "RAM width clock references")
    # DOA, ADDRA, DIA, ENA, GLWEA and WEA all use this same set. The
    # clock numbering cannot be derived from the order of die.py pins.
    controls = {}
    for index, pin in _A_PORT.items():
        paths = ram.iopath if index == 2 else ram.setuphold
        actual = {row.pins.i if index == 2 else row.pins.o_or_clk
                  for row in paths[1:] if row.entry_no == index}
        require(sorted(actual) == clocks, ("RAM clock coverage", index, actual))
        entry = ram.del_entry[index]
        tags = (1, 0, 0) if index == 2 else (2, 2, 2)
        require((entry.key, entry.edge1, entry.edge2) == tags, ("RAM port edge tags", pin))
        controls[pin] = dict(entry=index, **asdict(entry))
    return dict(noecc_width=asdict(width), port_a=controls, references=rows, physical_clock_id=None,
                high_ps=None, low_ps=None, reason="no edge code or physical pin legend")


def read_tables(database, tables):
    import timing

    results = {}
    for corner, width_ps, step_ps in (("best_spd", 273, 30), ("typ_spd", 359, 38), ("worst_spd", 485, 50)):
        path = database / "delay" / f"cc_{corner}_dly.dly"
        raw = timing.decompress_timing(path)
        ram = raw.FPGA_ram_del_1
        sample = _ram_columns(ram, width_ps)
        # Alter just one edge tag, then just the mapping of clock 329.
        entries = list(ram.del_entry)
        entries[14] = replace(entries[14], edge1=1)
        refs = list(ram.width)
        refs[9] = replace(refs[9], entry_no=13)
        rejected = [
            _reject("edge tags", _ram_columns, replace(ram, del_entry=entries), width_ps),
            _reject("clock references", _ram_columns, replace(ram, width=refs), width_ps),
        ]
        require(_ram_columns(ram, width_ps) == sample, "failed to restore RAM timing records")
        sample["rejected"] = rejected
        for key in ("in_delayline_per_stage", "out_delayline_per_stage"):
            delay = getattr(raw.timing_delays, key).val
            require(_triple(delay.rise) == _triple(delay.fall) == [step_ps] * 3, (corner, key))
            sample[key] = asdict(delay)
        # Only the two original STA corners have a flattened projection.
        if corner in tables:
            table = tables[corner]
            for index in (*_A_PORT, 14):
                suffix = {2: "IOPATH_2", 14: "WIDTH"}.get(index, f"SETUPHOLD_{index-3}")
                row = table["RAM_NOECC_" + suffix]
                entry = ram.del_entry[index]
                require(_triple(row.rise) == _triple(entry.time1) and _triple(row.fall) == _triple(entry.time2),
                        (corner, "flattened RAM timing", suffix))
            for key in ("in_delayline_per_stage", "out_delayline_per_stage"):
                require(asdict(table[key]) == sample[key], (corner, "flattened I/O step", key))
        results[corner] = sample
    return results


def _one_hot(value, pad):
    require(value.bit_count() == 1, (pad, "delay line must be one-hot", value))
    return value.bit_length()  # one-hot 1 means parameter zero, one physical stage


def _ram(control):
    require(control[2] == 0x23, ("RAM A0 clock selector", control[2]))
    require(control[19] & 7 == 0, ("RAM A0 inversion", control[19] & 7))
    require(control[3:5] == bytes(2) and control[9:11] == bytes([3, 3]), "RAM enable and write controls")
    require(control[14:18] == bytes([17, 0, 2, 0]), "RAM split TDP widths")
    require(control[18] == 0 and control[20] & 0x30 == 0, "RAM write mode, output register or ECC")
    return dict(selector=control[2], pin="CLOCK1", clock_edge="rising", enable="ENA[0]",
                write="GLWEA[0]", active="high", mask="WEA[9:0]", mode="TDP 2048x10 NO_CHANGE",
                ecc=False, registered_output=False, tap_ps=None, width="RAM_NOECC_WIDTH")


def _input(wiring, site, address, value):
    """Reverse libgm's IOES position and follow the selected die.py link."""
    import die

    tile, bit = divmod(address, 112 * 8)
    row, col = divmod(tile, 82)
    slot, index = divmod(bit - 72, 16)
    require(slot in (0, 1) and index < 12, ("IOES location", address))
    x, y = site["x"], site["y"]
    dx = x + slot if row in (0, 65) else x
    dy = y + slot if col in (0, 81) else y
    require(die.get_bitstream_tile(dx, dy) == (col, row) and die.is_edge_io(dx, dy),
            ("IOES pad mismatch", site["pad"], address))
    field = f"IOES.SB_IN_{index+1:02}"
    mux, = (m for m in selectors(die.get_tile_type(dx, dy))[field] if m.value == value)
    source = wiring.links[dx, dy, mux.src]
    tap = 1 + index % 2
    require(source == (x, y, f"IOSEL.IN{tap}"), ("IOES source", field, source))
    require(mux.delay == "del_dummy", ("changed IOES timing model", mux.delay))
    return dict(x=dx, y=dy, plane=index + 1, bit=address, value=value, iosel=tap, delay_ps=None)


def image_controls(image, case, pins, design, sites, routes, switches):
    import die

    packed, payloads = unpack(image)
    wiring, pads = connections()
    locations = {p.name: (p.x, p.y) for p in pads}
    active, rejected = {}, []
    for cell, site in zip(design, sites, strict=True):
        kind = cell["kind"]
        if kind not in ("input", "clock", "output"):
            continue
        pad = site["pad"]
        x, y = locations[pad]
        require((x, y) == (site["x"], site["y"]) and pad == pins[cell["name"]], ("pad", pad))
        col, row = die.get_bitstream_tile(x, y)
        start = (row * 82 + col) * 112
        # Read the selected direction from the delivered tile bytes.
        offset = start + (4 if kind == "output" else 6)
        value = int.from_bytes(packed[offset:offset+2], "little")
        stages = _one_hot(value, pad)
        require(stages == 1, ("unexpected delay parameter", pad, stages-1))
        active[cell["name"]] = dict(pad=pad, kind=kind, raw=value, stages=stages)
        if kind == "clock":
            require(pad == "IO_SB_A8" and packed[-22] & 15 == 0 and packed[-18] & 31 == 16,
                    "CLK0 to GLB0 bypass")
            require(wiring.links[die.PLL_X_POS, die.PLL_Y_POS, "CLKIN.CLK0"] == (x, y, "IOSEL.IN1"),
                    "CLK0 source")
            rejected.append(_reject("one-hot", _one_hot, value | 2, pad))
            require(_one_hot(value, pad) == stages, "clock delay recovery")
    memory = case == "masked_bank"
    pin_count, ioes_count = {
        "masked_bank": (55, 47), "pulse_count": (7, 12),
        "toll": (10, 9), "alarm": (10, 10),
    }[case]
    require(active.keys() == pins.keys() and len(pins) == pin_count, "incomplete GateMate pin set")
    inputs = []
    for ordinal, route in enumerate(routes):
        site = sites[route["from"]]
        if site["kind"] != "input":
            continue
        first = route["hops"][0]
        word = switches[first]
        address, value = divmod(word, 2)
        require((packed[address // 8] >> (address % 8)) & 1 == value, ("IOES image mismatch", first))
        decoded = _input(wiring, site, address, value)
        if not inputs:
            rejected.append(_reject("IOES source", _input, wiring, site, address, value ^ 1))
            require(_input(wiring, site, address, value) == decoded, "IOES recovery")
        inputs.append(dict(route=ordinal, pad=site["pad"], **decoded))
    require(len(inputs) == ioes_count, "missing IOES sinks")
    result = dict(pads=active, input_taps=inputs, rejected=rejected, clock_ball="N14",
                  clock_path=["IO_SB_A8", "IOSEL.IN1", "CLKIN.CLK0", "CLK_REF0", "GLBOUT.GLB0"],
                  external_window_ps=None, delay_in_buffer="unverified")
    require(len(payloads) == int(memory), "wrong RAM block count")
    if memory:
        (col, row), = payloads
        start = 82 * 66 * 112 + 27 * (row * 4 + col)
        control = packed[start:start+27]
        mode = _ram(control)
        x, y = 33 + 32 * col, 1 + 16 * row
        require(wiring.links[x, y, "RAM.CLOCK1"] == (die.PLL_X_POS, die.PLL_Y_POS, "GLBOUT.GLB0"),
                "RAM global source")
        clock, = (r for r in routes if r["to_pin"] == "CLK" and sites[r["to"]]["kind"] == "ram_hold_2048x10")
        sink = sites[clock["to"]]
        require((sink["x"], sink["y"]) == (x, y) and not clock["hops"]
                and sites[clock["from"]]["kind"] == "clock", "RAM clock sink")
        result["ram"] = dict(mode, site=sink["name"], control_hex=control.hex())
        for offset, mask, reason in ((2, 0x10, "clock selector"), (19, 4, "inversion")):
            altered = control.copy()
            altered[offset] ^= mask
            rejected.append(_reject(reason, _ram, altered))
            require(_ram(control) == mode, "RAM clock recovery")
    return result
