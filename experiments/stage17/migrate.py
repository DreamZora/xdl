"""Apply complete, buildable source replacements only inside the temporary project."""
from copy import deepcopy
from difflib import SequenceMatcher

from ..narrow_fix import library
from ..legacy_release import ROOT as V1
from . import HERE

# Files to replace, files retired, explicit dependencies added.
FILES = {
    "RoundRobinTx": (("RoundRobinTx",), ("Grant",), ("XRoundRobin",)),
    "BufferedRle": (("BufferedRle",), ("fifo",), ("XFifo",)),
    "Fabric": (("Fabric",), ("Slot",), ("XStored",)),
    "Fft4": (("Butterfly8", "Narrow8"), (), ("XExtend", "XNarrow")),
    "Conv": (("Quant",), (), ("XExtend", "XNarrow")),
}


def replace(top, work, case, *, historical=False):
    changed, retired, libraries = FILES[top]
    added = deleted = 0
    for name in changed:
        path = work / f"{name}.xdl"
        old, new = path.read_text(), (HERE / "trial" / path.with_suffix(".xum").name).read_text()
        for tag, a, b, c, d in SequenceMatcher(None, old.splitlines(), new.splitlines()).get_opcodes():
            if tag != "equal":
                added += d - c
                deleted += b - a
        path.write_text(new)
    for name in retired:
        path = work / f"{name}.xdl"
        deleted += len(path.read_text().splitlines())
        path.unlink()
    library_lines = 0
    for name in libraries:
        path = work / f"{name}.xdl"
        text = library(V1 / "stdlib" / "trial" / path.name, historical).read_text()
        path.write_text(text)
        library_lines += len(text.splitlines())

    graph = case.graph = deepcopy(case.graph)
    if top in ("Fft4", "Conv"):
        w = 9 if top == "Fft4" else 26
        extend = "XExtend$W$8$E$1" if top == "Fft4" else "XExtend$W$32$E$2"
        narrow = f"XNarrow$W${w}$N$8"
        graph[extend] = {}
        graph[narrow] = {}
        if top == "Fft4":
            graph["Butterfly8"].update(x=extend, y=extend)
            graph["Narrow8"] = dict(clipper=narrow)
        else:
            graph["Quant"] = dict(extend=extend, clipper=narrow)
        case.faults["wrap"] = ("XNarrow.xdl", "overflow ? bound : tail", "tail",
                                case.faults["wrap"][3])
    elif top == "Fabric":
        del graph["Slot"]
        graph[top].update(dict.fromkeys(("zero", "one", "two", "transit"), "XStored$W$12"))
        graph["XStored$W$12"] = {}
        case.faults["stale"] = ("Fabric.xdl", "one.valid_out ? one.data_out : 0",
                                 "one.data_out", case.faults["stale"][3])
    else:
        alias = "grant" if top == "RoundRobinTx" else "queue"
        del graph[graph[top][alias]]
        definition = "XRoundRobin$W$8" if top == "RoundRobinTx" else "XFifo$W$17$D$3"
        graph[definition] = {}
        graph[top][alias] = definition
        for key, (file, old, new, fault) in case.faults.items():
            if file == retired[0] + ".xdl":
                case.faults[key] = (libraries[0] + ".xdl", old, new, fault)
    return dict(replaced=list(changed), retired=list(retired), added=added, deleted=deleted,
                libraries=list(libraries), library_lines=library_lines)
