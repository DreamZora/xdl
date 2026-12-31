"""Incremental edits for an eight-strip panel with 16 PWM channels per strip."""

from pathlib import Path


def _stimuli(blanking):
    for offset in (1, 9):
        # Reset competes with a write. Load all columns, then let one whole
        # PWM period elapse in view, including after the last blanking pulse.
        for tick in range(37):
            column = (tick - 1) % 16
            levels = sum(((5 * column + 3 * row + offset) % 16) << (4 * row)
                         for row in range(8))
            inputs = dict(rst=int(tick == 0), write_en=int(tick <= 16),
                          column=column, levels=levels if tick else 0xffff_ffff)
            if blanking:
                inputs["blank"] = int(tick in (5, 11, 17, 19))
            yield inputs


def _oracle(step, full_scale, reroute, blanking):
    # Each code selects a whole-period bitmap. Index the bitmap by elapsed
    # time since reset, independently of the DUT's phase register.
    patterns = [(1 << width) - 1 for width in range(16)]
    if full_scale:
        patterns[15] = 0xffff
    destinations = (0, 6, 2, 3, 4, 5, 1, 7) if reroute else range(8)

    def observe(blank):
        pins = dict.fromkeys((f"row{i}" for i in range(8)), 0)
        if not blank:
            phase = (elapsed * step) % 16
            for col, word in enumerate(latest):
                for source, dest in enumerate(destinations):
                    level = (word >> (4 * source)) & 15
                    if patterns[level] & (1 << phase):
                        pins[f"row{dest}"] |= 1 << col
        return pins

    rows = []
    for inputs in _stimuli(blanking):
        blank = inputs.get("blank", 0)
        sample = {"inputs": inputs}
        if rows:
            sample["before"] = observe(blank)
        if inputs["rst"]:
            latest = [0] * 16
            elapsed = 0
        else:
            elapsed += 1
            if inputs["write_en"]:
                latest[inputs["column"]] = inputs["levels"]
        sample["expect"] = observe(blank)
        rows.append(sample)
    return rows


def _edit(files, name, old, new):
    text = files[name]
    if text.count(old) != 1:
        raise ValueError(f"expected a unique edit site for {old!r} in {name}")
    return {**files, name: text.replace(old, new)}


def _swap(files, a, b):
    for left, right in ((a, b), (b, a)):
        files = _edit(files, "top.xum", f"row{left} = band[{left}]",
                      f"row{left} = band[{right}]")
    return files


def snapshots():
    base = {name: Path(__file__).with_name(name).read_text(encoding="utf-8")
            for name in ("top.xum", "strip.xum", "lamp.xum")}

    def snapshot(name, files, **diagnostic):
        return dict(name=name, files=files, top="top.xum", dependency="strip.xum",
                    params={"STEP": step}, rows=rows, children=136, **diagnostic)

    step = 1
    rows = _oracle(step, full_scale=False, reroute=False, blanking=False)
    original = snapshot("baseline", base)
    yield original

    files = _edit(base, "lamp.xum", "phase < duty", "(phase < duty) | (duty == 15)")
    rows = _oracle(step, full_scale=True, reroute=False, blanking=False)
    yield snapshot("leaf", files)

    step = 3
    rows = _oracle(step, full_scale=True, reroute=False, blanking=False)
    yield snapshot("param", files)

    files = _swap(files, 1, 6)
    rows = _oracle(step, full_scale=True, reroute=True, blanking=False)
    yield snapshot("wire", files)

    for name in files:
        files = _edit(files, name, "in rst: bit,", "in rst: bit, in blank: bit,")
    for name in ("top.xum", "strip.xum"):
        files = _edit(files, name, "rst = rst,", "rst = rst, blank = blank,")
    files = _edit(files, "lamp.xum", "drive lit = ", "drive lit = blank ? 0 : ")
    rows = _oracle(step, full_scale=True, reroute=True, blanking=True)
    yield snapshot("port", files)

    broken = _edit(files, "lamp.xum", "load ? level", "load ? levle")
    yield snapshot("unknown", broken, error="E_NAME", primary="lamp.xum")
    yield snapshot("fixed", files)

    # At the third write, phase 9, column 0 has duties 7 and 10 in rows
    # 2 and 3. Only row 3 should retain bit 0; both have bit 1 set.
    yield snapshot("miswire", _swap(files, 2, 3), error="E_MISMATCH",
                   event=dict(index=4, phase="after", signal="row2", expected=2, actual=3))
    yield snapshot("rewired", files)
    yield {**original, "name": "restore"}
