"""Derive paired alternatives from the two runnable callers and the original array."""

from pathlib import Path

from ...stage92.mask.clients import edit

HERE = Path(__file__).resolve().parent
ARRAY = HERE.parents[1] / "stage94/xumi/array.xum"
TRIAL = (HERE / "Trial.xum").read_text()
ADMISSION = (HERE / "Admission.xum").read_text()


def arrays():
    # Retain the stage 94 column selector while changing only the dot product.
    plain = ARRAY.read_text()
    yield "original", plain
    function = TRIAL[TRIAL.index("    struct Cell"):TRIAL.index("    for c in C")]
    call = TRIAL[TRIAL.index("            let pair"):TRIAL.index("            let lane")]
    record = edit(plain, "    for c in C {\n        let b0", function + "    for c in C {\n        let b0")
    yield "record", edit(record, plain[plain.index("            let p["):plain.index("            let pick")], call)

    # N=7 bits at 7*col, or the same public word at 8*col on an internal bus.
    prep = TRIAL[TRIAL.index("    // Only"):TRIAL.index("    for r in R")]
    dense = edit(TRIAL, prep, "    let stride: uint[3] = 7\n    let offset = umul(col, stride)\n")
    dense = "".join(line for line in dense.splitlines(keepends=True) if "let lane" not in line)
    dense = edit(dense, "W = 8 * C", "W = 7 * C")
    yield "dense", edit(dense, "data = lanes", "data = totals")
    yield "aligned", TRIAL


def admissions():
    window = ADMISSION[ADMISSION.index("        inst window"):ADMISSION.index("        let decision")]
    plain = edit(ADMISSION, "import std.bits as bit_ops\n\n", "")
    yield "explicit", edit(plain, window, """        let fits = offset <= 10
        let part = fits ? slice(shr(data, offset), 2, 0) : 0
""")
    yield "component", ADMISSION


def faults(top):
    if top == "Trial":
        yield "swapped_rows", edit(TRIAL, "b0[c], b1[c]", "b1[c], b0[c]")
        yield "lost_tail", edit(TRIAL, "cat(col, padding)", "col == C - 1 ? 0 : cat(col, padding)")
        yield "alias", edit(TRIAL, "cat(col, padding)", "col > C - 1 ? 0 : cat(col, padding)")
    else:
        yield "partial", edit(ADMISSION, "let fits = window.valid", "let fits = offset <= 12")
        yield "shifted", edit(ADMISSION, "offset = offset)", "offset = offset +% 1)")
        yield "load_priority", edit(ADMISSION, "!load & offer", "offer")


def invalid(top):
    if top == "Trial":
        return edit(TRIAL, "pair[r][c].first", "dot(a0[r], a1[r], b0[c], b1[c]).first"), "first"
    return edit(ADMISSION, "decision.present", "evaluate(live, fits, part, key).present"), "present"
