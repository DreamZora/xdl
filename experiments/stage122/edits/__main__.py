"""Compare clean and resident specializations of unsigned and signed leaves."""
import argparse
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from experiments.conv.edits.session import session
from experiments.interconnect.edits import normalized
from experiments.stage5.runner import edit
from experiments.stage6a.oracle import _samples, vectors_text, verify_trace
from experiments.stage7d.check_session import request
from experiments.stage13.cases import Case
from experiments.stage78lang import require
from experiments.stage93.increment.replay import ALL
from experiments.stage97.components import compile_xumi

HERE = Path(__file__).resolve().parent
LEAVES = {"tally": "pop_count", "pick": "priority_encoder", "abs_word": "magnitude"}


def cases(width):
    """Vary signed values independently of empty, one-hot, and multi-hot words."""
    sign = 1 << (width - 1)
    mask = 2 * sign - 1
    words = sorted({0, mask, *(1 << i for i in range(width)),
                    *(mask ^ (1 << i) for i in range(width))})
    samples = []
    deltas = (-1, 0) if width == 1 else (-sign, -1, 0, sign - 1)
    for i, lanes in enumerate(words):
        delta = deltas[i % len(deltas)]
        indices = [j for j in range(width) if lanes >> j & 1]
        samples.append((dict(lanes=lanes, delta=delta & mask),
                        dict(active=len(indices), first=min(indices, default=0),
                             found=int(bool(indices)), distance=abs(delta), negative=int(delta < 0))))
    outputs = dict(active=width.bit_length(), first=max(1, (width - 1).bit_length()),
                   found=1, distance=width, negative=1)
    return Case("probe", {"W": width}, dict(lanes=width, delta=width), outputs, samples)


def check_identity(case, artifacts, root, key):
    width = case.params["W"]
    net = artifacts["netmap"]
    require(net["paths"].keys() == {"probe", *("probe." + name for name in LEAVES)}, net["paths"])
    require(net["paths"] == artifacts["map"]["paths"], "map paths disagree")
    signature = artifacts["signature"]
    for direction, layout in (("inputs", case.inputs), ("outputs", case.outputs)):
        pins = signature[direction]
        require({pin: info["width"] for pin, info in pins.items()} == layout, pins)
    for site, leaf in LEAVES.items():
        module = net["paths"]["probe." + site]
        group = "numeric" if leaf == "magnitude" else "coding"
        require(module == f"{key}${group}$${leaf}$W${width}", module)
        unit = artifacts["ir"]["definitions"][module]
        require(unit["source"] == f"{root}/{key}/{leaf}.xum", unit["source"])
        data = unit["signals"]["data_in"]
        kind = "sint" if leaf == "magnitude" else "uint"
        require(data["type"] == f"{kind}[{width}]", (module, data))


def run(work, compiler, lib, key, jit):
    top = work / "probe.xum"
    source = (HERE / top.name).read_text().replace("import trial.", f"import {key}.")
    top.write_text(source)
    for folder in ("a", "b"):
        copytree(lib / key, work / folder / key)
    report = {}
    with session(work, compiler, errors=True) as hot:
        def pair(name, width=8, root="a", error=None):
            case = cases(8 if width == 0 else width)  # Zero must fail before replay.
            (work / "vectors.jsonl").write_text(vectors_text(case))
            msg = dict(version=1, top=top.name, params={"W": width},
                       library_roots=[root] if root else [], emit=ALL, sim="vectors.jsonl")
            with session(work, compiler, errors=bool(error)) as cold:
                expected = request(cold, msg)
            actual = request(hot, msg)
            require(normalized(expected) == normalized(actual), f"{name}: stale data")
            if error:
                diagnostic = actual["diagnostic"]
                require(not actual["ok"] and diagnostic["code"] == error
                        and "artifacts" not in actual, (name, diagnostic))
                at = diagnostic["primary"]
                require(at["file"] == top.name and at["column"] < at["end_column"], at)
                report[name] = dict(code=error, at=at)
                if error == "E_MISMATCH":
                    event = diagnostic["event"]
                    require(event == dict(kind="sample", index=1, phase="after", signal="first",
                                          expected=0, actual=7, inputs=dict(delta=128, lanes=0)), event)
                    report[name]["first"] = event
                return
            require(actual["ok"], actual.get("diagnostic"))
            verify_trace(case, "\n".join(map(json.dumps, actual["trace"])))
            artifacts = actual["artifacts"]
            require(set(artifacts) == set(ALL), (name, artifacts.keys()))
            check_identity(case, artifacts, root, key)
            notices = actual.get("notices", [])
            if width == 66:
                require(len(notices) == len(LEAVES), notices)
                for note in notices:
                    require(note["code"] == "N_UNVERIFIED_PARAMS"
                            and note["parameters"] == {"W": width}, note)
                require({n["instance"] for n in notices} == {"probe." + k for k in LEAVES}, notices)
            else:
                require(not notices, notices)
            report[name] = dict(rebuilt=actual["rebuilt"], reused=actual["reused"],
                                plan_reused=actual["plan_reused"], notices=len(notices),
                                inputs=len(case.vectors))
            return artifacts

        base = pair("first")
        require(pair("repeat") == base and report["repeat"]["plan_reused"]
                and not report["repeat"]["rebuilt"], "no reuse")
        (work / "map.json").write_text(json.dumps(base["netmap"]))
        verify = [compiler, top.name, "--library-root", "a", "--verify-map", "map.json"]
        compile_xumi(work, *verify)
        for width in (1, 17, 64, 65, 66, 129):
            pair(f"width_{width}", width)
        require(pair("restore_width") == base, "retargeted specialization")
        pair("zero", 0, error="E_PARAM")
        pair("missing", root=None, error="E_IMPORT")
        top.write_text(edit(source, "data_in = delta", "data_in = lanes"))
        pair("wrong_sign", error="E_TYPE")
        top.write_text(edit(source, "priority_encoder[W = W]", "priority_encoder[W = W + 1]"))
        pair("wrong_width", error="E_TYPE")
        top.write_text(source)
        require(pair("restore_errors") == base, "error recovery")
        top.write_text(edit(source, "priority_encoder[W = W](data_in = lanes)",
                            "priority_encoder[W = W](data_in = as_uint(delta))"))
        pair("wrong_source", error="E_MISMATCH")
        top.write_text(source)
        require(pair("restore_source") == base, "mismatch recovery")
        pair("change_root", root="b")
        compile_xumi(work, compiler, top.name, "--library-root", "b", "--verify-map",
                    "map.json", error="E_STALE_MAP")
        require(pair("restore_root") == base, "source root")
        for site, leaf in LEAVES.items():
            path = work / "a" / key / f"{leaf}.xum"
            original = path.read_text()
            path.write_text("// Verify shifted source coordinates.\n" + original)
            pair(f"edit_{site}")
            compile_xumi(work, *verify, error="E_STALE_MAP")
            path.write_text(original)
            require(pair(f"undo_{site}") == base, f"undo {site}")
            compile_xumi(work, *verify)
            changed = {"probe", base["netmap"]["paths"]["probe." + site]}
            for step in ("edit_", "undo_"):
                record = report[step + site]
                require(set(record["rebuilt"]) == changed
                        and set(record["reused"]) == set(base["netmap"]["paths"].values()) - changed,
                        record)

    if jit:
        scores = {}
        for width in (1, 8, 64, 65, 66, 129):
            case = cases(width)
            (work / "vectors.jsonl").write_text(vectors_text(case))
            args = [jit, top.name, "--library-root", "a", "-P", f"W={width}",
                    "--sim", "vectors.jsonl", "--engine", "orc"]
            if width > 128:
                compile_xumi(work, *args, error="E_TARGET: LLVM ORC supports values up to 128 bits")
                scores[width] = "E_TARGET"
                continue
            lines = compile_xumi(work, *args).splitlines()
            n = len(case.vectors)
            require(json.loads(lines.pop()) == dict(status="ok", engine="orc", samples=n, checked=n), width)
            _samples(case, lines)
            scores[width] = n
        report["orc"] = scores
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--jit", type=Path)
    parser.add_argument("--standard", type=Path)
    args = parser.parse_args()
    root, key = (args.standard, "std") if args.standard else (HERE.parent / "lib", "trial")
    with TemporaryDirectory() as temp:
        rows = run(Path(temp), args.compiler.resolve(strict=True), root, key,
                   args.jit.resolve(strict=True) if args.jit else None)
        print(json.dumps(rows, indent=2))
