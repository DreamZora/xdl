"""Expected consumers from the fixture equations, before reading compiler output."""

import os
from dataclasses import dataclass
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parent
EXAMPLES = ROOT.parents[1] / "examples"
XUMI = Path(os.environ.get("XUMI_COMPILER", "target/release/xumi")).resolve()


@dataclass(frozen=True)
class Reset:
    pin: str
    clock: str
    # Paths and widths exclude generated reset-release chains.
    registers: dict[str, int]
    mode: str = "sync"
    high: bool = True
    edge: str = "rising"


@dataclass
class Case:
    sources: dict[str, str]
    domains: dict[str, Reset]
    extra_pins: tuple[str, ...] = ()

    def command(self, work, compiler=XUMI):
        files = iter(self.sources)
        command = [compiler, next(files)]
        for lib in files:
            command.extend(["--lib", lib])
        for name, source in self.sources.items():
            (work / name).write_text(source)
        return command


def read(name):
    return (ROOT / f"{name}.xum").read_text()


def shared(second="rising(cb) reset async_sync high(rst)"):
    return read("Shared").replace("rising(cb) reset async_sync high(rst)", second)


def projects():
    yield "data", Case({"Data.xum": read("Data")}, {})
    for edge in ("rising", "falling", "both"):
        yield edge, Case({"Short.xum": read("Short").replace("rising(clk)", edge + "(clk)")},
                         {"default": Reset("rst", "clk", {"held": 1}, edge=edge)})
    for mode in ("sync", "async", "async_sync"):
        pair = {name + ".xum": read(name).replace("reset sync", "reset " + mode)
                for name in ("Pair", "Lane")}
        yield "children_" + mode, Case(pair, {
            "bank": Reset("wipe_n", "sys_clk", {"a.held": 2, "b.held": 2}, mode, high=False)
        })
    yield "shared", Case({"Shared.xum": shared()}, {
        "a": Reset("rst", "ca", {"x": 1}, "async_sync"),
        "b": Reset("rst", "cb", {"y": 1}, "async_sync"),
    })
    dual = shared("falling(ca) reset async_sync high(rst)").replace(", in cb: clock", "")
    yield "opposite_edges", Case({"Shared.xum": dual}, {
        "a": Reset("rst", "ca", {"x": 1}, "async_sync"),
        "b": Reset("rst", "ca", {"y": 1}, "async_sync", edge="falling"),
    })
    yield "unused", Case({"Unused.xum": read("Unused")},
                         {"pass": Reset("wipe", "clk", {})}, ("spare",))
    yield "mixed", Case({"level.xum": (EXAMPLES / "clocks/level.xum").read_text()}, {
        "src": Reset("rst_src", "clk_src", {"held": 1}),
        "dst": Reset("rst_dst_n", "clk_dst", {"xumi$sampled$meta": 1, "sampled": 1},
                     "async_sync", high=False, edge="falling"),
    })
    meter = {name: (EXAMPLES / "stage61" / name).read_text() for name in ("EventMeter.xum", "Toggle.xum")}
    yield "meter", Case(meter, {
        "tx": Reset("tx_rst", "tx_clk", {
            "accepted": 3, "link.req": 1, "link.confirmed": 1, "link.xumi$confirmed$meta": 1,
        }),
        "rx": Reset("rx_rst", "rx_clk", {
            "delivered": 3, "link.ack": 1, "link.arrived": 1, "link.xumi$arrived$meta": 1,
        }),
    })
    # This has a read port and write gating, no role=register in the logical IR.
    yield "ram", Case({"ram.xum": (EXAMPLES / "storage/ram.xum").read_text()},
                      {"default": Reset("rst", "clk", {})})


def rejected(work, command, code):
    run = subprocess.run(command, cwd=work, capture_output=True, text=True, timeout=10)
    if run.returncode != 1 or run.stdout or f": {code}: " not in run.stderr:
        raise AssertionError((command, run.returncode, run.stdout, run.stderr))
    return run.stderr
