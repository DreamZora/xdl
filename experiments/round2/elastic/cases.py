"""Published chain stimulus, FixedPipe queue oracle, and frozen counterexamples."""
from collections import deque
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

from ...baselines import fixed
from ...example_history import ROOT
from ...round1.generate.__main__ import chain

HERE = Path(__file__).resolve().parent
ELASTIC = ROOT / "examples/elastic/next.xdl"
CHAIN_IN = dict(rst=1, valid_in=1, data_in=8, ready_out=1)
CHAIN_OUT = dict(ready_in=1, valid_out=1, data_out=8)
# 1-based first errors. The library can be wrong even when all valid data match.
STALE = ("next.xdl", "full ? payload : 0", "payload")
CHAIN_FAULTS = {
    "bypass": ("Chain.xum", "data_in = s1.data_out", "data_in = s0.data_out",
               (4, "after", "data_out", 1, 2)),
    "loss": ("Chain.xum", "valid_in = s0.valid_out", "valid_in = 0",
             (4, "after", "ready_in", 0, 1)),
    "stall": ("next.xdl", "ready & valid_in", "valid_in", (5, "after", "data_out", 1, 2)),
    "duplicate": ("next.xdl", "ready & valid_in", "!full & valid_in",
                  (6, "after", "data_out", 2, 1)),
    "stale": (*STALE, (9, "after", "data_out", 0, 4)),
}
FIXED_FAULTS = {
    "early": ("FixedPipe.xum", "drive valid_out = s2", "drive valid_out = s1",
              (3, "after", "valid_out", 0, 1)),
    "tag": ("FixedPipe.xum", "cat(tag2, bounded)", "cat(tag1, bounded)",
            (4, "after", "seq_out", 1, 2)),
    "stale": (*STALE, (216, "after", "seq_out", 0, 209)),
    "half_up": ("FixedPipe.xum", *fixed.FAULTS["half_up"][1:]),
}


def chain_suite():
    # First nine samples reproduce the round-one inputs. Extend them with
    # invalid nonzero pins, a valid zero byte, and full reset with both offers.
    inputs = [(1, None, 1), (0, 1, 1), (0, 2, 1), (0, 3, 0), (0, 4, 0),
              (0, 4, 1), (0, None, 1), (0, None, 1), (0, None, 1),
              (0, 0, 1), (0, 255, 1), (0, 127, 0), (0, 23, 0), (1, 23, 1),
              (0, None, 1), (0, 0, 0), (0, None, 1), (0, None, 1), (0, None, 1)]
    pending = deque()
    rows = []
    accepted = delivered = cancelled = blocked = 0

    def view(edge, ready):
        valid = bool(pending and pending[0][0] <= edge)
        return dict(ready_in=int(len(pending) < 3 or ready), valid_out=int(valid),
                    data_out=pending[0][1] if valid else 0)

    for n, (rst, value, ready) in enumerate(inputs, 1):
        before = view(n, ready)
        if rst:
            cancelled += len(pending)
            pending.clear()
        else:
            if before["valid_out"] and ready:
                pending.popleft()
                delivered += 1
            elif before["valid_out"]:
                blocked += 1
            if value is not None and before["ready_in"]:
                pending.append((n + 3, value))
                accepted += 1
        pins = dict(rst=rst, valid_in=int(value is not None),
                    data_in=value if value is not None else (0 if n <= 9 else 171), ready_out=ready)
        rows.append((pins, view(n + 1, ready), before))
    if pending or accepted != delivered + cancelled:
        raise ValueError("unaccounted chain data")
    return rows, dict(accepted=accepted, delivered=delivered, cancelled=cancelled,
                      blocked_outputs=blocked, latency=3)


def experiment(work, top, library):
    """Keep the actual generated Chain unchanged. The other three tops are handwritten."""
    if top == "Chain":
        path = work / "Chain.xum" if library else HERE / "Chain.xum"
        if library:
            path.write_text(chain(3).text())
            if sha256(path.read_bytes()).hexdigest() != "848f216c94e11bafc28a55cfde3a59a65d1cfe3368824575b1690595a4636417":
                raise ValueError("round-one Chain changed")
        sources = [path]
        graph = {"Chain": {}}
        widths = [8, 8, 8]
        rows, coverage = chain_suite()
        inputs, outputs, faults = CHAIN_IN, CHAIN_OUT, CHAIN_FAULTS
    elif top == "FixedPipe":
        sources = [ROOT / p for p in fixed.SOURCES]
        if library:
            sources[0] = HERE / "FixedPipe.xum"
        graph = {name: dict(children) for name, children in fixed.GRAPH.items()}
        widths = [33, 26, 24]
        rows, coverage = fixed.suite()
        inputs, outputs, faults = fixed.INPUTS, fixed.OUTPUTS, FIXED_FAULTS
    else:
        raise ValueError(top)
    if library:
        sources.append(ELASTIC)
        for i, w in enumerate(widths):
            name = f"Elastic$W${w}"
            graph[top][f"s{i}"] = name
            graph[name] = {}
    spec = SimpleNamespace(SOURCES=sources, GRAPH=graph, INPUTS=inputs, OUTPUTS=outputs,
                           FAULTS=faults if library else {})
    return spec, rows, coverage
