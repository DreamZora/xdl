"""Direct std.coding calls in the two public cross-domain fixtures."""
from pathlib import Path

from ...stage80second import hierarchy

HERE = Path(__file__).resolve().parent
PREVIOUS = HERE.parents[1]/"stage80second/results.json"
ARMS = ("std-mux", "std-decode", "std-both")


def graph(top, arm):
    definitions = hierarchy(top, arm)
    for symbol in set(definitions[top].values()):
        if symbol.startswith(("std$coding$$XMux$", "std$coding$$XOneHotDecode$")):
            n = symbol.split("$N$")[1].split("$")[0]
            valid = f"std$coding$$XIndexValid$N${n}"
            definitions[symbol]["check"] = valid
            definitions[valid] = {}
    return definitions
