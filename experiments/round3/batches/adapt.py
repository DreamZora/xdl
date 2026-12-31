"""Host bindings for the frozen components. Only Batch.xum receives edits."""

from pathlib import Path
from types import SimpleNamespace

from ...round2.elastic.cases import ELASTIC, experiment
from ...round2.elastic.trial import boundary
from ...round2.enable.check import LIB
from ...stage5.runner import edit
from . import oracle

ORIGINAL = Path(__file__).with_name("Batch.xum")
MODES = ("explicit", "stored", "elastic", "enable")


def version(work, mode):
    base = ORIGINAL.read_text()
    src = work / "Batch.xum"
    files = [src]
    graph = {"Batch": {}}
    if mode == "enable":
        graph = {"Batch": {"hold": "WordEnable$W$8"}, "WordEnable$W$8": {}}
        files.append(LIB)
        base = edit(base, "        next pending =", """        inst hold = WordEnable[W = 8](en = capture, data = octet, old = saved)
        next pending =""")
        base = edit(base, "next saved = capture ? octet : saved", "next saved = hold.value")
    elif mode in ("stored", "elastic"):
        if mode == "stored":
            # The round-two generator has fixed top/pin names. Extract the exact
            # candidate it produces. Its demonstration caller is never compiled.
            chain, _, _ = experiment(work, "Chain", True)
            boundary(work, chain, "Chain")
            lib = chain.SOURCES[-1]
            module = "Stored"
        else:
            lib = ELASTIC
            module = "Elastic"
        files.append(lib)
        label = module + "$W$21"
        graph = {"Batch": {"entry": label}, label: {}}
        base = edit(base, "        reg full: bit = 0\n        reg stored: uint[21] = 0\n", "")
        base = edit(base, "let room = !full | ready_out", "let room = entry.ready_in")
        base = edit(base, "        let last_batch", f"""        inst entry = {module}[W = 21](clk = clk, rst = rst,
            valid_in = offer, data_in = merged, ready_out = ready_out)
        let full = entry.valid_out
        let stored = entry.data_out
        let last_batch""")
        base = edit(base, """        next full = room ? offer : full
        next stored = (offer & room) ? merged : stored
""", "")
        if mode == "elastic":
            base = edit(base, "drive word_out = full ? stored : 0", "drive word_out = stored")
    elif mode != "explicit":
        raise ValueError(mode)
    src.write_text(base)
    return SimpleNamespace(SOURCES=files, GRAPH=graph, INPUTS=oracle.INPUTS, OUTPUTS=oracle.OUTPUTS,
                           FAULTS=oracle.FAULTS, SEED=0x3b7, suite=suite)


def suite():
    rows = list(oracle.frames())
    return rows, oracle.audit(rows)
