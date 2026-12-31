"""Pinned consumers and independent output expectations for the migration."""
from pathlib import Path

from experiments.legacy_release import ROOT
from xumi_tools.coverage import require
from xumi_tools.project import digest
from ...stage80select import Case, HERE as SELECT, addresses, ternary
from ...stage80select.checked import LIBRARY

from experiments.holdout import original

HERE = original(Path(__file__).resolve().parents[1]) / "locks"
CASES = (Case(2, 16), Case(4, 8), Case(4, 24), Case(3, 2), Case(4), Case(3))
PRIVATE = "extra/checked/IndexValid.xdl"
DUAL = LIBRARY/"dual/IndexValid.xdl"
LEGACY = LIBRARY/"checked/IndexValid.xdl"
BROKEN = DUAL.read_bytes().replace(b"drive valid = !exceeds[K - 1]", b"drive valid = 1")


def component(case):
    return "XMux" if case.w else "XOneHotDecode"


def vectors(case):
    # Distinct words, including a zero at a legal index. The register never sees a rising edge.
    words = "".join(f"{i:0{case.w}b}" for i in reversed(range(case.n))) if case.w else ""
    for index in ternary(addresses(case.n)):
        inputs = dict(clk=0, rst=0, payload=int(words+index.replace("x", "0"), 2),
                      mask=int("".join("1" if c == "x" else "0" for c in index), 2))
        yield inputs, case.expect(words+index)


def expected(case, mode):
    """Exact known/value masks. Legacy comparisons lose valid whenever the address contains X."""
    pin = next(iter(case.outputs))
    for event, (inputs, bits) in enumerate(vectors(case), 1):
        valid = bits[-1]
        if mode == "std" and inputs["mask"]:
            valid = "x"
        elif mode == "broken":
            valid = "1"
        after = {}
        for key, value in ((pin, bits[:-1]), ("valid", valid)):
            after[key] = dict(value=int(value.replace("x", "0"), 2),
                              known=int("".join("0" if c == "x" else "1" for c in value), 2))
        yield dict(event=event, after=after)


def lock_value(root, dual):
    """Independent list of required active, private and unused members, including transitive imports."""
    imports, libraries = {}, {}
    roots = ["stdlib"]

    def include(directory, key, library, declared, public, private):
        for file in (declared, *public, *private):
            name = f"{directory}/{file}.xdl"
            sha = digest(root/name)
            if file == declared:
                libraries[key] = dict(path=name, sha256=sha, used=True)
            imports[name] = dict(key=key, library=library, public=file not in private, sha256=sha,
                                 kind="library" if file == declared else "module",
                                 name=library if file == declared else file)

    include("stdlib/std", "std.coding", "Coding", "coding",
            ("XBinaryToGray", "XGrayToBinary", "XMux", "XOneHotDecode", "XOneHotEncode",
             "XPopCount", "XReduce", "XZeroCount"), ("XCount8", "XPad64"))
    if dual:
        roots.insert(0, "extra")
        include("extra/checked", "checked.select", "Checked", "select",
                ("XMux", "XOneHotDecode"), ("IndexValid",))
    return dict(format="xdl-lock-v1", dependencies=[], packages={}, target=None,
                imports=imports, libraries=libraries, library_roots=roots)


def verify_graph(case, graph, dual):
    definitions = graph["definitions"]
    top = "Cold"+case.name
    require(graph["top"] == top and definitions[top]["parameters"] == case.params, top)

    def child(node, instance, library, name, params):
        key = node["instances"][instance]["definition"]
        target = definitions[key]
        folder = "stdlib/std" if library == "std$coding" else "extra/checked"
        require(target["module"] == f"{library}$${name}" and target["parameters"] == params
                and target["source"] == f"{folder}/{name}.xdl", key)
        return target

    node = definitions[top]
    if dual:
        node = child(node, "pick", "checked$select", component(case), case.params)
        child(node, "check", "checked$select", "IndexValid", dict(N=case.n))
    child(node, "pick", "std$coding", component(case), case.params)
