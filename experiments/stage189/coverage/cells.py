"""Read CCGM1A1/FBGA324 cell arcs directly from one Peppercorn 1.15 speed corner.

Source: prjpeppercorn c9fbd13c, gatemate/{chip,die,timing}.py and cc_*_spd_dly.dly.
This host-side check does not read the implementation's timing table.
"""


def _values(row):
    return row.min, row.typ, row.max


def bounds(table, name):
    """Envelope both transitions and all three samples in this corner, in ps."""
    arc = table.get(name)
    if arc is None:
        return None
    samples = _values(arc.rise) + _values(arc.fall)
    if 123456 in samples or min(samples) <= 0:
        return None
    # GLBOUT in worst_spd has reversed min/typ/max; do not silently drop
    # the largest observation or assume that names imply sorted values.
    return [min(samples), max(samples)]


def reversed_bounds(table):
    """Return the actual source columns for nonmonotonic timing entries."""
    result = {}
    for name, arc in table.items():
        for edge, row in (("rise", arc.rise), ("fall", arc.fall)):
            samples = _values(row)
            if 123456 not in samples and list(samples) != sorted(samples):
                result.setdefault(name, {})[edge] = list(samples)
    return result


def _series(table, *names):
    parts = [bounds(table, name) for name in names]
    if None not in parts:
        return [sum(values) for values in zip(*parts)]


def _limit(table, name, *, second=False):
    # A signed constraint (unlike propagation) can be zero or negative.
    entry = table.get(name)
    if entry is not None:
        samples = _values(entry.fall if second else entry.rise)
        if 123456 not in samples:
            return max(samples)


def _capture(result, pin, forwarding, setup, hold):
    if forwarding is None:
        return
    # A setup check uses the latest arrival at the internal D; the hold
    # check is limited by the earliest possible change at that same pin.
    early, late = forwarding
    if setup is not None:
        result["setup"][pin] = setup + late
    if hold is not None:
        result["hold"][pin] = hold - early


def _logic(table, half, registered):
    first = 5 if half == 1 else 1
    if not registered:
        inputs = {}
        for i in range(2):
            pair = bounds(table, f"_ARBLUT_IN{first+i}_OUT{half}")
            if pair is not None:
                inputs[f"I{i}"] = {"O": pair}
        return {"comb": inputs}
    result = {"tcq": {}, "setup": {}, "hold": {}}
    forward = bounds(table, f"_SEQ_IN{first}_FF{half}_D")
    _capture(result, "D", forward, _limit(table, "del_Setup_D_L"), _limit(table, "del_Hold_D_L"))
    # The CLK-to-FF record already incorporates the intrinsic launch delay.
    tcq = _series(table, f"_SEQ_CLK_FF{half}_Q", f"Q{half}_OUT{half}")
    if tcq is not None:
        result["tcq"]["Q"] = tcq
    return result


def _bridge(half):
    return {1: "_ARBLUT_IN5_RAM_O1", 2: "_ARBLUT_IN1_RAM_O2"}[half]


# Logical addresses in the legacy CCGM1A1 frame map, before packet headers.
_RAM_BASE = 82 * 66 * 112 * 8
_CLOCK_BASE = _RAM_BASE + 32 * (27 + 5120) * 8


def _word(site, address, size):
    """Read a fixed field written explicitly, including zero-valued selectors."""
    bits = {w >> 1: w & 1 for w in site["writes"]}
    if any(address + bit not in bits for bit in range(size)):
        raise ValueError(f"{site['name']}: missing configuration field at bit {address}")
    return sum(bits[address + bit] << bit for bit in range(size))


def _memory(table, site):
    import die

    x, y = site["x"], site["y"]
    if not die.is_ram_u(x, y):
        raise ValueError(f"missing upper RAM anchor at {(x, y)}")
    # libgm's 27-byte control record must describe split A0, direct GLB0,
    # 10-bit read/write, no output register, no ECC and no clock inversion.
    block = 4 * ((y - 1) // 16) + (x - 33) // 32
    address = _RAM_BASE + 27 * 8 * block
    record = bytearray(27)
    for write in site["writes"]:
        bit = (write >> 1) - address
        if 0 <= bit < 27 * 8:
            record[bit // 8] |= (write & 1) << (bit % 8)
    if {i: b for i, b in enumerate(record) if b} != {2: 0x23, 9: 3, 10: 3, 14: 17, 16: 2, 25: 5}:
        raise ValueError(f"{site['name']}: unsupported A0 configuration")
    links = {p.name: p.pin_num for p in die.get_pins_constraint(die.get_tile_type(x, y), "RAM", "RAM")}
    # Active half 0, A port, 10-bit words. ADDRA0[6] is tied low.
    inputs = {"EN": ("ENA[0]", 5), "WE": ("GLWEA[0]", 7)}
    for i, addr in enumerate((4, 5, *range(7, 16))):
        inputs[f"A{i}"] = (f"ADDRA0[{addr}]", 1)
    for i in range(10):
        inputs[f"D{i}"] = (f"DIA[{i}]", 3)
        inputs[f"M{i}"] = (f"WEA[{i}]", 9)

    result = {"setup": {}, "hold": {}, "tcq": {}}
    for pin, (physical, group) in inputs.items():
        arc = f"RAM_NOECC_SETUPHOLD_{group}"
        forward = bounds(table, _bridge(links[physical]))
        # convert_ram_delay stores SETUP as time1 and HOLD as time2.
        _capture(result, pin, forward, _limit(table, arc), _limit(table, arc, second=True))
    for i in range(10):
        half = links[f"DOA[{i}]"]
        tcq = _series(table, "RAM_NOECC_IOPATH_2", "del_special_RAM_I",
                      f"_ARBLUT_RAM_I{half}_OUT{half}")
        if tcq is not None:
            result["tcq"][f"Q{i}"] = tcq
    return result


def _io(table, site):
    import die

    x, y = site["x"], site["y"]
    if not die.is_gpio(x, y):
        raise ValueError(f"missing physical I/O site at {(x, y)}")
    if site["kind"] == "output":
        links = die.get_pins_constraint(die.get_tile_type(x, y), "IOSEL", "IOSEL")
        half, = (link.pin_num for link in links if link.name == "OUT1")
        delay = _series(table, _bridge(half), "io_sel_OUT1_GPIO_OUT", "del_OBF")
        return {"comb": {"I": {"PAD": delay}} if delay is not None else {}}

    if site["kind"] == "clock":
        # Only W2.A8..5 reach the four physical CLKIN sources. No other
        # unregistered input can be substituted for a reference clock.
        pad = die.get_io_name(x, y)
        if (pad.bank != "W2" or pad.port != "A" or pad.num not in (5, 6, 7, 8)
                or site["pad"] != f"IO_SB_A{pad.num}"):
            raise ValueError(f"not a dedicated clock pad: {site['pad']}")
        source = 8 - pad.num
        if _word(site, _CLOCK_BASE, 4) != source or _word(site, _CLOCK_BASE + 32, 5) != 0x10:
            raise ValueError(f"{site['name']}: wrong CLKIN selection, inversion or GLB0 mode")
        delay = _series(table, "del_IBF", "io_sel_GPIO_IN_IN1", f"clkin_CLK{source}_CLK_REF0",
                        "glbout_CLK_REF_OUT0_GLB0")
    else:
        # The pack aliases both IOSEL taps to a single physical output net.
        # A partial table cannot establish bounds on both taps.
        taps = [_series(table, "del_IBF", f"io_sel_GPIO_IN_IN{i}") for i in (1, 2)]
        delay = None if None in taps else [min(a[0] for a in taps), max(a[1] for a in taps)]
    return {"comb": {"PAD": {"O": delay}} if delay is not None else {}}


def build(table, site):
    """Return only characterized arcs for a placed legacy site, in ps."""
    import die

    kind = site["kind"]
    if kind in ("input", "output", "clock"):
        return _io(table, site)
    if kind == "ram_hold_2048x10":
        return _memory(table, site)
    if kind not in ("lut", "dff"):
        raise ValueError(f"unrecognized CCGM1A1 site mode: {kind}")

    # C_O1 and C_O2 occupy bits 59..60 and 61..62 of each 80-bit CPE.
    # Check which mux is *programmed*, including explicit zero writes.
    info = die.get_tile_info(0, site["x"], site["y"])
    base = (82 * info.bit_y + info.bit_x) * 896 + (info.prim_index - 1) * 80
    fields = {write // 2 - base: write % 2 for write in site["writes"]}
    expected = 1 if kind == "lut" else 0
    half, = (h for h in (1, 2) if fields.get(57 + 2 * h) == fields.get(58 + 2 * h) == expected)
    if kind == "dff" and _word(site, base + 64, 2) != 2:
        raise ValueError(f"{site['name']}: expected a non-inverted clock")
    if not site["name"].endswith("_L" if half == 1 else "_U"):
        raise ValueError(f"CPE selection disagrees with {site['name']}")
    return _logic(table, half, kind == "dff")


def verify(table, corner):
    """Independent values from the two raw 1.15 speed files; catch swapped corners."""
    anchors = {
        # lower/upper FF: (setup, hold, tcq), LUT I0, RAM DOA, RAM WEA setup/hold.
        "best_spd": ((265, -108, [201, 250]), (337, -165, [198, 245]),
                     [234, 275], [260, 302], [1265, 1722], (714, 424)),
        "worst_spd": ((520, -226, [393, 475]), (654, -321, [384, 463]),
                      [453, 548], [508, 609], [2251, 3020], (1356, 654)),
    }
    lower, upper, lut1, lut2, tcq, mask = anchors[corner]
    glb0 = [1460, 1475] if corner == "best_spd" else [2393, 2436]
    if bounds(table, "glbout_CLK_REF_OUT0_GLB0") != glb0:
        raise ValueError(f"{corner}: unexpected GLB0 timing envelope")
    for half, ff, lut in ((1, lower, lut1), (2, upper, lut2)):
        cell = _logic(table, half, True)
        values = (cell["setup"].get("D"), cell["hold"].get("D"), cell["tcq"].get("Q"))
        if values != ff or _logic(table, half, False)["comb"].get("I0", {}).get("O") != lut:
            raise ValueError(f"{corner}: unexpected CPE timing on half {half}: {values}")
    check = "RAM_NOECC_SETUPHOLD_9"
    if (bounds(table, "RAM_NOECC_IOPATH_2") != tcq
            or (_limit(table, check), _limit(table, check, second=True)) != mask):
        raise ValueError(f"{corner}: unexpected A0 non-ECC timing")
