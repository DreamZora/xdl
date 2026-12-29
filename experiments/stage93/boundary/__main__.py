"""Compare library ownership, interface shape and live edits against isolated builds."""
import argparse
from contextlib import contextmanager
import json
from pathlib import Path
from shutil import copytree
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage13.hardware import logic
from experiments.stage62mul.__main__ import inventory
from experiments.stage91.composition import FIXTURE, LINK, MUTATIONS, REG, REJECTIONS, STAGE, TOP
from experiments.stage91.widths.cost import FORMATS
from experiments.stage92.sharing import stimuli
from experiments.stage92.sharing.__main__ import cold, hot
from experiments.stage92.sharing.hardware import harness
from experiments.stage92.sharing.layout import BAND, EDIT, WINDOW, prepare, replace, same
from experiments.stage92.wrappers import sources
from xdl_tools.wiring import read_contract
from xdl_tools.wiring.check import verify

HERE = Path(__file__).resolve().parent
CONTRACT = HERE.parents[1] / "stage92/wiring/pipeline.json"
INDEX = "blocks/demo/devices.xdl"
HELPER = "blocks/demo/in_range.xdl"
EMIT = [*FORMATS, "signature", "source-graph", "map", "netmap", "ir"]


def hardware(root, suite, rows, artifacts):
    """Check all four raw designs and their flattened, technology-independent netlists."""
    top = harness(root, suite, 3, rows)

    def run(*args):
        proc = subprocess.run(args, capture_output=True, text=True, timeout=40, cwd=root)
        if proc.returncode:
            raise RuntimeError((args, proc.stdout[-400:], proc.stderr[-400:]))
        return proc.stdout.strip()

    costs = {}
    for fmt, read in FORMATS.items():
        dut = f"dut.{fmt}"
        (root / dut).write_text(artifacts[fmt])
        if fmt in ("v", "sv"):
            run("iverilog", "-g2005" if fmt == "v" else "-g2012", "-tnull", "-s", top, dut)
        run("yosys", "-qp",
            f"{read} {dut}; hierarchy -check -top {top}; proc; check -assert; "
            "write_verilog -noattr raw.v; synth -flatten -noabc; check -assert; "
            "scc -expect 0; write_json cells.json; write_verilog -noattr mapped.v")
        costs[fmt] = logic(json.loads((root / "cells.json").read_text())["modules"][top])
        for design in (dut if fmt in ("v", "sv") else "raw.v", "mapped.v"):
            run("iverilog", "-g2012", "-s", "tb", "-o", "sim", design, "tb.sv")
            same(run("vvp", "sim"), f"checked {len(rows)}", (fmt, design))
    return costs


@contextmanager
def session(root, compiler, top, roots, params):
    """Each edit starts and ends at the same successful snapshot."""
    with subprocess.Popen([compiler, "--session-v1"], cwd=root, text=True,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as live:
        base = dict(version=1, top=top, library_roots=roots, params=params, emit=EMIT)
        failed = False

        def build(rows, *, reject=None, **options):
            nonlocal failed
            req = {**base, **options, "sim": "stim.jsonl"}
            (root / req["sim"]).write_text("".join(json.dumps(r) + "\n" for r in rows))
            clean = cold(compiler, root, req, ok=not reject)
            current = hot(live, req)
            if reject:
                failed = True
                same(current, clean, "diagnostic after a live edit")
                diag = current["diagnostic"]
                pos = diag["primary"]
                line = (root / pos["file"]).read_text().splitlines()[pos["line"] - 1]
                token = line[pos["column"]-1:pos["end_column"]-1]
                same((diag["code"], pos["file"], pos["line"], token), reject, "rejection")
                return diag
            same(current["ok"], True, "live build")
            for k in ("trace", "artifacts"):
                same(current[k], clean[k], f"live vs clean {k}")
            same(sorted(current["rebuilt"] + current["reused"]), sorted(clean["rebuilt"]),
                 "all definitions")
            same(clean["reused"], [], "cold process")
            same(current["trace"][-1], dict(status="ok", samples=len(rows), checked=len(rows),
                                             engine="interpreter"), "simulation summary")
            return current

        yield build
        live.stdin.close()
        same(live.wait(timeout=15), int(failed), "session exit")


def restored(build, baseline, rows):
    current = build(rows)
    for k in ("artifacts", "trace"):
        same(current[k], baseline[k], "reverted " + k)
    return current["rebuilt"]


@contextmanager
def edits(root, changes):
    snapshot = {root / path: (root / path).read_text() for path, _, _ in changes}
    for path, old, new in changes:
        replace(root / path, old, new)
    try:
        yield
    finally:
        for path, original in snapshot.items():
            path.write_text(original)


def provenance(artifacts, owners):
    graph = artifacts["source-graph"]
    same({f["path"]: f.get("owner") for f in graph["files"]}, owners, "actual file owners")
    for fmt in ("map", "netmap"):
        same(set(artifacts[fmt]["sources"]), set(owners), fmt + " paths")
    return {b["key"]: b["path"] for b in graph["bindings"]}


def policy(sensor, window):
    # The two consumers may disagree by design. Do not derive either expectation
    # from the other consumer's observable result.
    for row in stimuli("monitor", dict(W=3)):
        pins = row["inputs"]
        lo, hi, addr = pins["lo"], pins["hi"], pins["addr"]
        hit = lo <= addr < hi + window
        alarm = not (lo <= pins["sample"] < hi + sensor)
        yield dict(inputs=pins, expect=dict(alarm=int(alarm), hit=int(hit),
                                           offset=addr - lo if hit else 0))


def mismatch(actual, wanted):
    differing = [i for i, (sample, row) in enumerate(zip(actual, wanted, strict=True))
                 if sample["after"] != row["expect"]]
    first = differing[0]
    same((first, len(differing)), (0, 288), "independent vs joint update")
    return dict(count=len(differing), first=first + 1, inputs=wanted[first]["inputs"],
                expected=wanted[first]["expect"], actual=actual[first]["after"])


def monitor(root, compiler):
    prepare(root, "monitor", False)
    folders = ["blocks"]
    rows = list(policy(False, False))
    both = list(policy(True, True))
    results = {}
    with session(root, compiler, "Monitor.xdl", folders, dict(W=3)) as build:
        baseline = build(rows)
        originals = {path: (root / path).read_text() for path in [BAND, WINDOW, INDEX, "Monitor.xdl"]}

        def case(name, vectors, snapshot, expected_reuse=()):
            art = snapshot["artifacts"]
            same(art["signature"], baseline["artifacts"]["signature"], "public signature")
            same(sorted(snapshot["reused"]), sorted(expected_reuse), name + " clean closure")
            private = name.startswith("private")
            owners = {"Monitor.xdl": None, INDEX: None}
            if private:
                owners.update(dict.fromkeys(["blocks/demo/band.xdl", "blocks/demo/window.xdl",
                                             HELPER], INDEX))
            else:
                owners.update(dict.fromkeys([BAND, WINDOW], INDEX))
            paths = provenance(art, owners)
            same(paths, {"demo.devices": INDEX}, "library resolution")
            stats = results[name] = dict(rebuilt=snapshot["rebuilt"], reused=snapshot["reused"],
                                         paths=len(art["netmap"]["paths"]),
                                         cost=hardware(root, "monitor", vectors, art))
            if name in ("sensor", "window", "joint"):
                other = both if name != "joint" else list(policy(True, False))
                stats["against_other_policy"] = mismatch(snapshot["trace"][:-1], other)

        case("local", rows, baseline)
        for name, targets, reuse in [
            ("sensor", [BAND], ["demo$devices$$Window$W$3"]),
            ("window", [WINDOW], ["demo$devices$$Band$W$3"]),
            ("joint", [BAND, WINDOW], []),
        ]:
            with edits(root, [(f, *EDIT["range"]) for f in targets]):
                vectors = list(policy(BAND in targets, WINDOW in targets))
                case(name, vectors, build(vectors), reuse)
            results[name]["undo"] = restored(build, baseline, rows)

        # Replace both consumers with modules sharing a private comparator.
        (root / "Monitor.xdl").write_text((HERE / "scope/Monitor.xdl").read_text())
        copytree(HERE / "scope/demo", root / "blocks/demo", dirs_exist_ok=True)
        private = build(rows)
        case("private", rows, private)
        with edits(root, [(HELPER, *EDIT["range"])]):
            case("private_joint", both, build(both))
        results["private_joint"]["undo"] = restored(build, private, rows)
        for local, common in (("local", "private"), ("joint", "private_joint")):
            same(results[local]["cost"], results[common]["cost"], "local vs private cost")

        with edits(root, [("Monitor.xdl", "devices.band", "devices.in_range")]):
            results["private_access"] = build(
                rows, reject=("E_VISIBILITY", "Monitor.xdl", 6, "devices.in_range"))
        restored(build, private, rows)

        # F55: verify each publishing index in a separate graph, including the
        # case where a missing private member is present as an unrelated --lib.
        alternate = "blocks/demo/alternate.xdl"
        (root / alternate).write_text((root / INDEX).read_text())
        results["second_key"] = {}
        with edits(root, [("Monitor.xdl", "import demo.devices", "import demo.alternate as devices")]):
            alt = build(rows)
            graph = alt["artifacts"]["source-graph"]
            members = {f["path"]: f.get("owner") for f in graph["files"] if f.get("owner")}
            same(members, dict.fromkeys(["blocks/demo/band.xdl", "blocks/demo/window.xdl",
                                         HELPER], alternate), "second index")
            with edits(root, [(alternate, 'private in_range from "in_range.xdl"', "")]):
                for label, libs in [("absent", []), ("global", [HELPER])]:
                    diag = build(rows, libs=libs, reject=("E_MODULE", "blocks/demo/band.xdl",
                                                          2, "in_range"))
                    same("library demo.alternate" in diag["message"], True, "repair scope")
                    same("--lib" in diag["message"], False, "avoid global fallback")
                    results["second_key"][label] = diag
            restored(build, alt, rows)
        restored(build, private, rows)
        for path, text in originals.items():
            (root / path).write_text(text)
        results["private"]["undo"] = restored(build, baseline, rows)
    return results


def interface(art, name, ports, grouped, reordered):
    unit = art["ir"]["definitions"][name]
    fields = unit.get("interface_pins", {})
    for fmt in ("map", "netmap"):
        same(art[fmt]["definitions"][name].get("interface_pins", {}), fields, "mapped interface")
    expected = {}
    order = ["valid", "data", "ready"] if reordered else ["data", "valid", "ready"]
    for port, role in zip(ports, ["sink", "source"], strict=True):
        for field in order:
            key = port + "_" + field
            expected[key] = (role, f"{port}.{field}")
            incoming = (role == "sink") != (field == "ready")
            same(unit["signals"][key]["direction"], "input" if incoming else "output", key)
    same({k: (v["role"], v["path"]) for k, v in fields.items()},
         expected if grouped else {}, "directional fields")
    pins = ["clk", "rst", *expected] + (["mirror_data"] if name == "Top" else [])
    for fmt in ("v", "sv"):
        header = art[fmt].split(f"module {name}(")[1].split(");")[0]
        same([line.split("//")[0].strip().rstrip(",").split()[-1] for line in header.splitlines()
              if line.split("//")[0].strip()], pins, fmt + " port order")
    return dict(fields=len(fields), order=pins)


def pipeline(root, compiler):
    copytree(FIXTURE, root)
    roots = ["blocks", "storage"]
    params = dict(N=3, W=3)
    rows = list(stimuli("pipe", params))
    results = {}
    spec, layouts = read_contract(CONTRACT)
    failures = results["failures"] = {}
    with session(root, compiler, TOP, roots, params) as build:
        baseline = build(rows)
        base_art = baseline["artifacts"]
        # A valid but different pipeline sits beside the importer and the
        # working directory. It must not be selected unless explicitly bound.
        copytree(root / "blocks/demo", root / "demo")
        replace(root / "demo/Stage.xdl", "drive b.valid=r.valid", "drive b.valid=!r.valid")
        copytree(root / "storage/parts", root / "blocks/demo/parts")
        replace(root / "blocks/demo/parts/Register.xdl", "choose(load,d,saved)", "choose(!load,d,saved)")
        restored(build, baseline, rows)

        def case(name, snapshot, *, merged=False, link=()):
            art = snapshot["artifacts"]
            same(snapshot["trace"], baseline["trace"], "pipeline phases")
            owners = {TOP: None, "blocks/demo/pipe.xdl": None, STAGE: "blocks/demo/pipe.xdl"}
            if not merged:
                owners.update({"storage/parts/regbank.xdl": None, REG: "storage/parts/regbank.xdl"})
            selected = provenance(art, owners)
            tree = inventory(art["ir"])
            state = "Top.u$gen$0." + ("saved" if merged else "bank.saved")
            same(tree["registers"][state], 4, "first stage")
            path = tree["instances"]["Top.u$gen$0"]
            if not merged:
                pins = verify(spec, layouts, art["ir"], art["map"])["checked"]
                same(len(pins), 16, "endpoint contract")
            if TOP not in link:
                same(art["signature"], base_art["signature"], "top signature")
            ports = interface(art, "Top", ("src", "dst"), True, TOP in link)
            stage = interface(art, path, ("a", "b"), not merged, merged or STAGE in link)
            costs = hardware(root, "pipe", rows, art)
            same(list(costs.values()), [dict(flops=12, combinational=0, depth=0)] * 4, name)
            results[name] = dict(top=ports, stage=stage, register=state, bits=tree["state_bits"],
                                 paths=len(tree["instances"]) + 1, bindings=selected, cost=costs["v"],
                                 rebuilt=snapshot["rebuilt"], reused=snapshot["reused"])

        case("manual", baseline)
        for name, targets, kind in [
            ("link_top", (TOP,), "link"),
            ("link_stage", (STAGE,), "link"),
            ("link_both", (STAGE, TOP), "link"),
            ("word_both", (REG, STAGE), "word"),
        ]:
            with edits(root, [(path, *EDIT[kind]) for path in targets]):
                case(name, build(rows), link=targets if kind == "link" else ())
            results[name]["undo"] = restored(build, baseline, rows)

        for name in ("fields", "merged"):
            merged = name == "merged"
            changes = [(path, (root / path).read_text(), text)
                       for path, text in sources(name).items() if (root / path).read_text() != text]
            with edits(root, changes):
                case(name, build(rows, library_roots=roots[:1] if merged else roots), merged=merged)
            results[name]["undo"] = restored(build, baseline, rows)

        for name, selected, reject in [
            ("missing_root", ["blocks"], REJECTIONS["missing_root"]),
            ("missing_top_root", ["storage"], ("E_IMPORT", TOP, 1, "demo.pipe")),
            ("collision", [*roots, "blocks/demo"], REJECTIONS["collision"]),
            ("reverse_collision", ["blocks/demo", *roots], REJECTIONS["collision"]),
        ]:
            failures[name] = build(rows, library_roots=selected, reject=reject)
            restored(build, baseline, rows)
        same(failures["collision"], failures["reverse_collision"], "root order")

        for name, mutation, reject in [
            ("missing_import", (STAGE, "import parts.regbank as R", ""),
             ("E_IMPORT", STAGE, 6, "R.Register")),
            ("nonlocal", (TOP, "mirror.b.data", "mirror.r"), ("E_NAME", TOP, 21, "r")),
            ("missing_interface", (STAGE, LINK, ""), ("E_INTERFACE", STAGE, 2, "Link")),
            ("stage_word", (STAGE, *EDIT["word"]), REJECTIONS["different_layout"]),
            *((key, MUTATIONS[key], REJECTIONS[key])
              for key in ("different_layout", "foreign_function", "wrong_direction")),
        ]:
            with edits(root, [mutation]):
                failures[name] = build(rows, reject=reject)
            restored(build, baseline, rows)

        for name, selected, path, line, field in [
            ("adjacent_top", [".", "storage"], "demo/Stage.xdl", 19, "valid"),
            ("adjacent_nested", ["blocks", "blocks/demo"], "blocks/demo/parts/Register.xdl", 21, "b.data"),
        ]:
            # Selecting the decoys deliberately must fail on behavior, not
            # on an invalid library header or a missing external dependency.
            graph = cold(compiler, root, dict(version=1, top=TOP, library_roots=selected,
                                              emit=["source-graph"]))["artifacts"]["source-graph"]
            same(path in {f["path"] for f in graph["files"]}, True, "explicit decoy selection")
            diag = build(rows, library_roots=selected, reject=("E_MISMATCH", TOP, line, field))
            results[name] = dict(file=path, diagnostic=diag)
            restored(build, baseline, rows)

        short = build(list(stimuli("pipe", dict(N=2, W=3))), params=dict(N=2, W=3))
        actual, target = next((a, b) for a, b in zip(short["trace"], baseline["trace"]) if a != b)
        same((actual["sample"], actual["before"]), (4, target["before"]), "shorter chain")
        results["early"] = dict(actual=actual, expected=target)
        restored(build, baseline, rows)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xdl"))
    compiler = parser.parse_args().compiler.resolve(strict=True)
    with TemporaryDirectory() as tmp:
        result = {name: run(Path(tmp) / name, compiler)
                  for name, run in [("monitor", monitor), ("pipeline", pipeline)]}
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
