"""F15. Compare exact local type contexts, explicitly sized literals and hints."""
import json
import re

from ...stage7a.runner import invoke, success


# Expected failures refer to a specific source token, not merely a nonzero exit.
# A typed mux passes its result type into nested branches. Binary operands
# remain independent: comparing to a bit cannot fix the width of two numbers.
CASES = (
    ("untyped", "v = cond ? 128 : 127", "E_TYPE", "?"),
    ("local", "v: uint[W] = cond ? 128 : 127", "", ""),
    ("literal", "v = cond ? 128u8 : 127", "", ""),
    ("branches", "v: uint[W] = cond ? 0 : cond ? 127 : 255", "", ""),
    ("outer", "v = cond ? 0u8 : cond ? 127 : 255", "E_TYPE", "?"),
    ("inner", "v = cond ? 0 : cond ? 127 : 255u8", "", ""),
    ("wrap", "v = 255u8 +% 1", "", ""),
    ("wrap_context", "v: uint[8] = 255 +% 1", "E_TYPE", "+%"),
    ("condition", "v: uint[8] = (1 == 2) ? 1 : 0", "E_TYPE", "=="),
    ("wide_sum", "v: uint[8] = 255u8 +& 1", "E_TYPE", "+&"),
    ("overflow_local", "v: uint[8] = cond ? 0 : 256", "E_RANGE", "256"),
    ("overflow_literal", "v = cond ? 0 : 256u8", "E_RANGE", "256u8"),
    ("narrow", "v: uint[8] = 1u7", "E_TYPE", "1u7"),
    ("mismatch", "v = cond ? 1u8 : 2u9", "E_TYPE", "?"),
    ("wrong_kind", "v: bit = 1u1", "E_TYPE", "1u1"),
    ("bad_bit", "v: bit = 2", "E_RANGE", "2"),
    ("nonconstant", "v: uint[cond] = 0", "E_CONST", "cond"),
    ("not_width", "v: uint[8u8] = 0", "E_CONST", "8u8"),
    ("zero_width", "v = 0u0", "E_RANGE", "0u0"),
    ("too_wide", "v = 1u18446744073709551616", "E_RANGE", "1u18446744073709551616"),
    ("separator", "v = 2_55u8", "", ""),
    ("before_suffix", "v = 2_u8", "E_SYNTAX", "2_u8"),
    ("empty_suffix", "v = 25u", "E_SYNTAX", "25u"),
    ("unsigned_only", "v = 1s8", "E_SYNTAX", "1s8"),
    ("unit", "v = 1us", "E_SYNTAX", "1us"),
    ("suffix_expr", "v = 1uW", "E_SYNTAX", "1uW"),
)


def probe(binding):
    return ("module P[W: pos = 8](in cond:bit, out q:uint[W]) {\n"
            f"    let {binding}\n    drive q = v\n}}\n")


def advice(diagnostic):
    """Suggest a route supported by the original compiler, without guessing a width."""
    if diagnostic["code"] != "E_TYPE":
        return None
    if "cannot infer width of two untyped operands" in diagnostic["message"]:
        if diagnostic["token"] == "?":
            return "Bind the selection at a typed destination or use a typed branch."
        return "Give an operand a hardware type. The result alone cannot type the pair."
    return None

def rejection(result, source):
    match = re.fullmatch(r"input.xum:(\d+):(\d+): (E_\w+): (.+) \(end column (\d+)\)\n",
                         result.stderr)
    if result.returncode != 1 or result.stdout or not match:
        raise ValueError(f"expected located rejection, got {result.stderr[:320]}")
    line, start, code, message, end = match.groups()
    line, start, end = int(line), int(start), int(end)
    token = source.splitlines()[line-1][start-1:end-1]
    return dict(line=line, column=start, end_column=end, code=code, token=token, message=message)


def compare(work, original, candidate):
    results = {}
    for name, binding, code, token in CASES:
        source = probe(binding)
        (work / "input.xum").write_text(source)
        args = ["input.xum", "--emit", "ir"]
        previous = rejection(invoke(work, [original, *args]), source)
        item = dict(binding=binding, original=previous, hint=advice(previous))
        result = invoke(work, [candidate, *args])
        if code:
            d = rejection(result, source)
            if (d["code"], d["token"], d["line"]) != (code, token, 2):
                raise ValueError(f"{name}: unexpected diagnostic {d}")
            if name == "outer" and d["column"] != source.splitlines()[1].rindex("?")+1:
                raise ValueError("reported the wrong nested selection")
            item["candidate"] = d
        else:
            ir = json.loads(success(result))
            wire = ir["signals"]["v"]
            if (wire["role"], wire["type"]) != ("wire", "uint[8]"):
                raise ValueError(f"{name}: wrong local type or state")
            item["candidate"] = "uint[8]"
        results[name] = item
    return results
