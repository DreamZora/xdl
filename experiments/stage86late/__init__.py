"""Release and instrumented V1 oracles for cache retention across rejections."""
from dataclasses import dataclass
from pathlib import Path

from xumi_tools.coverage import decode, require
from xumi_tools.project import digest, encoded
from ..stage86edges import FILES, REQUEST, fingerprint
from ..stage86edges.__main__ import RESULTS, compilers
from ..stage86edges.cases import CHANGES, ORDER, ROOT, Step
from ..stage86edges.verify import check_pair
from ..stage86edits import sha, wire
from ..stage86import import PATCH
from ..stage86phases import COMMIT

ARCHIVE = Path(__file__).with_name("responses.json.gz")
# Digests of project.rs, project/connections.rs and session/v1.rs in both
# count.compile_probe source trees, including the marker insertions.
PROBE_SOURCES = "524b634d35aba09432b66bc5c75d0fa48950288afabdba224796fd989cccafca"
# Children are visited last-to-first. Within each subtree a child precedes its parent.
GATE1, LAYER1, GATE2, LAYER2, TABLE, TOP = ORDER
FULL = [TABLE, GATE2, LAYER2, GATE1, LAYER1]
FAULTS = ("wrong_pin", "loop", "conflict", "port_conflict")


class Parent(Step):
    @property
    def files(self):
        if self.name == "port_conflict":
            return super().files | CHANGES["port"]
        return super().files


@dataclass
class Layer:
    """Promote a parameterized child or change its parameters under the same root key."""
    name: str
    k: int
    rebuild: bool = False

    @property
    def request(self):
        return dict(version=1, top="Layer.xdl", libraries=REQUEST["libraries"],
                    params={"K": self.k}, sim="layer.jsonl", emit=["signature", "sv", "v"])

    @property
    def files(self):
        # With reset asserted at the first edge, a registered q is initially zero.
        inputs = [(1, 1), (0, 1), (0, 0)]
        return FILES | {"layer.jsonl": "".join(wire(dict(inputs=dict(r=r, d=d))).decode()
                                               for r, d in inputs)}

    def check(self, hot, cold):
        order = [GATE1 if self.k == 1 else GATE2, "Layer"]
        expected = [(None, 1), (1, 1), (0, 0)] if self.k == 1 else [(None, 0), (0, 1), (1, 0)]
        trace = [dict(sample=i, before=None if a is None else dict(q=a), after=dict(q=b))
                 for i, (a, b) in enumerate(expected, 1)]
        trace.append(dict(status="ok", engine="interpreter", checked=0, samples=3))
        out = cold["artifacts"]
        require(set(out) == set(self.request["emit"]) and out["signature"]["parameters"] == {"K": self.k},
                ("wrong root parameters", self.name))
        want = dict(version=1, top="Layer", ok=True, rebuilt=order, reused=[], plan_reused=False,
                    timing_rebound=True, artifacts=out, trace=trace)
        require(encoded(cold) == encoded(want), ("wrong cold layer", self.name))
        if not self.rebuild:
            want.update(rebuilt=[], reused=order)
        require(encoded(hot) == encoded(want), ("wrong remapped layer", self.name))


def schedule():
    # None means no check at all. An empty list still checks the parent.
    yield Parent("initial", rebuilt=ORDER), FULL, FULL
    yield Parent("repeat", rebuilt=[]), None, None
    for fault in FAULTS:
        if fault == "loop":
            yield Parent(fault, fault), [TABLE, GATE1, LAYER1], []
        elif fault == "port_conflict":
            yield Parent(fault, "conflict"), FULL, []
        else:
            yield Parent(fault, fault), None, None
        yield Parent(fault + "_repair", rebuilt=[]), None, None
        yield Parent(fault + "_port", "port", ROOT), FULL, [] if fault == "wrong_pin" else FULL
        yield Parent(fault + "_back", rebuilt=ROOT), FULL, []
    yield Layer("promote_one", 1), None, None
    yield Parent("restore_one", rebuilt=ORDER[2:]), FULL, [s for s in FULL if s != GATE1]
    yield Layer("promote_two", 2), None, None
    yield Layer("switch_one", 1, rebuild=True), None, None
    yield Parent("restore_switch", rebuilt=ORDER[2:]), FULL, FULL


def markers(children):
    return [] if children is None else ["+" + s for s in children] + ["?" + TOP]


def verify(data):
    inputs = data["inputs"]
    require(inputs["commit"] == COMMIT and inputs["patch"] == digest(PATCH)
            and inputs["releases"] == compilers(PATCH)
            and fingerprint(inputs["sources"]) == PROBE_SOURCES, "wrong build or instrumentation")
    binaries = [*inputs["probes"].values(), *inputs["releases"].values()]
    require(set(inputs["probes"]) == {"original", "imported"} and len(set(binaries)) == 4
            and all(len(b) == 64 and len(bytes.fromhex(b)) == 32 for b in binaries), "wrong programs")
    reference = decode(RESULTS.read_bytes())
    replies = data["replies"]
    require(all(raw.endswith("\n") and raw.count("\n") == 1 and sha(raw.encode()) == key
                for key, raw in replies.items()), "bad frame")
    used = set()
    repeat = None
    for (step, baseline, imported), row in zip(schedule(), data["rows"], strict=True):
        require(row["name"] == step.name and row["inputs"] == fingerprint([step.request, step.files]),
                ("wrong input sequence", step.name))
        require(row["original"] == markers(baseline) and row["imported"] == markers(imported),
                ("wrong summary or check", step.name))
        hot, cold = (decode(replies[row[k]]) for k in ("hot", "cold"))
        used.update([row["hot"], row["cold"]])
        if isinstance(step, Layer):
            step.check(hot, cold)
        else:
            check_pair(step, hot, cold)
            if step.rebuilt is None:
                require(hot["diagnostic"] == reference["errors"][step.design]["issue"],
                        ("changed diagnostic", step.name))
            else:
                digests = {k: fingerprint(v) for k, v in hot["artifacts"].items()}
                require(digests == reference["outputs"][step.design]["artifacts"],
                        ("changed parent output", step.name))
        if step.name == "repeat":
            repeat = row["hot"]
        if step.name.endswith("_repair"):
            require(row["hot"] == repeat, ("rollback changed response", step.name))
    require(used == set(replies), "unreferenced response")
