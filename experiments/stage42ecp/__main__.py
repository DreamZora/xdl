"""Remap the six ECP5 read sockets, audit both libraries and probe the RAM boundary."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from ..stage7d.measure import digest
from ..stage39b.shared import require
from ..stage39ecp.audit import inspect_case
from ..stage39ecp.flow import BOARD, build, resolve, setup, top
from . import ARCHIVE, CASES, HERE
from .boundary import exercise, replay_extra
from .layout import inspect
from .models import libraries, raw


def rebuild(base, compilers, candidate, jobs):
    target = resolve(BOARD/"target.toml").lock()
    model, runner, command, tools = setup(base, target)
    models = libraries(base, model.parent.parent, candidate)
    command += ["--out-of-context", "--detailed-timing-report", "--freq", "25"]
    tools.update(command=command, model=digest(model),
                 chipdb=target["packages"][target["selected"]["device"]]["config"]["chipdb_sha256"],
                 compilers={k: digest(path) for k, path in compilers.items()})
    require(tools == ARCHIVE["tools"] | dict(compilers=tools["compilers"]), "changed 39b tools")
    tools["libraries"] = {k: digest(v) for k, v in models.items()}

    def run(key):
        depth, variant = key
        folder = base/f"{depth}-{variant}"
        build(base, compilers, model, runner+command, depth, variant)
        # Includes the distributed fallback, its mapped replay and both physical routes.
        require(inspect_case(base, depth, variant) == CASES[key], "changed 39b case")
        mapped = top(folder/"native.json")
        layout = inspect(mapped, depth, variant, top(folder/"native.routed.json", "top"))
        results = raw(folder, models, mapped, depth, variant)
        edges = exercise(folder, models["v0.52"], depth, variant, layout)
        return dict(depth=depth, variant=variant, bits=16*depth, layout=layout, models=results,
                    boundary=edges, distributed_extra=replay_extra(folder),
                    source=CASES[key]["output_sha256"], netlist=digest(folder/"native.v"),
                    fallback=CASES[key]["distributed"]["trace"])

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        rows = list(pool.map(run, sorted(CASES)))
    require(tools["compilers"] == {k: digest(path) for k, path in compilers.items()},
            "compiler changed")
    return dict(tools=tools, cases=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="fresh directory")
    parser.add_argument("--models", type=Path, required=True, help="pinned 0.72 techlibs root")
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--rtl", type=Path, default=Path("target/forward/release/xumi"))
    parser.add_argument("--word", type=Path, default=Path("target/word/release/xumi"))
    parser.add_argument("--jobs", choices=(1, 2, 3), type=int, default=2)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    base = args.out.resolve()
    compilers = dict(default=args.compiler.resolve(strict=True), forward_sv=args.rtl.resolve(strict=True),
                     forward_il=args.word.resolve(strict=True))
    base.mkdir(parents=True)
    result = rebuild(base, compilers, args.models.resolve(strict=True), args.jobs)
    (base/"results.json").write_text(json.dumps(result, indent=2, sort_keys=True)+"\n")
    if args.compare:
        saved = json.loads((HERE/"results.json").read_bytes())
        print("different compilers", saved["tools"]["compilers"] != result["tools"]["compilers"])
        saved["tools"]["compilers"] = result["tools"]["compilers"]
        require(saved == result, "results differ")
    print("6 DP16KD mappings unverified, distributed fallback replayed for each")


if __name__ == "__main__":
    main()
