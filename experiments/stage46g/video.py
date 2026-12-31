"""Keep the original video front end. Replace one explicit stage at a time."""
from pathlib import Path

from ..evidence import read_bytes
from ..stage5.runner import edit
from ..stage22.project import definition
from ..stage46a.projects import IMPORT
from . import REVISION
from .bus import span
from .raster import edge_case, mask_case

SOURCES = (Path("examples/video/VideoEdge.xdl"), Path("examples/window/Window.xdl"),
           Path("examples/elastic/next.xdl"))
VARIANTS = {"VideoEdge": ("base", "delay"),
            "EdgeMask": ("base", "skid", "join", "fork", "all")}


def mask(src, variant):
    children = dict(filter="VideoEdge")
    if variant in ("skid", "all"):
        children["limits"] = definition("queues", "XSkid", W=8)
        src = span(src, "reg blocked", "reg got_pixel")
        src = span(src, "let level =", "// Pair", """        let level = limits.data_out
        let level_valid = limits.valid_out
        let can_accept = limits.ready_in

""")
        src = edit(src, "inst filter =", """inst limits = Q.XSkid[W = 8](clk = clk, rst = rst,
            valid_in = valid_limit, data_in = threshold, ready_out = take_level)
        inst filter =""")
        src = span(src, "next blocked", "next got_pixel")
    if variant in ("join", "all"):
        children["match"] = definition("queues", "XJoin2", A=15, B=8)
        src = span(src, "reg got_pixel", "reg send_gray")
        src = span(src, "let complete =", "inst ", """        inst match = Q.XJoin2[A = 15, B = 8](clk = clk, rst = rst,
            valid_a = filter.valid_out, data_a = point, valid_b = level_valid, data_b = level,
            ready_out = space)
        let complete = match.valid_out
        let consume = complete & space
        let take_pixel = match.ready_a
        let take_level = match.ready_b
        let gradient = slice(match.data_out, 22, 8)
        let cutoff = slice(match.data_out, 7, 0)

""")
        src = span(src, "next got_pixel", "next send_gray")
    if variant in ("fork", "all"):
        children["display"] = definition("queues", "XFork2", W=16)
        src = span(src, "reg send_gray", "let keep_gray")
        src = span(src, "let keep_gray", "let point", "        let space = display.ready_in\n")
        src = span(src, "let bit_pixel", "let gray_valid", """        // Share the coordinate tag, then qualify each copy independently.
        inst display = Q.XFork2[W = 16](clk = clk, rst = rst, valid_in = complete,
            data_in = cat(gradient, above), ready_a = ready_gray, ready_b = ready_mask)
""")
        src = span(src, "let gray_valid", "next ", """        let gray_valid = display.valid_a
        let mask_valid = display.valid_b
        let gray_word = slice(display.data_a, 15, 1)
        let mask_word = cat(slice(display.data_b, 15, 9), bit_at(display.data_b, 0))

""")
        src = span(src, "next send_gray", "drive ready_pixel")
    return (src if variant == "base" else IMPORT + src), children


def sobel(src):
    src = edit(src, "ready_out = stage.ready_in", "ready_out = !stage.valid_out | ready_out")
    src = edit(src, "inst stage = Elastic[W = 15](", "inst stage = Q.XDelay[W = 15, N = 1](")
    src = edit(src, "limited), ready_out = ready_out", "limited), advance = !stage.valid_out | ready_out")
    return IMPORT + src


def project(work, top, variant):
    replace = variant in ("delay", "all")
    window = "Window$W$7$H$5$P$8"
    stage = definition("queues", "XDelay", W=15, N=1) if replace else "Elastic$W$15"
    graph = {"VideoEdge": dict(window=window, stage=stage), window: {}, stage: {}}
    args = [top + ".xdl"]
    for path in SOURCES[:2] if replace else SOURCES:
        if path.name != args[0]:
            args.extend(["--lib", path.name])
        src = read_bytes(REVISION, path).decode()
        if replace and path.stem == "VideoEdge":
            src = sobel(src)
        (work / path.name).write_text(src)
    if top == "EdgeMask":
        text, children = mask(read_bytes(REVISION, "experiments/stage46g/EdgeMask.xdl").decode(), variant)
        (work / args[0]).write_text(text)
        graph[top] = children
        graph.update({v: {} for v in children.values() if v not in graph})
        case, stats = mask_case()
    else:
        case, stats = edge_case()
    return case, args, graph, {}, stats
