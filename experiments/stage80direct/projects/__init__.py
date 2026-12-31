"""Direct std.coding calls in the two public cross-domain fixtures."""
from pathlib import Path

from ...evidence import read_bytes
from ...stage80second import hierarchy

from experiments.holdout import original

HERE = original(Path(__file__).resolve().parents[1]) / "projects"
SECOND = "20ebcc06f7d09cb80b20ceda68d5c332bc740907632f222a6f9df59663d951a5"
ARMS = ("std-mux", "std-decode", "std-both")


def second_input(name):
    return read_bytes(SECOND, Path("experiments/stage80second") / name)


def graph(top, arm):
    definitions = hierarchy(top, arm)
    for symbol in set(definitions[top].values()):
        if symbol.startswith(("std$coding$$XMux$", "std$coding$$XOneHotDecode$")):
            n = symbol.split("$N$")[1].split("$")[0]
            valid = f"std$coding$$XIndexValid$N${n}"
            definitions[symbol]["check"] = valid
            definitions[valid] = {}
    return definitions
