"""Build an isolated consumer and audit the actual hierarchy and pin trace."""
from collections import Counter
import json
from pathlib import Path
from shutil import copytree

from ...stage6a.oracle import _unique_object
from ...stage7a.runner import invoke
from ...stage8b.simulation.trace import validate
from .workloads import check_image


HERE = Path(__file__).resolve().parent
FORMATS = ("sv", "v", "rtlil", "gates")


def prepare(folder, compiler, job):
    copytree(HERE / "design", folder, dirs_exist_ok=True)
    copytree(HERE.parents[2] / "stdlib", folder / "stdlib")
    args = [compiler, "engine.xum", "--library-root", "grid", "--library-root", "spill",
            "--library-root", "stdlib"]
    for name, value in job.params.items():
        args += ["-P", f"{name}={value}"]
    return args


def check_cli(result):
    if result.returncode or any("NOTICE N_UNVERIFIED_PARAMS" not in line
                                for line in result.stderr.splitlines()):
        raise ValueError(f"{result.args}: {result.stderr[:600]}")


def build(work, args, *options):
    result = invoke(work, args, *options, timeout=300)
    check_cli(result)
    return result.stdout


def census(work, args, job, case):
    sources = json.loads(build(work, args[:args.index("-P")], "--emit", "sources"))
    libraries = {b["key"]: b["path"] for b in sources["bindings"]}
    if libraries != {"std.queues": "stdlib/std/queues.xum",
                     "tensor.compute": "grid/tensor/compute.xum",
                     "tensor.results": "spill/tensor/results.xum"}:
        raise ValueError(f"wrong sources {libraries}")
    ir = json.loads(build(work, args, "--emit", "ir"))
    definitions, root = ir["definitions"], ir["top"]
    modules = Counter()
    registers = memory = nodes = signals = height = 0

    def visit(key, level):
        nonlocal registers, memory, nodes, signals, height
        v = definitions[key]
        modules[v["module"]] += 1
        height = max(height, level)
        signals += len(v["signals"])
        nodes += len(v["nodes"])
        registers += sum(s["width"] for s in v["signals"].values() if s["role"] == "register")
        memory += sum(m["width"] * m["depth"] for m in v.get("memories", {}).values())
        for child in v.get("instances", {}).values():
            visit(child["definition"], level + 1)
    visit(root, 0)
    for kind, ports in [("input", case.ports.inputs), ("output", case.ports.outputs)]:
        actual = {k: s["width"] for k, s in definitions[root]["signals"].items()
                  if s["direction"] == kind}
        if actual != ports:
            raise ValueError(f"{kind} pin mismatch {actual}")
    pe = job.rows * job.cols
    expected = Counter({"engine": 1, "std$queues$$delay": 1, "tensor$compute$$panel": 1,
                        "tensor$compute$$column": job.cols, "tensor$compute$$mac": pe,
                        "tensor$compute$$product": pe, "tensor$results$$image": 1,
                        "tensor$results$$bank": job.banks})
    if modules != expected or memory != job.depth * job.rows * 32:
        raise ValueError(f"wrong hierarchy or storage: {modules}, {memory}")
    words = [job.k, job.params["X"], job.params["Y"], job.cols, job.depth]
    ctrl = sum((word - 1).bit_length() for word in words) + 3
    pipe = (8 * (job.rows + job.cols) + 3) * job.latency
    if registers != ctrl + pipe + 32 * pe:
        raise ValueError(f"wrong register count {registers} vs {ctrl}+{pipe}+32*{pe}")
    own = [work / item["path"] for item in sources["files"]
           if not item["path"].startswith("stdlib/")]
    return dict(files=len(sources["files"]), user_files=len(own),
                user_lines=sum(len(f.read_text().splitlines()) for f in own),
                libraries=libraries, modules=modules, instances=sum(modules.values()) - 1,
                specializations=len(definitions), depth=height, registers=registers,
                storage_bits=memory, nodes=nodes, signals=signals)


def signed_lane(word, lane):
    bits = (word >> (32 * lane)) & 0xffffffff
    return bits - (1 << 32) if bits >= (1 << 31) else bits


def simulate(work, args, job, case, compare_image=False):
    with (work / "stimuli.jsonl").open("w") as f:
        for inputs, _, _ in case.rows:
            print(json.dumps(dict(inputs=inputs)), file=f)
    writes, scans, accepts = {}, {}, 0
    final = last_wait = 0
    with (work / "trace.jsonl").open("w+") as f:
        result = invoke(work, args, "--sim", "stimuli.jsonl", "--batch-size", "127",
                        timeout=300, output=f)
        check_cli(result)
        f.seek(0)
        for i, (inputs, after, before) in enumerate(case.rows, 1):
            actual = json.loads(f.readline(), object_pairs_hook=_unique_object)
            if i > 1:
                validate(actual["before"], case.ports.outputs, False)
            validate(actual["after"], case.ports.outputs, False)
            if actual != dict(sample=i, before=before, after=after):
                raise ValueError(f"sample {i}: expected {(before, after)}, got {actual}")
            prev = actual["before"]
            if inputs["rst"]:
                accepts = 0
                continue
            accepts += inputs["valid_in"] & prev["ready_in"]
            if prev["valid_out"]:
                if inputs["ready_out"]:
                    if prev["write_addr"] in writes:
                        raise ValueError(f"duplicate address at {i}")
                    writes[prev["write_addr"]] = prev["write_data"]
                    if prev["last"]:
                        final = i
                elif prev["last"]:
                    last_wait += 1
            if prev["finished"]:
                scans[inputs["scan"]] = prev["read_data"]
        done = dict(checked=0, samples=i, status="ok", engine="interpreter")
        if json.loads(f.readline()) != done or f.read():
            raise ValueError("short or extraneous trace")
    if (list(writes) != list(range(job.depth)) or writes != scans or last_wait != 7 or
            final != len(case.rows) - job.depth or accepts != job.params["Y"] * job.params["X"] * job.k):
        raise ValueError("incomplete transaction sequence")
    matrix = []
    for r in range(job.m):
        tile, lane = divmod(r, job.rows)
        words = [scans[tile * job.n + c] for c in range(job.n)]
        matrix.append([signed_lane(word, lane) for word in words])
    if matrix != case.result:
        raise ValueError("RAM image differs from signed dot products")
    stats = dict(samples=i, accepts=accepts, writes=len(writes), scans=len(scans),
                 final_write=final, final_stalls=last_wait, complete_outputs=job.m * job.n,
                 active_terms=job.m * job.k * job.n,
                 partial_slots=accepts * job.rows * job.cols, notices=result.stderr.splitlines())
    if compare_image:
        stats["software_layout"] = check_image(matrix)
    return stats
