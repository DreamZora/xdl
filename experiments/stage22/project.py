"""Audit ordinary logical imports, selected implementations and their clock contracts."""
import json

from ..rtl_map.audit import require, token
from ..stage5.runner import edit
from ..stage7a.runner import check_hierarchy, invoke, success
from ..stage7d.measure import digest
from ..stage13 import library
from ..legacy_release import source as fixture
from .cases import EXAMPLES, FAULTS, GROUPS, IMPORTS, LIB, NEW, REF

NAMES = dict(bits="Bits", numeric="Numeric", flow="Flow", storage="Storage",
             arb="Arbitration", cdc="Crossing")


def module(name):
    return (LIB if name in NEW else LIB.parent / "trial") / (name + ".xdl")


def definition(group, name, **params):
    return f"std${group}$${name}" + "".join(f"${key}${v}" for key, v in params.items())


def graph(case, variant):
    p = case.params
    w = p.get("W")
    if variant == "explicit":
        children = {}
    elif case.name == "MaskedPick":
        children = dict(merged=definition("bits", "XMaskMerge", W=w),
                        pick=definition("bits", "XFirstOne", W=w))
    elif case.name == "Quantize":
        f, n = p["F"], p["N"]
        r = w - f + 1
        children = dict(quant=definition("numeric", "XRoundEven", W=w, F=f),
                        clip=definition("numeric", "XNarrow", W=r, N=n),
                        widen=definition("numeric", "XExtend", W=n, E=r-n))
    elif case.name == "GrantPair":
        children = dict(grant=definition("arb", "XRoundRobin", W=w),
                        queue=definition("flow", "XCutReady", W=w+1))
    elif case.name == "StoredFifo":
        children = dict(slot=definition("flow", "XStored", W=w),
                        queue=definition("storage", "XFifo", W=w, D=p["D"]))
    elif case.name == "LevelMonitor":
        children = dict(bridge=definition("cdc", "XLevelSync"))
    else:
        raise ValueError(case.name)
    return {case.name: children, **{kind: {} for kind in children.values()}}


def prepare(work, binary, case, variant, *, rc1=False):
    source = (REF if variant == "explicit" else EXAMPLES) / (case.name + ".xdl")
    inputs = [source]
    cmd = [binary, str(source)]
    if variant != "explicit":
        for group in IMPORTS[case.name]:
            lib = LIB / (group + ".xdl")
            inputs.extend([lib, *map(module, GROUPS[group])])
            cmd.extend(["--library", f"std.{group}={lib}"])
        for key, value in case.params.items():
            cmd.extend(["-P", f"{key}={value}"])
    for path in inputs:
        (work / path).parent.mkdir(parents=True, exist_ok=True)
        (work / path).write_bytes(library(fixture(path), "rc1" if rc1 else False).read_bytes())
    fault = None
    if variant == "fault":
        path, old, new, fault = FAULTS[case.name]
        path = work / path
        path.write_text(edit(path.read_text(), old, new))
        n, phase, pin, want, got = fault
        require(want != got and case.vectors[n-1][2 if phase == "before" else 1][pin] == want,
                f"invalid fault {fault}")
    return cmd, {str(p): digest(work / p) for p in inputs}, fault


def signature(case, data):
    for direction in ("inputs", "outputs"):
        expected = getattr(case, direction)
        actual = {k: v["width"] for k, v in data[direction].items()}
        require(actual == expected, f"{case.key} wrong {direction} {actual}")
        for pin, width in expected.items():
            vectors = {"prior", "replacement", "mask", "selected", "rounded", "residue",
                       "data_a", "data_b", "data_in", "data_out", "fifo_used"}
            kind = "bit"
            if pin.startswith("clk"):
                kind = "clock"
            elif pin in ("rst_src", "rst_dst_n"):
                kind = "reset"
            elif pin in vectors and case.name != "LevelMonitor":
                kind = f"uint[{width}]"
            require(data[direction][pin]["type"] == kind, f"{case.key} type of {pin}")
    clocks = {}
    for domain, info in data["domains"].items():
        reset = info["reset"]
        clocks[domain] = [info["clock"], info["edge"], reset["signal"], reset["mode"],
                          reset["active_high"], reset["release_stages"]]
    expected = {}
    if case.name == "LevelMonitor":
        expected = dict(src=["clk_src", "rising", "rst_src", "sync", True, 0],
                        dst=["clk_dst", "falling", "rst_dst_n", "async_sync", False, 2])
    elif case.domains:
        expected = dict(default=["clk", "rising", "rst", "sync", True, 0])
    require(expected == clocks, f"{case.key} wrong clock contract {clocks}")
    return clocks


def audit(work, cmd, case, variant, sources):
    def emit(kind):
        return json.loads(success(invoke(work, cmd, "--emit", kind)))

    controls = signature(case, emit("signature"))
    base = cmd[:cmd.index("-P")] if "-P" in cmd else cmd
    inventory = json.loads(success(invoke(work, base, "--emit", "sources")))
    require({row["path"]: row["sha256"] for row in inventory["files"]} == sources, "source files")
    if variant != "explicit":
        bindings = inventory["bindings"]
        require({row["key"] for row in bindings} == {"std." + g for g in IMPORTS[case.name]},
                "logical keys")
        for row in bindings:
            group = row["key"].split(".")[-1]
            alias = {"bits": "B", "numeric": "Q"}.get(group, group)
            if group == "flow" and case.name == "GrantPair":
                alias = "F"
            require(row["library"] == NAMES[group] and row["local"] == alias
                    and row["path"] == str(LIB / (group + ".xdl")) and row["source"] == cmd[1],
                    f"binding {row}")
            public = {item["name"] for item in inventory["files"] if item.get("key") == row["key"]
                      and item["kind"] == "module" and item["public"]}
            require(public == set(GROUPS[group]), f"{group} exports {public}")
    mapping = emit("netmap")
    expected = graph(case, variant)
    check_hierarchy(mapping["definitions"], expected)
    paths = {case.name: case.name, **{f"{case.name}.{k}": v for k, v in expected[case.name].items()}}
    require(mapping["sources"] == sources and mapping["paths"] == paths, "incomplete mapping")
    root = mapping["definitions"][case.name]
    for site, name in expected[case.name].items():
        item = mapping["definitions"][name]
        local, *params = name.split("$$")[1].split("$")
        path = module(local)
        require(item["source"] == str(path) and
                token((work / path).read_bytes().splitlines(), item["at"]).decode() == local,
                f"{name} declaration")
        require(item["parameters"] == {k: int(v) for k, v in zip(params[::2], params[1::2], strict=True)},
                f"{name} parameters")
        call = root["instances"][site]
        require(token((work / cmd[1]).read_bytes().splitlines(), call["source"]).decode() == site,
                f"{name} call")
        for clock, _, reset, *_ in controls.values():
            for pin in (clock, reset):
                require(call["pins"][pin]["references"] == [pin], f"{name} clock or reset swap")
    return dict(clocks=controls, paths=paths, outputs=mapping["outputs"])


def refusal(work, cmd, code, detail):
    result = invoke(work, cmd)
    require(result.returncode == 1 and not result.stdout and code + ":" in result.stderr
            and detail in result.stderr, f"expected {code} on {detail}, got {result.stderr}")
    return result.stderr.strip()


def boundaries(work, binary, cases, *, rc1=False):
    results = {}
    for case in cases:
        cmd, _, _ = prepare(work, binary, case, "group", rc1=rc1)
        # Exercise installed defaults without parameter overrides.
        base = cmd[:cmd.index("-P")] if "-P" in cmd else cmd
        if case.name == "LevelMonitor":
            mode, path, count = "--events", fixture("examples/clocks/level.jsonl"), 59
        else:
            mode, path = "--sim", fixture(EXAMPLES) / (case.name + ".jsonl")
            count = dict(MaskedPick=4, Quantize=6, GrantPair=10, StoredFifo=10)[case.name]
        summary = json.loads(success(invoke(work, base, mode, path)).splitlines()[-1])
        require(summary["checked"] == count, f"incomplete example {case.key}")
        if case.name == "MaskedPick":
            results["unbound"] = refusal(work, base[:2], "E_IMPORT", "std.bits")
            pick = base
        elif case.name == "Quantize":
            for param in ("F=0", "F=10", "N=1", "N=2", "N=8"):
                code = "E_PARAM" if param == "F=0" else "E_CONSTRAINT"
                results[param] = refusal(work, [*base, "-P", param], code, "Quantize")
        elif case.name == "StoredFifo":
            results["D=0"] = refusal(work, [*base, "-P", "D=0"], "E_PARAM", "StoredFifo")

    # All seven original files are now present. Mixing their two owners is
    # an input error, even if no additional instance is requested.
    trial = LIB.parent / "trial.xdl"
    (work / trial).write_bytes(fixture(trial).read_bytes())
    path = work / pick[1]
    original = path.read_text()
    path.write_text('import Trial from "../../stdlib/trial.xdl"\n' + original)
    results["overlap"] = refusal(work, pick, "E_LIBRARY", "XMaskMerge.xdl")
    path.write_text(original)

    mapping = success(invoke(work, pick, "--emit", "netmap"))
    (work / "previous.json").write_text(mapping)
    declaration = work / LIB / "bits.xdl"
    old = declaration.read_text()
    declaration.write_text("// declaration moved down one line\n" + old)
    results["stale"] = refusal(work, [*pick, "--verify-map", "previous.json"],
                               "E_STALE_MAP", "bits.xdl")
    declaration.write_text(old)
    require(mapping == success(invoke(work, pick, "--emit", "netmap")), "failed to restore declaration")
    return results
