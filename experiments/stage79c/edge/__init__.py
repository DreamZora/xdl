"""Malformed, stale, equivalent and option-order inputs."""
import json
from pathlib import Path

from experiments.evidence import read_bytes

HERE = Path(__file__).resolve().parent
BASELINE = "164811ae6cbbae742a95b306e83bb3e6a7b2fc3e6dee9e52eed8567b61d7bba7"
WIDE = 1 << 130
INVALID = "E_STALE_MAP: invalid JSON: "
STALE = "E_STALE_MAP: RTL map mismatch in "
DUP = INVALID + "duplicate key "


def blink_source():
    return read_bytes(BASELINE, "examples/blink/next.xdl")


def cases(mode, original, wide):
    def mutate(before, after):
        if before not in original:
            raise ValueError(before)
        return original.replace(before, after, 1)

    compact = json.dumps(dict(reversed(list(json.loads(original).items()))), separators=(",", ":"))
    equivalent = ' \r\n' + compact.replace('"top"', r'"\u0074op"').replace("Blink", r"Bli\u006ek") + '\t'
    formats = ["sv", "v"] + (["rtlil", "gates"] if mode == "netmap" else [])
    files = [arg for fmt in formats for arg in ("--verify-" + fmt, fmt)]
    yield "raw", original, [], ["map"]
    yield "equivalent", equivalent, files, ["map", *sorted(formats)]
    yield "wide", wide, ["-P", f"CLK_HZ={WIDE}"], ["map"]
    yield "wide_escape", wide.replace("CLK_HZ", r"CLK_\u0048Z"), ["-P", f"CLK_HZ={WIDE}"], ["map"]
    yield "duplicate", '{"top":null,' + original[1:], [], DUP + '"top"'
    yield "escaped", r'{"\u0074op":false,' + original[1:], [], DUP + '"top"'
    yield "nested", mutate('"CLK_HZ":', r'"CLK_\u0048Z":0,"CLK_HZ":'), [], DUP + '"CLK_HZ"'
    yield "array", r'[{"\u0022":0,"\"":false}]', [], DUP
    yield "pair", r'[{"\uD83D\uDE00":0,"😀":true}]', [], DUP + '"😀"'
    yield "negative_zero", mutate('"lsb": 0', '"lsb": -0'), [], STALE + "definitions"
    yield "float", mutate('"lsb": 0', '"lsb": 0.0'), [], STALE + "definitions"
    for i, number in enumerate([2**64, -(2**63)-1, 2**521, -(2**521)]):
        yield f"integer_{i}", mutate('"CLK_HZ": 8', f'"CLK_HZ": {number}'), [], f"saved {number}, current 8"
    for key in ["$serde_json::private::Number", r"\u0024serde_json::private::Number"]:
        label = "reserved" if key.startswith("$") else "escaped_reserved"
        fake = '{"' + key + '":"0"}'
        yield label, mutate('"lsb": 0', '"lsb": ' + fake), [], STALE + "definitions"
        yield label + "_duplicate", fake[:-1] + ',"$serde_json::private::Number":0}', [], DUP
    yield "raw_token", '{"$serde_json::private::RawValue":"0"}', [], INVALID + "unsupported nesting of RawValue"
    yield "late_token", '{"x":1,"$serde_json::private::RawValue":"0"}', [], STALE + "format"
    for label, left, right in (("list", "[", "]"), ("object", '{"a":', "}")):
        for n, scalar in ((127, "1"), (128, "1"), (128, ""), (129, "")):
            case = label + str(n) + ("_scalar" if scalar else "_empty")
            if not scalar and label == "object":
                text = left*(n-1) + "{}" + right*(n-1)
            else:
                text = left*n + scalar + right*n
            expectation = INVALID + "recursion limit exceeded" if n + bool(scalar) > 128 else STALE + "format"
            yield case, text, [], expectation
    for label, value, cause in (
        ("truncated", original.rstrip()[:-1], "EOF while parsing an object"),
        ("string", '{"key":"abc', "EOF while parsing a string"),
        ("trailing", original + "true", "trailing characters"),
        ("bad_escape", r'{"x":"\q"}', "invalid escape"),
        ("surrogate", r'{"x":"\uD800"}', "unexpected end of hex escape"),
        ("duplicate_syntax", '{"x":0,"x":1,"y":[}', "expected value"),
        ("empty", "", "EOF while parsing a value"),
        ("leading_zero", "[01]", "invalid number"),
    ):
        yield label, value, [], INVALID + cause
    yield "options", original, ["--no-source-comments", "--verify-v", "absent"], STALE + "options"
    yield "stale_file", original, ["--verify-v", "m"], "E_STALE_RTL: v expected"
    yield "emit_first", "{", ["--emit", "v"], "--verify-map cannot be combined"
    yield "repeat_first", "{", ["--verify-map", "absent"], "specify --verify-map only once"
    extra, why = (["--verify-gates", "absent"], "direct netlists require --emit netmap") if mode == "map" else (
        ["--sim-rtl"], "--sim-rtl does not apply to netmap")
    yield "parse_first", "{", extra, INVALID + "EOF"
    yield "mode_first", mutate('"Blink"', '"Other"'), extra, why
