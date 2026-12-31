"""Ordinary Xumi. Python only unrolls the chains, with the unexpanded idiom as a separate arm."""
from . import HERE


def pixels(n):
    for i in range(n):
        yield f"let pixel{i} = slice(src_data, {8*i+7}, {8*i})"
        if i == 0:
            yield "let lo0 = pixel0"
            yield "let hi0 = pixel0"
        else:
            yield f"let lo{i} = lo{i-1} < pixel{i} ? lo{i-1} : pixel{i}"
            yield f"let hi{i} = hi{i-1} > pixel{i} ? hi{i-1} : pixel{i}"
    yield f"let span = cat(lo{n-1}, hi{n-1})"
    yield "let delta = slice(span, 7, 0) -% slice(span, 15, 8)"
    yield "let level: uint[2] = delta == 0 ? 0 : (delta < 32 ? 1 : 2)"


def irq(n, compact):
    yield "let eligible = slice(src_data, N - 1, 0) & slice(src_data, 2 * N - 1, N)"
    if compact:
        yield "let picked = eligible ^ (eligible & (eligible -% 1))"
    else:
        yield "let unit: uint[N] = 1"
        for i in range(n):
            yield f"let active{i} = eligible & shl(unit, {i})"
            if i == 0:
                yield "let first0 = active0"
            else:
                yield f"let first{i} = first{i-1} != 0 ? first{i-1} : active{i}"
        yield f"let picked = first{n-1}"
    yield "let claim = cat(picked, eligible ^ picked)"
    yield ("let load: uint[2] = slice(claim, 2 * N - 1, N) == 0 ? 0 : "
           "(slice(claim, N - 1, 0) == 0 ? 1 : 2)")


def source(case, variant):
    if variant == "native-compact":
        return (HERE/"ClaimCompact.xum").read_text()
    if variant == "native":
        return (HERE/f"{case.name}.xum").read_text()
    n = case.params["N"]
    compact = variant == "compact"
    if case.name == "PatchRange":
        calc = pixels(n)
        data, status, iw, ow = "span", "level", "8 * N", "16"
    else:
        calc = irq(n, compact)
        data, status, iw, ow = "claim", "load", "2 * N", "2 * N"
    logic = "\n".join("        "+line for line in calc)
    bound = "" if compact else f" where N == {n}"
    return f"""module {case.name}[N: pos = {n}](
    in clk: clock, in rst: bit, in src_valid: bit, in src_data: uint[{iw}],
    out src_ready: bit, out dst_valid: bit, out dst_data: uint[{ow}],
    out dst_status: uint[2], in dst_ready: bit
){bound} {{
    sync rising(clk) reset high(rst) {{
        reg occupied: bit = 0
        reg saved: uint[{ow}] = 0
        reg status_q: uint[2] = 0
        let ready = !occupied | dst_ready
{logic}
        next occupied = ready ? src_valid : occupied
        next saved = (ready & src_valid) ? {data} : saved
        next status_q = (ready & src_valid) ? {status} : status_q
        drive src_ready = ready
        drive dst_valid = occupied
        drive dst_data = occupied ? saved : 0
        drive dst_status = occupied ? status_q : 0
    }}
}}
"""
