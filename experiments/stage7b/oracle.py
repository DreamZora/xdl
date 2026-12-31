"""Fixed circuit, source locations and exact nanoseconds, independent of Timing IR."""
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
import json

from ..stage7a.oracle import COUNTER, EXAMPLES, LANE, PAIR

BOARD = (EXAMPLES / "timing/Pair.xumt").read_text()
WIDE = (EXAMPLES / "timing/wide.xumt").read_text()
TOP, MID, LEAF = PAIR.read_text(), LANE.read_text(), COUNTER.read_text()
CLOCK = "    clock clk = period(10ns, rise = 0ns, fall = 4ns)\n"
DIRECT = "    output a relative rising(clk) min -300ps max 1.6ns\n"
DETAIL = BOARD[BOARD.index("    output"):BOARD.rindex("}")]
INPUT = "    input en_a relative rising(clk) min 0.2ns max 1.1ns\n"
SKEWED = BOARD.replace("0.2ns max 0.6ns", "125ps max 700ps").replace(
    "1ns hold 0.5ns", "900ps hold 350ps").replace(
    "min 0ns max 0ns", "min -250ps max +150ps")
DIRECT_BOARD = BOARD.replace(DETAIL, DIRECT)
WIDE_LEAF = WIDE.replace("Pair.wide", "Pair.wide.counter")
WIDE_ORIGIN = ("wide.xumt", 2, 5)
BOARD_ORIGIN = ("Pair.xumt", 2, 5)
LANE_ORIGIN = ("Lane.xumt", 2, 5)
LEAF_ORIGIN = ("leaf.xumt", 2, 5)
DIGEST = "07909edbea694ba3cd358219c697cefb27dd2295e2ebea383e4d8d121f40d561"


@dataclass(frozen=True)
class Budget:
    port: str
    direction: str
    width: int
    edge: str
    min_ns: str
    max_ns: str
    sources: tuple
    # trace min, trace max, setup, hold, skew min, skew max
    terms: tuple = ()


EN_A = Budget("en_a", "input", 1, "rising", "1/5", "11/10", (("Pair.xumt", 3, 5),))
A = Budget("a", "output", 8, "rising", "-3/10", "8/5", (("Pair.xumt", 4, 5),),
           ("1/5", "3/5", "1", "1/2", "0", "0"))
SKEW_A = replace(A, min_ns="-3/8", max_ns="37/20",
                 terms=("1/8", "7/10", "9/10", "7/20", "-1/4", "3/20"))


@dataclass(frozen=True)
class Case:
    name: str
    board: str = BOARD
    extras: tuple = ()
    budgets: tuple = (EN_A, A)
    # Additional requirements are attached to paths, even for equal specializations.
    requirements: tuple = ()
    width: int = 8
    top: str = TOP
    lane: str = MID
    leaf: str = LEAF
    code: str = ""
    details: tuple = ()


def invalid(name, code, *details, board=BOARD, extra=""):
    return Case(name, board, (("extra.xumt", extra),) if extra else (),
                code="E_TIMING_" + code, details=details)


def io_error(name, before, after, code, *details):
    if BOARD.count(before) != 1:
        raise ValueError(f"ambiguous 7b edit {before!r}")
    return invalid(name, code, "Pair.xumt:", *details, board=BOARD.replace(before, after))


def conflict(name, declaration):
    return invalid(name, "CONFLICT", "Pair.xumt:4:5", "extra.xumt:2:5",
                   extra="timing for Pair {\n" + declaration + "}\n")


CASES = (
    Case("board"),
    Case("specialize", width=16, budgets=(EN_A, replace(A, width=16))),
    Case("direct", DIRECT_BOARD, budgets=(EN_A, replace(A, terms=()))),
    Case("skew", SKEWED, budgets=(EN_A, SKEW_A)),
    Case("falling", BOARD.replace(INPUT, "    input en_b relative falling(clk) "
                                   "min -0.000000000000000001ns max 1fs\n"),
         budgets=(replace(EN_A, port="en_b", edge="falling",
                          min_ns="-1/1000000000000000000", max_ns="1/1000000"), A)),
    Case("equivalent", extras=(("same.xumt", BOARD.replace(CLOCK, "").replace("0.2ns", "200ps")),),
         budgets=(replace(EN_A, sources=EN_A.sources + (("same.xumt", 2, 5),)),
                  replace(A, sources=A.sources + (("same.xumt", 3, 5),)))),
    Case("wide", extras=(("wide.xumt", WIDE),), requirements=(("Pair.wide", WIDE_ORIGIN),)),
    Case("shared", top=TOP.replace("2 * W", "W"), extras=(("wide.xumt", WIDE),),
         requirements=(("Pair.wide", WIDE_ORIGIN),)),
    Case("paths", extras=(("wide.xumt", WIDE), ("leaf.xumt", WIDE_LEAF),
                          ("Lane.xumt", WIDE.replace("Pair.wide", "Lane").replace("10ns", "100MHz"))),
         requirements=(("Pair.wide", WIDE_ORIGIN), ("Pair.narrow", LANE_ORIGIN),
                       ("Pair.wide", LANE_ORIGIN), ("Pair.wide.counter", LEAF_ORIGIN))),
    Case("renamed", leaf=LEAF.replace("clk", "sys"),
         lane=MID.replace("clk = clk", "sys = clk"),
         extras=(("leaf.xumt", WIDE_LEAF.replace("clock clk", "clock sys")),),
         requirements=(("Pair.wide.counter", LEAF_ORIGIN),)),
    Case("inline", lane=MID.replace("clk: clock", "clk: clock @period(10ns)"),
         requirements=(("Pair.narrow", ("Lane.xum", 2, 19)), ("Pair.wide", ("Lane.xum", 2, 19)))),
    invalid("wrong_instance", "TARGET", "extra.xumt:", "Pair.lost",
            extra=WIDE.replace("Pair.wide", "Pair.lost")),
    invalid("wrong_leaf", "TARGET", "extra.xumt:", "Pair.wide.counter",
            extra=WIDE_LEAF.replace("clock clk", "clock en_b")),
    invalid("no_master", "TARGET", "extra.xumt:", "Pair.wide", board="", extra=WIDE),
    invalid("wide_conflict", "CONFLICT", "Pair.wide", "extra.xumt:2:5",
            "Pair.xumt:2:5", "10ns", "20ns", extra=WIDE.replace("10ns", "20ns")),
    invalid("waveform_conflict", "CONFLICT", "Pair.wide.counter", "Pair.xumt:2:5",
            "extra.xumt:2:5", extra=WIDE_LEAF.replace("10ns", "period(10ns, rise = 0ns, fall = 5ns)")),
    invalid("local_io", "UNSUPPORTED", "extra.xumt:",
            extra=WIDE.replace("clock clk = 10ns", "input run relative rising(clk) min 0ns max 1ns")),
    io_error("missing_port", "input en_a", "input enable", "TARGET", "enable"),
    io_error("wrong_direction", "input en_a", "input b", "TARGET"),
    io_error("clock_endpoint", "input en_a", "input clk", "TARGET"),
    io_error("reset_endpoint", "input en_a", "input rst", "TARGET"),
    io_error("unbound_reference", CLOCK, "", "TARGET", "clk"),
    io_error("data_reference", "output a relative rising(clk)", "output a relative rising(en_a)",
             "TARGET", "en_a"),
    io_error("wrong_unit", "max 1.1ns", "max 1.1MHz", "UNIT"),
    io_error("min_exceeds_max", "min 0.2ns max 1.1ns", "min 2ns max 1.1ns", "VALUE"),
    io_error("trace_reversed", "max 0.6ns", "max 0.1ns", "VALUE"),
    io_error("skew_reversed", "max 0ns", "max -1ps", "VALUE"),
    io_error("missing_max", " max 1.1ns", "", "SYNTAX"),
    io_error("missing_skew", "        clock_skew min 0ns max 0ns\n", "", "SYNTAX"),
    conflict("mixed", DIRECT),
    conflict("second_edge", DETAIL.replace("rising", "falling")),
    conflict("different_terms", DETAIL.replace("0.2ns", "0.3ns").replace("0.5ns", "0.6ns")),
)


def fingerprint():
    data = json.dumps([asdict(c) for c in CASES], sort_keys=True, separators=(",", ":"))
    # Retain the frozen inventory's spelling of source coordinates.
    return sha256(data.replace(".xum", ".xdl").encode()).hexdigest()
