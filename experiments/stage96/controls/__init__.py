"""Fixed handwritten designs and a separate, flat Xumi generator."""
from pathlib import Path

MANUAL = {
    "sum_tree": dict(N=5, W=3),
    "crossbar": dict(N=5, M=3, W=7, L=1, K=3),
    "pipeline": dict(N=3, W=8),
}


def _field(pin, i, width):
    return f"slice({pin}, {(i + 1) * width - 1}, {i * width})"


def _sum_tree(N, W):
    levels = max(1, (N - 1).bit_length())
    yield f"module sum_tree(in words: uint[{N * W}], out total: uint[{W + levels}]) {{"
    if N == 1 or N & (N - 1):
        yield "    let zero: bit = 0"
    row = [f"word{i}" for i in range(N)]
    for i, name in enumerate(row):
        yield f"    let {name} = {_field('words', i, W)}"
    # Each level adds one bit. An unpaired item grows by zero extension.
    for level in range(levels):
        merged = []
        for i in range(0, len(row), 2):
            name = f"sum_{level}_{i // 2}"
            expr = (f"{row[i]} +& {row[i + 1]}" if i + 1 < len(row)
                    else f"cat(zero, {row[i]})")
            yield f"    let {name} = {expr}"
            merged.append(name)
        row = merged
    yield f"    drive total = {row[0]}"
    yield "}"


def _crossbar(N, M, W, L, K):
    if L not in (1, 2) or K < (N - 1).bit_length():
        raise ValueError("crossbar requires L = 1 or 2 and K >= bits(N - 1)")
    yield "module crossbar("
    yield f"    in words: uint[{N * W}], in indices: uint[{M * K}],"
    yield f"    out picked: uint[{M * W}], out hit: uint[{M}]"
    yield ") {"
    for i in range(N):
        pos = i if L == 1 else N - 1 - i
        yield f"    let word{i} = {_field('words', pos, W)}"
    for j in range(M):
        yield f"    let index{j} = {_field('indices', j, K)}"
        pick = "0"
        for i in reversed(range(N)):
            mux = f"pick_{j}_{i}"
            yield f"    let {mux} = index{j} == {i} ? word{i} : {pick}"
            pick = mux
        # A full code space cannot represent N in K bits for the comparison.
        valid = "1" if N.bit_length() > K else f"index{j} < {N} ? 1 : 0"
        yield f"    let valid{j}: uint[1] = {valid}"
        if j:
            yield f"    let data{j} = cat({pick}, data{j - 1})"
            yield f"    let mask{j} = cat(valid{j}, mask{j - 1})"
        else:
            yield f"    let data0 = {pick}"
            yield "    let mask0 = valid0"
    yield f"    drive picked = data{M - 1}"
    yield f"    drive hit = mask{M - 1}"
    yield "}"


def _pipeline(N, W):
    yield "module pipeline("
    yield f"    in clk: clock, in rst: bit, in flush: bit, in stop: uint[{N}],"
    yield "    sink src: Link, source dst: Link"
    yield ") {"
    yield f"    interface Link {{ out data: uint[{W}], out valid: bit, in ready: bit }}"
    yield "    sync rising(clk) reset high(rst) {"
    for i in range(N):
        prev = "src" if i == 0 else f"u{i - 1}.dst"
        back = "dst" if i == N - 1 else f"u{i + 1}.src"
        yield f"        inst u{i} = slot[W = {W}](clk = clk, rst = rst, flush = flush, stop = bit_at(stop, {i}),"
        yield f"            src.data = {prev}.data, src.valid = {prev}.valid, dst.ready = {back}.ready)"
    yield "        drive src.ready = u0.src.ready"
    yield f"        drive dst.data = u{N - 1}.dst.data"
    yield f"        drive dst.valid = u{N - 1}.dst.valid"
    yield "    }"
    yield "}"


def sources(top, params, manual=False):
    """Return only the sized top. Supply slot.xum separately for the pipeline."""
    if top not in MANUAL or params.keys() != MANUAL[top].keys():
        raise ValueError(f"unexpected module or parameters: {top} {params}")
    if any(type(v) is not int or v <= 0 for v in params.values()):
        raise ValueError("expected positive integer dimensions")
    filename = f"{top}.xum"
    if manual:
        if params != MANUAL[top]:
            raise ValueError(f"handwritten {top} has fixed dimensions {MANUAL[top]}")
        return {filename: Path(__file__).with_name(filename).read_text()}
    if params["N"] * params.get("M", 1) > 65536:
        raise ValueError("external generation exceeds 65,536 coordinates")
    generate = {"sum_tree": _sum_tree, "crossbar": _crossbar, "pipeline": _pipeline}
    return {filename: "\n".join(generate[top](**params)) + "\n"}
