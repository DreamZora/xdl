"""Hand-written L0 oracles. No results are inferred from the compiler's graph."""
from dataclasses import dataclass
from pathlib import Path

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
PLAIN = (EXAMPLES / "blink/next.xdl").read_text()
MERGED = (EXAMPLES / "timing/Blink.xdl").read_text()
BOARDS = {f"board{n}.xdlt": (EXAMPLES / f"timing/board{n}.xdlt").read_text() for n in (50, 100)}
BOARD50, BOARD100 = BOARDS
ATTR = MERGED.replace("    timing clock clk = hz(CLK_HZ)\n", "")
MODULE = MERGED.replace(" @period(20ns)", "")
BRIDGE = (EXAMPLES / "clocks/level.xdl").read_text()
# Only domain names change. clk_src and clk_dst keep their original spelling.
for old, new in (("src", "period"), ("dst", "timing")):
    for prefix in ("@", "domain ", "sync "):
        BRIDGE = BRIDGE.replace(prefix + old, prefix + new)
BRIDGE = BRIDGE.replace("in clk_src: clock, in clk_dst: clock,",
                        "in clk_src: clock @period(20ns), in clk_dst: clock @period(20ns),")
# Three exact values in ns and one in Hz. Fractions are reduced.
DEFAULT = ("20", "0", "10", "50000000")
ATTRIBUTE = ("attribute", "input.xdl", 2, 19)
INLINE = ("module", "input.xdl", 5, 12)
FILE50 = ("file", BOARD50, 2, 5)
FILE100 = ("file", BOARD100, 2, 5)


@dataclass(frozen=True)
class Case:
    name: str
    source: str
    boards: tuple[str, ...] = ()
    clk_hz: int = 50_000_000
    waveform: tuple[str, ...] = DEFAULT
    # One source tuple per declaration. Bridge has one declaration per clock.
    sources: tuple[tuple, ...] = ()
    code: str = ""
    details: tuple[str, ...] = ()


def attribute(value):
    return ATTR.replace("20ns", value)


def inline(spec):
    return MODULE.replace("hz(CLK_HZ)", spec)


CASES = (
    Case("comments", PLAIN + "// @period(10ns)\n//% clock clk = 5MHz\n"),
    Case("attribute", ATTR, sources=(ATTRIBUTE,)),
    Case("inline", MODULE, sources=(INLINE,)),
    Case("board", PLAIN, (BOARD50,), sources=(FILE50,)),
    Case("merged", MERGED, (BOARD50,), sources=(ATTRIBUTE, INLINE, FILE50)),
    Case("board_switch", PLAIN, (BOARD100,), 100_000_000, ("10", "0", "5", "100000000"), (FILE100,)),
    Case("decimal", MERGED.replace("20ns", "0.5ns").replace("hz(CLK_HZ)", "period(500ps)"),
         waveform=("1/2", "0", "1/4", "2000000000"), sources=(ATTRIBUTE, INLINE)),
    Case("rational", inline("3Hz"), waveform=("1000000000/3", "0", "500000000/3", "3"),
         sources=(INLINE,)),
    Case("waveform", inline("period(10ns, rise = 0ns, fall = 4ns)").replace(
        "timing clock", "timing { clock").replace("4ns)", "4ns) }"),
        waveform=("10", "0", "4", "100000000"), sources=(("module", "input.xdl", 5, 14),)),
    Case("independent", BRIDGE, sources=(("attribute", "input.xdl", 2, 23),
                                        ("attribute", "input.xdl", 2, 56))),
    Case("cdc", BRIDGE.replace("drive seen_out = sampled", "drive seen_out = held"),
         code="E_CDC", details=("period", "timing", "held")),
    Case("board_mismatch", PLAIN, (BOARD100,), code="E_TIMING_CONFLICT",
         details=("Blink", "CLK_HZ", "50000000Hz", "100000000Hz", "board100.xdlt:3:5", "input.xdl:1:")),
    Case("attribute_conflict", ATTR, (BOARD100,), code="E_TIMING_CONFLICT",
         details=("Blink", "clk", "10ns", "20ns", "input.xdl:2:19", "board100.xdlt:2:5")),
    Case("file_conflict", PLAIN, (BOARD50, BOARD100), code="E_TIMING_CONFLICT",
         details=("Blink", "clk", "10ns", "20ns", "board50.xdlt:2:5", "board100.xdlt:2:5")),
    Case("missing_file", PLAIN, ("missing.xdlt",), code="E_TIMING_FILE", details=("missing.xdlt",)),
    Case("typo", ATTR.replace("@period", "@peroid"), code="E_TIMING_ATTRIBUTE"),
    Case("empty", attribute(""), code="E_TIMING_ATTRIBUTE"),
    Case("dimension", attribute("50MHz"), code="E_TIMING_UNIT"),
    Case("zero", attribute("0ns"), code="E_TIMING_VALUE"),
    Case("data_pin", PLAIN.replace("rst: bit", "rst: bit @period(20ns)"), code="E_TIMING_TARGET"),
    Case("enable", MODULE.replace("clock clk =", "clock tick ="), code="E_TIMING_TARGET",
         details=("tick",)),
    Case("unsupported", MODULE.replace("clock clk = hz(CLK_HZ)", "{ input rst }"),
         code="E_TIMING_UNSUPPORTED"),
)
