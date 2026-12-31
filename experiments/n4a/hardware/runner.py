"""Generate each project once, then compare both synthesis branches independently."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...stage7d.measure import digest
from . import TARGETS
from .bench import branch, freeze
from .build import build, gate_replay
from .report import provenance, validate, versions


def verify(root, compiler, prepare, inspect, jobs, targets, *, guard=True):
    stage = root/"stage"
    ports, args, expected = prepare(stage, compiler)
    top = ports.name
    graph, source = provenance(stage, compiler, args, expected)
    trace = freeze(root, ports, top=top)
    trace["vectors_sha256"] = digest(stage/"vectors.jsonl")
    del ports.vectors

    def target_run(name):
        folder = root/name
        export, build_cost = build(stage, folder, compiler, args, name, top=top)
        if export["sha256"] != source["outputs"][name]["sha256"]:
            raise ValueError(f"{name}: export differs from netmap")
        report = inspect(folder, ports, graph, name)
        costs = {"build": build_cost}
        packed = {}
        for step in ("raw", "mapped"):
            if step == "raw" and name != "gates":
                costs[step] = branch(root, name, step, trace)
            else:
                packed[step], costs[step] = gate_replay(root, name, step, trace, top=top, guard=guard)
        return dict(**report, export=export, roundtrip=packed,
                    replayed=dict.fromkeys(("raw", "mapped"), trace["samples"])), costs

    record = dict(source=source, trace=trace, results={})
    costs = {}
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        tasks = {pool.submit(target_run, name): name for name in targets}
        for future in as_completed(tasks):
            name = tasks[future]
            record["results"][name], costs[name] = future.result()
            print(f"{top} {name} raw + mapped {trace['samples']} samples passed", flush=True)
    validate(record, targets)
    return record, costs


def save(path, value):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True)+"\n")


def run(profiles, setup, archive):
    parser = ArgumentParser()
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--target", choices=TARGETS)
    parser.add_argument("--jobs", type=int, choices=range(1, 5), default=1)
    parser.add_argument("--per-bit-enables", action="store_true",
                        help="keep one always per storage bit in the raw gates replay")
    parser.add_argument("--json", type=Path)
    parser.add_argument("--cost", type=Path)
    parser.add_argument("--check", action="store_true", help="only check the saved full report offline")
    if len(profiles) > 1:
        parser.add_argument("--profile", choices=profiles)
    options = parser.parse_args()
    if options.check:
        if options.target or getattr(options, "profile", None) or options.cost or options.per_bit_enables:
            parser.error("--check requires a full report")
        data = json.loads((options.json or archive).read_bytes())
        if data["profiles"].keys() != set(profiles):
            raise ValueError("missing or unexpected profile")
        for item in data["profiles"].values():
            validate(item)
        print(f"{len(profiles)} archived profiles checked offline")
        return
    if getattr(options, "profile", None):
        profiles = [options.profile]
    targets = [options.target] if options.target else TARGETS
    compiler = options.compiler.resolve()
    data = dict(tools=versions(compiler), profiles={})
    costs = {}
    for profile in profiles:
        prepare, inspect = setup(profile)
        with TemporaryDirectory(prefix=f"xumi-{profile}-") as tmp:
            record, costs[profile] = verify(Path(tmp), compiler, prepare, inspect, options.jobs, targets,
                                            guard=not options.per_bit_enables)
            data["profiles"][profile] = record
    if versions(compiler) != data["tools"]:
        raise ValueError("tool changed during a replay")
    if options.json:
        save(options.json, data)
    if options.cost:
        save(options.cost, costs)
