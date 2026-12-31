"""Composition audit for the two XDL 1.0.1 builds."""

from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "fixture"
TOP = "Top.xum"
STAGE = "blocks/demo/Stage.xum"
REG = "storage/parts/Register.xum"
ENTRY = "storage/parts/regbank.xum"

WORD = "struct Word { valid:bit, data:uint[W] }"
LINK = "interface Link { out data:uint[W], out valid:bit, in ready:bit }"
FIELDS = "a.data=d[i], a.valid=v[i], b.ready=back[i]"


def cases(TOP, STAGE, REG, ENTRY, stub):
    MUTATIONS = {
        "private_member": (
            ENTRY, "export Register", f'export Stub from "{stub}" private Register'
        ),
        "foreign_function": (STAGE, "r:Word=bank.q", "r:Word=choose(b.ready,bank.q,bank.q)"),
        "missing_local_record": (STAGE, WORD, ""),
        "qualified_record": (STAGE, "let r:Word", "let r:R.Word"),
        "different_layout": (REG, WORD, "struct Word { data:uint[W], valid:bit }"),
        "different_name": (REG, "Word", "Packet"),
        "record_field": (STAGE, "out data:uint[W]", "out data:Word"),
        "whole_port": (TOP, FIELDS, "a=src, b.ready=back[i]"),
        "wrong_direction": (TOP, FIELDS, FIELDS + ", a.ready=dst.ready"),
        "flat_port": (TOP, "a.valid=v[i]", "a_valid=v[i]"),
        "width_mismatch": (TOP, "P.Stage[W=W]", "P.Stage[W=W+1]"),
        "self_loop": (TOP, "u[i+1].a.ready", "u[i].a.ready"),
        "generated_state": (TOP, "for i in N {", "for i in N { reg slot[i]:bit=0"),
        "type_order": (STAGE, WORD + "\n    " + LINK, LINK + "\n    " + WORD),
        "same_width_error": (TOP, "b.ready=dst.ready", "b.ready=src.valid"),
        "interface_name": (STAGE, "Link", "Local"),
    }

    # Match the first source token independently of the stored diagnostic transcript.
    REJECTIONS = {
        "missing_root": ("E_IMPORT", STAGE, 1, "parts.regbank"),
        "collision": ("E_LIBRARY", STAGE, 1, "parts.regbank"),
        "private_member": ("E_VISIBILITY", STAGE, 6, "R.Register"),
        "foreign_function": ("E_CALL", STAGE, 8, "choose"),
        "missing_local_record": ("E_SYNTAX", STAGE, 8, "Word"),
        "qualified_record": ("E_SYNTAX", STAGE, 8, "R"),
        "different_layout": ("E_TYPE", STAGE, 7, "Word"),
        "different_name": ("E_TYPE", STAGE, 7, "Word"),
        "record_field": ("E_INTERFACE", STAGE, 4, "Word"),
        "whole_port": ("E_PORT", TOP, 14, "a"),
        "wrong_direction": ("E_PORT", TOP, 14, "a.ready"),
        "flat_port": ("E_PORT", TOP, 14, "a_valid"),
        "width_mismatch": ("E_TYPE", TOP, 14, "d"),
        "self_loop": ("E_COMB_LOOP", TOP, 13, "u"),
        "generated_state": ("E_SYNTAX", TOP, 8, "reg"),
        "type_order": ("E_SYNTAX", STAGE, 4, "struct"),
        "zero": ("E_PARAM", TOP, 2, "N"),
    }
    return MUTATIONS, REJECTIONS


MUTATIONS, REJECTIONS = cases(TOP, STAGE, REG, ENTRY, "Stub.xum")


def vectors(width):
    mask = (1 << width) - 1
    stalled = False
    for i, (reset, ready, valid) in enumerate([
        (1, 1, 1), (0, 1, 1), (0, 0, 1), (0, 1, 1), (0, 1, 0),
        (0, 0, 0), (0, 1, 1), (0, 1, 1), (1, 0, 1), (0, 1, 1),
        (0, 1, 0), (0, 1, 1), (0, 1, 1), (0, 0, 1), (0, 1, 1),
    ]):
        if not stalled:
            data = (i * 5) & mask
            if i == 6:
                data = mask
        yield dict(rst=reset, dst_ready=ready, src_valid=valid, src_data=data)
        stalled = valid and not (ready or reset)


def expected(n, w, wrong=False):
    # A global clock enable shifts every word, including invalid payload bits.
    pipe = [(0, 0)] * n
    mirror = 0

    def outputs(ready):
        valid, data = pipe[-1]
        return dict(src_ready=ready, dst_valid=valid, dst_data=data, mirror_data=mirror)

    for i, row in enumerate(vectors(w), 1):
        ready, valid, data = row["dst_ready"], row["src_valid"], row["src_data"]
        before = outputs(ready) if i > 1 else None
        if row["rst"]:
            pipe = [(0, 0)] * n
            mirror = 0
        else:
            if ready:
                pipe = [(valid, data), *pipe[:-1]]
            if (valid if wrong else ready):
                mirror = (valid << w) | data
        yield dict(sample=i, before=before, after=outputs(ready))
    yield dict(samples=i, checked=0, engine="interpreter", status="ok")
