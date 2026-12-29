"""Check the publication boundary between rejected hardware and a failed simulation."""
import gzip
from pathlib import Path

from xdl_tools.coverage import decode, require
from xdl_tools.project import digest, encoded
from .. import stage86late as late
from ..stage86edges import CELL, GATE, LAYER, TOP, fingerprint, snapshot
from ..stage86edges.__main__ import RESULTS, compilers
from ..stage86edges.cases import LEAF, ROOT, Step
from ..stage86edges.verify import check_pair
from ..stage86edits import sha
from ..stage86phases import COMMIT

PATCH = Path(__file__).parents[1]/"stage86bounded/bounded.patch"
ARCHIVE = Path(__file__).with_name("responses.json.gz")
# Pinned before trying the new executable. The reference binds the ordered
# inputs plus hot and cold RC2 replies. The probe binds marked Rust sources.
REFERENCE = "4c42ad357c798ad9b98c0866f957895856da4d85f6b9a0958751d619289b8e75"
PROBE_SOURCES = "c5cac70f129de743e7e09a5d4c03fa06656b54654516a2f001f3b968667737bb"

# Hold the *same* symbols while reversing which Gate specialization has a
# combinational input. The first Layer must pass, the second must fail.
NESTED = {CELL: GATE.replace("K == 1", "K == 2"),
          "Layer.xdl": LAYER.replace("d = d)", "d = d ^ inner.q)")}
NESTED_ISSUE = dict(
    code="E_COMB_LOOP", instance="Top.last", event=None, params={"K": 2},
    primary=dict(file="Layer.xdl", line=4, column=14, end_column=19),
    secondary=dict(file=CELL, line=1, column=66, end_column=67),
    message="combinational loop (reads from) -> " + " -> ".join(
        f"Top.last.inner.{pin} ({place})" for pin, place in (
            ("q", "Layer.xdl:4:14"), ("q", f"{CELL}:1:66"), ("selected", f"{CELL}:4:25"),
            ("d", f"{CELL}:1:54"), ("d", "Layer.xdl:4:56"), ("q", "Layer.xdl:4:14"))
    ) + " in instance Top.last called from Top.xdl:5:14")
STALE = dict(changed=["imports", CELL, "sha256"],
             expected="0838c9cc08b25f6c51f90ea4f4dcbc6cc756ac795cbdc70c1d300fa7c2cb43b2",
             actual="83101486e62ffe0537c5716124bea47cae99ccc3b155ed9b72e1930c201026a9")


class Nested(Step):
    @property
    def files(self):
        return snapshot(NESTED)


class Shift(Step):
    @property
    def files(self):
        return super().files | {"Top.xdl": "\n" + TOP}


def schedule():
    for step, original, imported in late.schedule():
        keep = [] if step.name.endswith("_port") else imported
        yield step, late.markers(original), late.markers(keep)
    full, parent = late.markers(late.FULL), late.markers([])
    leaf = late.markers([s for s in late.FULL if s != late.TABLE])
    inner = ["+" + late.GATE1, "?Top.first", "+" + late.GATE2, "?Top.last"]
    yield Nested("child_loop"), inner, inner
    yield Step("child_repair", rebuilt=[]), [], []
    yield Step("child_port", "port", ROOT), full, parent
    yield Step("child_back", rebuilt=ROOT), full, parent
    yield Step("leaf_mismatch", "leaf", check="base"), full, leaf
    yield Step("leaf_fix", "leaf", []), [], []
    yield Shift("leaf_shift", "leaf", ROOT), full, parent
    yield Step("leaf_back", rebuilt=LEAF), full, leaf
    yield Step("leaf_loop", "leaf_loop"), full, leaf
    yield Step("direct_port", "port", ROOT), full, parent
    yield Step("direct_back", rebuilt=ROOT), full, parent


def verify(data):
    old = decode(gzip.decompress(late.ARCHIVE.read_bytes()))
    late.verify(old)
    prior = {r["name"]: r for r in old["rows"]}
    inputs = data["inputs"]
    require(inputs["commit"] == COMMIT and inputs["patch"] == digest(PATCH)
            and inputs["releases"] == compilers(PATCH), "release identity")
    require(inputs["sources"]["original"] == old["inputs"]["sources"]["original"]
            and fingerprint(inputs["sources"]["bounded"]) == PROBE_SOURCES,
            "changed marker sources")
    programs = [*inputs["probes"].values(), *inputs["releases"].values()]
    require(set(inputs["probes"]) == {"original", "bounded"} and len(set(programs)) == 4
            and all(len(v) == 64 and len(bytes.fromhex(v)) == 32 for v in programs), "wrong program")

    replies = data["replies"]
    require(all(raw.endswith("\n") and raw.count("\n") == 1 and sha(raw.encode()) == key
                for key, raw in replies.items()), "bad response digest")
    used = set()
    for (step, before, after), row in zip(schedule(), data["rows"], strict=True):
        require(row["name"] == step.name and row["inputs"] == fingerprint([step.request, step.files]),
                ("wrong snapshot", step.name))
        require(row["original"] == before and row["bounded"] == after,
                ("wrong construction or check", step.name, row))
        used.update((row["hot"], row["cold"]))
        if step.name in prior:
            # late.verify has checked these exact frames against the independent
            # timing, signal, first-error and specialization oracles.
            require(all(row[k] == prior[step.name][k] for k in ("inputs", "hot", "cold", "original")),
                    ("changed prior case", step.name))
            continue
        hot, cold = (decode(replies[row[k]]) for k in ("hot", "cold"))
        if isinstance(step, Nested):
            require(hot == cold == dict(version=1, ok=False, diagnostic=NESTED_ISSUE),
                    "wrong nested failure")
        else:
            check_pair(step, hot, cold)
            if step.name == "child_repair":
                require(row["hot"] == prior["repeat"]["hot"], "polluted parent")
    require(used == set(replies), "missing or unreferenced responses")

    frames = [[row[k] for k in ("name", "inputs", "hot", "cold")] for row in data["rows"]]
    require(fingerprint(frames) == REFERENCE, "RC2 frames changed")
    base = decode(RESULTS.read_bytes())
    for mode in ("rc2", "candidate"):
        require(data["locks"][mode] == dict(base=base["locks"]["base"], stale=STALE,
                update=dict(unit="@root", test=None, diagnostic=NESTED_ISSUE),
                restored=base["locks"]["base"], states=["reused", "rebuilt"],
                trace=base["outputs"]["base"]["trace"]), ("lock or cache mismatch", mode))
