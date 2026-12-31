"""Check real interfaces, inject one fault at a time and replay independent behavior."""
import argparse
from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ..mcu import firmware, generate, system, watchdog
from ..stage5.runner import edit
from ..stage6a.oracle import vectors_text
from ..stage8b.simulation.runner import events
from ..video import oracle, PORTS, SOURCES
from .layouts import exercise, HERE, TOOL, run


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


@contextmanager
def mutation(path, old, new):
    original = path.read_text()
    path.write_text(edit(original, old, new))
    try:
        yield
    finally:
        path.write_text(original)


def command(compiler, top):
    args = [compiler, top]
    for lib in sorted(top.parent.glob("*.xum")):
        if lib != top:
            args += ["--lib", lib]
    return args


def check(group, cmd, *markers):
    result = run([*TOOL, "check", HERE / (group + ".json"), "--compiler", *cmd],
                 status=int(bool(markers)))
    if not markers:
        return json.loads(result.stdout)
    detail = result.stderr.strip().replace(str(cmd[1].parent) + "/", "")
    if result.stdout or "E_WIRING:" not in detail or any(m not in detail for m in markers):
        raise ValueError(f"expected {markers}, got {detail}")
    return detail


def simulate(cmd, rows, fault=None):
    data = vectors_text(SimpleNamespace(vectors=rows))
    reply = run([*cmd, "--sim", "-"], input=data, status=int(bool(fault)))
    lines = reply.stdout.splitlines()
    if fault:
        n, pin, expected, actual = fault
        marker = f"sample {n} phase=after signal={pin} expected={expected} actual={actual}"
        if len(lines) != n-1 or f"E_MISMATCH: {marker} inputs=" not in reply.stderr:
            raise ValueError(f"expected {marker}, got {reply.stderr}")
        return marker
    if (len(lines) != len(rows)+1 or json.loads(lines[-1]) !=
            dict(status="ok", engine="interpreter", checked=len(rows), samples=len(rows))):
        raise ValueError("incomplete simulation")
    return len(rows)


def original(report):
    return dict(sources={Path(k).name: v for k, v in report["sources"].items()},
                checks=len(report["checked"]), complete=report["complete"])


def mcu(work, compiler):
    generate.materialize(work, "full")
    top = work / "Mcu.xum"
    cmd = command(compiler, top)
    clean = check("mcu", cmd)
    report = original(clean)
    wd = work / "ApbWatchdog.xum"
    leaf = [compiler, wd]
    wd_rows = watchdog.suite()[0]
    rows = system.trace("full", firmware.expected(True))
    # Address on the first changed APB access, before the bad alias forces an error.
    pins = rows[121][1]
    if [pins[k] for k in ("psel", "penable", "paddr")] != [1, 1, 0x1008]:
        raise ValueError("nonzero-offset probe not reached")
    report.update(samples=simulate(cmd, rows), watchdog=simulate(leaf, wd_rows))
    with mutation(top, "bridge.paddr & 15", "bridge.paddr & 7"):
        report["mask"] = check("mcu", cmd, "Mcu.local_addr", "Address.offset", "expected 15, got 7")
        report["mask_first"] = simulate(cmd, rows, (122, "pslverr", 0, 1))
    with mutation(wd, "expire | (cause & !clear)", "(expire | cause) & !clear"):
        report["priority"] = check("mcu", cmd, "Mcu.watchdog.cause", "ApbWatchdog.xum:36:")
        report["priority_first"] = simulate(leaf, wd_rows, (36, "wd_cause", 1, 0))
    with mutation(work / "ApbGpio.xum", "bit_at(pstrb, 1)", "bit_at(pstrb, 0)"):
        report["lane"] = check("mcu", cmd, "Mcu.gpio.d1", "bit_at", "ApbGpio.xum:17:")
    with mutation(top, "psel = select_watchdog,", "psel = select_gpio,"):
        report["select"] = check("mcu", cmd, "Mcu.watchdog.psel", "Mcu.select_watchdog",
                                 "Mcu.select_gpio", "ApbWatchdog.xum:")
    with mutation(top, "wd_reset = watchdog.wd_reset\n        drive wd_cause = watchdog.wd_cause",
                  "wd_reset = watchdog.wd_cause\n        drive wd_cause = watchdog.wd_reset"):
        report["swapped"] = check("mcu", cmd, "Mcu.wd_cause", "Mcu.watchdog.wd_reset",
                                  "Mcu.watchdog.wd_cause", "ApbWatchdog.xum:")
    if clean != check("mcu", cmd):
        raise ValueError("MCU not restored")
    return report


def migrate(source):
    source = edit(source, "let tag = cat(window.last_out, cat(window.top_y, window.left))",
                  """inst fields = Layout_Pixel(
            raw_word = stage.data_out, value_strength = limited,
            value_x = window.left, value_y = window.top_y, value_last = window.last_out
        )""")
    source = edit(source, "data_in = cat(tag, limited)", "data_in = fields.packed_word")
    for pin, expr in (("strength", "slice(stage.data_out, 7, 0)"), ("x", "slice(stage.data_out, 10, 8)"),
                      ("y", "slice(stage.data_out, 13, 11)"), ("last_out", "bit_at(stage.data_out, 14)")):
        source = edit(source, f"drive {pin} = {expr}", f"drive {pin} = fields.read_{pin.removesuffix('_out')}")
    return source


def video(work, compiler):
    for filename in SOURCES:
        path = Path(filename)
        (work / path.name).write_bytes(path.read_bytes())
    top = work / "VideoEdge.xum"
    cmd = command(compiler, top)
    clean = check("video", cmd)
    report = original(clean)
    rows = oracle.suite()[0]
    baseline = events(work, cmd, rows, PORTS[1])
    report["samples"] = len(rows)
    valid = "valid_in = window.valid_out,"
    for kind, old, new, markers in (
        ("missing", valid, "", ("E_PORT:", "missing inputs", "valid_in", "VideoEdge.stage")),
        ("direction", valid, "valid_out = window.valid_out,", ("E_PORT:", "has no input valid_out")),
        ("backpressure", "ready_out = stage.ready_in", "ready_out = ready_out",
         ("VideoEdge.window.ready_out", "Window.xum:", "VideoEdge.stage.ready_in", "next.xum:")),
        ("pack", "cat(window.top_y, window.left)", "cat(window.left, window.top_y)",
         ("VideoEdge.tag", "VideoEdge.window.top_y", "VideoEdge.window.left")),
        ("unpack", "drive x = slice(stage.data_out, 10, 8)", "drive x = slice(stage.data_out, 13, 11)",
         ("VideoEdge.x", "Pixel.x", "slice", "VideoEdge.xum:41:")),
        ("pixel", "slice(window.pixels, 47, 40)", "slice(window.pixels, 39, 32)",
         ("VideoEdge.e", "Patch.e", "slice")),
    ):
        with mutation(top, old, new):
            report[kind] = check("video", cmd, *markers)
    with mutation(top, "dx +% dy", "dx +% dx"):
        # Not part of a port or layout contract. It must still fail the frame oracle.
        check("video", cmd)
        diff = (19, "after", "strength", "00010000", "00000100")
        events(work, cmd, rows, PORTS[1], expected=diff)
        report["uncovered_gradient"] = diff
    if clean != check("video", cmd):
        raise ValueError("video not restored")
    top.write_text(migrate(top.read_text()))
    layout = work.parent / "Pixel.xum"
    if baseline != events(work, [*cmd, "--lib", layout], rows, PORTS[1]):
        raise ValueError("video changed after migration")
    report["migrated"] = dict(source=digest(top), layout=digest(layout),
                              events=2*len(rows), trace=sha256(baseline.encode()).hexdigest())
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--hardware", action="store_true", help="also synthesize layouts with Yosys")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    report = dict(compiler=digest(compiler), contracts={p.name: digest(p) for p in
                  (HERE / "video.json", HERE / "mcu.json")})
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        if args.hardware:
            report["yosys"] = run(["yosys", "-V"]).stdout.strip()
        report["layouts"] = exercise(work, compiler, args.hardware)
        for fn in (video, mcu):
            folder = work / fn.__name__
            folder.mkdir()
            report[fn.__name__] = fn(folder, compiler)
    if digest(compiler) != report["compiler"]:
        raise ValueError("compiler changed during replay")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
