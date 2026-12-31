"""Inputs that exercise the strict map decoder in addition to stage 79c."""
import json
from pathlib import Path

from experiments.evidence import read_bytes
from experiments.stage79c.edge import DUP, INVALID, STALE
from xumi_tools.coverage import require

HERE = Path(__file__).resolve().parent
BASELINE = "4fdcee75599d9a490d314efa6630b1bf31dd89eb44b84ae62788509a8b4250d5"
NAME = "café😀${},[].xdl"
RAW = INVALID + "unsupported nesting of RawValue"
LIMIT = INVALID + "recursion limit exceeded"
PARAM = "E_STALE_MAP: Adder parameter W: saved "


def adder_source():
    return read_bytes(BASELINE, "examples/adder/next.xdl")


def syntax_cases():
    """A structural error anywhere precedes duplicate detection in the old CLI."""
    first = '{"x":0,"x":1,"z":'
    for name, tail, error in [
        ("raw", r'{"\u0024serde_json::private::RawValue":"0"}}', RAW),
        ("number", "2e+}", INVALID + "invalid number"),
        ("escape", r'"\q"}', INVALID + "invalid escape"),
        ("control", '"x\ny"}', INVALID + "control character"),
        ("eof", "null", INVALID + "EOF while parsing an object"),
        ("close", "[1,]}", INVALID + "expected value"),
        ("trailing", "true}0", INVALID + "trailing characters"),
        ("surrogate", r'"\uD800"}', DUP + '"x"'),
        ("too_deep", "[" * 128 + "0" + "]" * 128 + "}", DUP + '"x"'),
        ("other_duplicate", '{"a":0,"a":1}}', DUP + '"x"'),
    ]:
        yield "early_duplicate_" + name, first + tail, [], error
    for name, text, error in [
        ("offset", ' \r\n{"é":[{"ab":{"a":0,"a":1}}]}', DUP + '"a" at line 1 column 10'),
        ("duplicate_space", '{"a":1,"a" \r\n  : 1}', DUP + '"a" at line 2 column 2'),
        ("duplicate_column_zero", '{"a":{"x":1,"x"\n:1}}', DUP + '"x" at line 2 column 0'),
        ("duplicate_tab", '{"☀":0,"\\u2600"\t:1}', DUP + '"☀" at line 1 column 18'),
        ("duplicate_nested", '{"a":[1,{"a":0,\n"a"\t:1}]}', DUP + '"a" at line 2 column 4'),
        ("nul", r'{"\u0000":0,"\u0000":1}', DUP + r'"\0"'),
        ("nul_suffix", '{"a\\u0000":0,"a\\u0000"\n :1}', DUP + r'"a\0" at line 2 column 1'),
        ("nul_distinct", r'{"a\u0000":1,"a":2}', STALE + "format"),
        ("nul_raw", '{"a\x00":1}', INVALID + "control character"),
        ("nul_after_duplicate", '{"a":0,"a":1,"z":"\x00"}', INVALID + "control character"),
        ("nul_after_document", '{"a":0,"a":1}\x00', INVALID + "trailing characters"),
        ("newline", r'{"\n":[0],"\u000A":[1]}', DUP + r'"\n"'),
        ("slash", r'{"\/":null,"/":false}', DUP + '"/"'),
        ("low_surrogate", r'{"\uDC00":0,"x":1,"x":1}', INVALID + "lone leading surrogate"),
        ("high_surrogate", r'{"x":"\uD800","x":1}', INVALID + "unexpected end of hex escape"),
        ("low_offset", r'{"😀":0, "\uDC00":1}', INVALID + "lone leading surrogate in hex escape at line 1 column 18"),
        ("high_offset", '{\n"z":0,\r\n  "\\uD800":1}', INVALID + "unexpected end of hex escape at line 3 column 10"),
        ("raw_late", r'{"x":0,"\u0024serde_json::private::RawValue":"0"}', STALE + "format"),
        ("bom", "\ufeff{}", INVALID + "expected value"),
        ("utf8", b'{"x":0,"x":1}\xff', "E_IO: stream did not contain valid UTF-8"),
    ]:
        yield name, text, [], error

    # The reported position consumes whitespace and a closing brace, not commas.
    for label, member, line, column in [
        ("brace", "true}", 1, 10),
        ("spaces", "true  }", 1, 12),
        ("newline", "true\n}", 2, 1),
        ("second", 'true,"z":0}', 1, 9),
        ("comma", 'true ,"z":0}', 1, 10),
    ]:
        text = "[" * 127 + '{"a":' + member + "]" * 127
        yield "limit_" + label, text, [], f"{LIMIT} at line {line} column {column}"

    for layers in (63, 64):
        for label, value, error in [
            ("duplicate", '{"x":0,"x":1}', DUP + '"x"'),
            ("scalar", "0", STALE + "format"),
        ]:
            text = '[{"k":' * layers + value + "}]" * layers
            yield f"mixed_{layers}_{label}", text, [], error if layers == 63 else LIMIT


def map_cases(mode, original, plain):
    """Exercise the real map, including source paths and generated cell names."""
    formats = ["sv", "v"] + (["rtlil", "gates"] if mode == "netmap" else [])
    files = [opt for fmt in formats for opt in ("--verify-" + fmt, fmt)]
    expected = ["map", *sorted(formats)]
    saved = json.loads(original)
    require(saved["format"] == ("xdl-rtl-map-v1" if mode == "map" else "xdl-netmap-v1"), mode)
    require(saved["definitions"]["Adder"]["parameters"]["W"] == 4 and NAME in saved["sources"], mode)

    def replace(before, after):
        require(before in original, before)
        return original.replace(before, after, 1)

    # Reverse every object's members. Escape literal dollar signs, the non-ASCII
    # path and the punctuation inside it. Whitespace controls apply outside strings.
    reverse = json.loads(original, object_pairs_hook=lambda fields: dict(reversed(fields)))
    escaped = json.dumps(reverse, separators=(",\r\n", "\t:\t")).replace("$", r"\u0024")
    escaped = escaped.replace("{},[]", r"\u007b\u007d\u002c\u005b\u005d")
    require(escaped != original and json.loads(escaped) == saved, "escaped map changed")
    yield "raw", original, files, expected
    yield "escaped", "\r\n " + escaped + "\n", files, expected
    yield "plain", plain, ["--no-source-comments"], ["map"]
    yield "mismatched_comments", plain, files, STALE + "options"
    yield "file_order", original, ["--verify-v", "sv", "--verify-sv", "v"], "E_STALE_RTL: sv expected"

    key = json.dumps(NAME, ensure_ascii=False) + ":"
    yield "unicode_duplicate", replace(key, json.dumps(NAME) + ":null," + key), files, DUP + f'"{NAME}"'
    decomposed = json.dumps(NAME.replace("é", "e\u0301"))
    yield "unicode_distinct", replace(key, decomposed + ":null," + key), files, STALE + "sources"

    for name, member, reason in [
        ("duplicate", r'"\u0066ormat":null', DUP + '"format"'),
        ("external", r'"$serde_json::private::Number":"4"', STALE + "fields"),
        ("raw_late", r'"$serde_json::private::RawValue":"4"', STALE + "fields"),
        ("nested", r'"extra":[{"a":1,"\u0061":0}]', DUP + '"a"'),
        ("malformed", '"extra":[1e+]', INVALID + "invalid number"),
    ]:
        yield "tail_" + name, original.rstrip()[:-1] + ",\r\n" + member + "}", files, reason

    for name, number, printed in [
        ("negative_zero", "-0", "-0"),
        ("fraction", "4.0", "4.0"),
        ("exponent", "4E0", "4e+0"),
        ("negative_exponent", "4E-0", "4e-0"),
        ("large_exponent", "4e999999", "4e+999999"),
        ("big", str(2**256 + 1), str(2**256 + 1)),
    ]:
        yield name, replace('"W": 4', '"W": ' + number), files, PARAM + printed + ", current 4"
    for name, value, error in [
        ("number", r'{"$serde_json::private::Number":"4"}', STALE + "definitions"),
        ("escaped", r'{"\u0024serde_json::private::\u004eumber":"4"}', STALE + "definitions"),
        ("raw", r'{"\u0024serde_json::private::RawValue":"4"}', RAW),
        ("nested", r'{"$serde_json::private::Number":{"a":0,"a":1}}', DUP + '"a"'),
    ]:
        yield "private_" + name, replace('"W": 4', '"W": ' + value), files, error
    if mode == "netmap":
        cell = '"$xdl$c0":'
        escaped_cell = r'"\u0024xdl\u0024c0":'
        yield "cell_escape", replace(cell, escaped_cell), files, expected
        yield "cell_duplicate", replace(cell, escaped_cell + "0," + cell), files, DUP + '"$xdl$c0"'
        yield "cell_stale", replace(cell, '"$xdl$changed":'), files, STALE + "definitions"

    definition = saved["definitions"]["Adder"]
    definition["parameters"]["W"] = 9
    saved["options"] = None
    yield "parameter_first", json.dumps(saved), files, PARAM + "9, current 4"
    definition["signals"]["sum_out"]["drivers"]["drive"]["references"] = ["wrong"]
    yield "references_first", json.dumps(saved), files, 'Adder.sum_out expected references ["wrong"], found ["total"]'
