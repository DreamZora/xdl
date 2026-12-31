"""The existing F15 inputs with a specified empty table and a read-valid bit."""
from ..round2.widths.hardware import ram_vectors
from ..stage5.runner import edit
from ..stage8b.storage.oracle import word
from . import HERE


def source(typed, high, primed):
    text = (HERE / "Ram.xum").read_text()
    if primed:
        text = edit(text, " depth D init EMPTY", " depth D")
    if typed:
        text = edit(text, "write seen(0, 1, re)\n        write cells(waddr, re ? 128 : 127,",
                    "let chosen: uint[W] = re ? 128 : 127\n"
                    "        write seen(0, 1, re)\n        write cells(waddr, chosen,")
    return edit(text, "? 128 :", f"? {high} :")


def images(work, primed):
    options = []
    for tag in ("COLD",) if primed else ("COLD", "EMPTY"):
        name = tag.lower() + ".hex"
        (work / name).write_bytes((HERE / name).read_bytes())
        options.extend(["--image", f"{tag}={name}"])
    return options


def defined_rows(case, high, primed):
    """Model visibility directly, without using the synthesized valid bit."""
    full = (1 << case.width) - 1
    cells = [None if primed else 0] * case.depth
    result = 0
    for i, row in enumerate(ram_vectors(case, high, primed), 1):
        pins = row["inputs"]
        before = dict(q=word(result, full))
        if pins["rst"]:
            result = 0
        else:
            r, w = pins["raddr"], pins["waddr"]
            if pins["re"]:
                result = cells[r] if r < case.depth else 0
                if result is None:
                    raise ValueError("read before the table was primed")
            if pins["we"] and w < case.depth:
                mask = pins["mask"]
                if cells[w] is None and mask != full:
                    raise ValueError("incomplete priming write")
                old = 0 if mask == full else cells[w]
                data = high if pins["re"] else 127
                cells[w] = (old & ~mask) | (data & mask)
        expected = dict(inputs=pins, before=before, after=dict(q=word(result, full)))
        # Every observation must now match a complete word. In addition, prove
        # that no previously specified bit changed, including subsequent resets.
        for phase in ("before", "after"):
            if row[phase] is not None:
                original = row[phase]["q"]
                if (expected[phase]["q"]["value"] ^ original["value"]) & original["known"]:
                    raise ValueError(f"changed historical output at {i} {phase}")
        yield expected
