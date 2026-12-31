"""PipeAdd edits, independent event oracle and expected first diagnostics."""
from hashlib import sha256
from itertools import product
from pathlib import Path

from xumi_tools.coverage import require
from ..editor.test_server import span
from ..holdout import original

PIPE = original(Path(__file__).resolve().parents[1] / "logical_project/workspace")

HERE = Path(__file__).resolve().parent
TOP, LEAF, IO = "PipeAdd.xdl", "lib/Leaf.xdl", "io.xdlt"
OPEN = (TOP, "lib/Sum.xdl", LEAF, IO)
ORIGINAL = (PIPE / LEAF).read_text()
BUDGET = (PIPE / IO).read_text()
PLUS = ORIGINAL.replace("b = b", "b = b +% 1")
FLIP = ORIGINAL.replace("b = b", "b = b ^ 8")
BAD = ORIGINAL.replace("b = b", "b = missing")
LOOP = ORIGINAL.replace("a = a", "a = slice(cell.wide, 3, 0)")
SCOPE = "import common.pack as Hidden\n" + ORIGINAL
LATE = BUDGET.replace("output sum", "output missing")
RELAXED = BUDGET.replace("max 0.15ns", "max 0.25ns")
MOVE = "// move the source location\n"
STEPS = (
    ("initial", LEAF, ORIGINAL),
    ("repeat", LEAF, ORIGINAL),
    ("missing", LEAF, BAD),
    ("moved_error", LEAF, MOVE + BAD),
    ("increment", LEAF, PLUS),
    ("loop", LEAF, LOOP),
    ("invert_msb", LEAF, FLIP),
    ("wrong_scope", LEAF, SCOPE),
    ("scope_repair", LEAF, FLIP),
    ("timing", IO, LATE),
    ("both", LEAF, BAD),
    ("repair_leaf", LEAF, PLUS),
    ("repair_timing", IO, RELAXED),
    ("move_source", LEAF, MOVE + PLUS),
    ("undo_move", LEAF, PLUS),
    ("undo_leaf", LEAF, ORIGINAL),
    ("undo_timing", IO, BUDGET),
    ("repeat_original", LEAF, ORIGINAL),
)


def steps():
    leaf, timing = ORIGINAL, BUDGET
    versions = dict.fromkeys(OPEN, 1)
    for name, path, text in STEPS:
        if name != "initial":
            versions[path] += 1
        if path == LEAF:
            leaf = text
        else:
            timing = text
        yield name, path, text, leaf, timing, versions.copy()


def vectors(leaf):
    # No reset. Capture both operands on one rising edge and publish their sum on the next.
    pending = visible = None
    for lhs, rhs in [*product(range(16), repeat=2), (0, 0)]:
        b = (rhs + 1) % 16 if leaf.endswith(PLUS) else rhs ^ 8 if leaf == FLIP else rhs
        for clk in (0, 1):
            if clk:
                visible, pending = pending, lhs + b
            yield dict(inputs=dict(clk=clk, lhs=lhs, rhs=rhs), expect=dict(sum=visible))


def expected_trace(leaf):
    return [dict(event=i, after=row["expect"]) for i, row in enumerate(vectors(leaf), 1)] + [
        dict(status="ok", engine="interpreter", checked=514, events=514)]


def fault(leaf, timing):
    # File, zero-based primary range, instance and optional secondary range on Add.
    if leaf == SCOPE:
        return "E_IMPORT", LEAF, span(0, 7, 18), None, None
    if leaf.endswith(BAD):
        return ("E_NAME", LEAF, span(4 if leaf.startswith(MOVE) else 3, 35, 42),
                "PipeAdd.narrow.op.add.cell", span(0, 29, 30))
    if leaf == LOOP:
        return "E_COMB_LOOP", LEAF, span(3, 9, 13), "PipeAdd.narrow.op.add", span(0, 45, 49)
    if timing == LATE:
        return "E_TIMING_TARGET", IO, span(4, 11, 18), "PipeAdd", None
    return None


def verify_notices(notices, versions, issue):
    require(list(notices) == sorted(versions), "missing or reordered publication")
    for path, packet in notices.items():
        require(packet["uri"] == path and packet["version"] == versions[path], "stale document version")
        if not issue or path != issue[1]:
            require(packet["diagnostics"] == [], "stale diagnostic")
            continue
        code, _, primary, instance, secondary = issue
        item, = packet["diagnostics"]
        require(item["code"] == code and item["range"] == primary and item["message"]
                and item["data"] == dict(instance=instance, params={})
                and item["source"] == "xdl" and item["severity"] == 1, "wrong first error")
        related = [dict(location=dict(uri="normal/Add.xdl", range=secondary),
                        message="Related source")] if secondary else []
        require(item.get("relatedInformation", []) == related, "wrong caller")
        if code == "E_IMPORT":
            require(item["message"] == "high/xdl.toml [libraries] — unbound library common.pack",
                    "parent binding leaked")


def verify_diagnostic(diag, notices, issue):
    item, = notices[issue[1]]["diagnostics"]
    require(diag["code"] == item["code"] and diag["message"] == item["message"]
            and diag["instance"] == item["data"]["instance"]
            and diag["event"] is None and not diag["params"], "V1 and LSP error differ")
    for label, path, where in (("primary", issue[1], issue[2]),
                               ("secondary", "normal/Add.xdl", issue[4])):
        point = (dict(file=path, line=where["start"]["line"] + 1,
                      column=where["start"]["character"] + 1,
                      end_column=where["end"]["character"] + 1) if where else None)
        require(diag[label] == point, "wrong V1 location")


def source_id(leaf, timing):
    return {path: sha256(text.encode()).hexdigest() for path, text in ((LEAF, leaf), (IO, timing))}
