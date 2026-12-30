"""Check the actual CLI with no repository, Python or implicit library root."""
from argparse import ArgumentParser
import json
from pathlib import Path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory

from experiments.iteration.standalone import isolated_run
from experiments.stage78lang.replay import require

HERE = Path(__file__).resolve().parent
LIBRARY = ("--library-root", "lib")


def grouped(run, source, dual, widening, engine):
    # Disjoint bursts give each word time to retire; unlike the native
    # bounded check, the probe receives six different arbitrary bytes.
    payload = bytes([0x6B, 0x40, 0x83, 0x12, 0x01, 0x80])
    full = [int.from_bytes(payload[i:i+3], "little") for i in (0, 3)]
    sent, expected = (list(payload), full) if widening else (full, list(payload))
    schedule = []
    for cycle in range(104):
        item = {10+14*i: v for i, v in enumerate(sent)}.get(cycle)
        for clk in (0, 1):
            pins = dict(clk_src=clk, clk_dst=clk) if dual else dict(clk=clk)
            pins.update(src_valid=int(item is not None), src_data=item or 0,
                        rst=int(cycle == 0), dst_ready=1)
            schedule.append({"inputs":pins})
    data = "".join(json.dumps(row) + "\n" for row in schedule).encode()
    observed = list(map(json.loads, run(source, *LIBRARY, "--events", "-", "--engine", engine,
                                        data=data).splitlines()))
    require(observed.pop() == dict(status="ok", engine=engine, events=len(schedule), checked=0),
            "incomplete grouped run")
    seen = []
    for step, (event, row) in enumerate(zip(schedule, observed, strict=True)):
        if step % 2 or step < 2:
            continue
        setup = row["after"]
        if event["inputs"]["src_valid"]:
            require(setup["src_ready"] == 1, (source, "input lost", step))
        require(setup["dst_valid"] in (0, 1), (source, "unknown valid", step))
        if setup["dst_valid"]:
            seen.append(setup["dst_data"])
    require(seen == expected, (source, "delivery order", seen, expected))
    return seen


def exercise(root, exe, lib, static):
    run = isolated_run(root, exe, runtime=()) if static else isolated_run(root, exe)
    copytree(lib, root / "lib")
    for filename in ["local.json", "cross.json", "pair.json", "pair.xdl", "physical/one.jsonl"]:
        copyfile(HERE / filename, root / Path(filename).name)

    def call(*args, error=None):
        return run("wiring", *args, *LIBRARY, error=error)

    # Pin checks alone are identical for N=2 and N=3.
    pair = ("check", "pair.json", "pair.xdl")
    original = call(*pair)
    report = json.loads(original)
    require(len(report["checked"]) == 9 and report["stream"]["sampled"]["latency"] == 3,
            "incorrect three-stage check")
    call(*pair, "-P", "N=2", error="capacity >= 3, accepted 2")
    call(*pair, "-P", "N=4", error="got 4 target edges")
    source = root / "pair.xdl"
    text = source.read_text()
    for before, after in [("a.data", "b.data"), ("x.ready", "y.ready")]:
        source.write_text(text.replace(before, after))
        call(*pair, error="got pair." + after)
    source.write_text(text)
    require(original == call(*pair), "restored pair differs")

    run("wiring", "plan", "local.json", error="E_IMPORT")
    call("emit", "local.json", "crossing", error="relay.src -> relay.dst")
    expected = {
        "local": {"fifo": (1, 26), "pipeline": (3, 27)},
        "cross": {"crossing": (3, 64)},
    }
    for stem, choices in expected.items():
        contract = stem + ".json"
        plan = json.loads(call("plan", contract))
        require({c["choice"] for c in plan["candidates"]} == set(choices), plan)
        for item in plan["candidates"]:
            name = item["choice"]
            require((item["sampled"]["latency"], item["estimate"]["state_bits"]) == choices[name],
                    (name, item))
            path = name + ".xdl"
            (root / path).write_bytes(call("emit", contract, name))
            result = json.loads(call("check", contract, path))["stream"]
            for key in ["sampled", "estimate"]:
                require(result[key] == item[key], (name, key))

    diff = json.loads(run("diff", "fifo.xdl", "pipeline.xdl", *LIBRARY, "--sim", "one.jsonl",
                          "--transaction", "dst_valid&dst_ready:dst_data", "--json"))
    transfer, = diff["behavior"]["transactions"]
    require(transfer["status"] == "matching" and transfer["first_shift"] == [3, 5], transfer)
    clocks = json.loads((root / "cross.json").read_text())
    clocks["stream"]["to"]["clock"] = "clk_src"
    (root / "fault.json").write_text(json.dumps(clocks))
    call("check", "fault.json", "crossing.xdl", error="expected rising(clk_src)")
    call("check", "cross.json", "crossing.xdl")

    for dual, widen, name, latency in [(False, True, "gather", 3), (False, False, "scatter", 1),
                                       (True, True, "gather_crossing", 6),
                                       (True, False, "crossing_scatter", 4)]:
        file = "cross.json" if dual else "local.json"
        plan = json.loads((root / file).read_bytes())
        req = plan["stream"]
        req["to" if widen else "from"]["width"] = 24
        req.update(capacity=4 if dual else (3 if widen else 1),
                   latency=[latency, latency], mode="async_sync")
        (root / "group.json").write_text(json.dumps(plan))
        source = name + ".xdl"
        (root / source).write_bytes(call("emit", "group.json", name))
        call("check", "group.json", source)
        for engine in ["interpreter", "orc"] if static else ["interpreter"]:
            print(name, engine, grouped(run, source, dual, widen, engine))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--library-root", type=Path, default=Path("stdlib"))
    parser.add_argument("--static-orc", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        exercise(Path(tmp), args.compiler.resolve(strict=True), args.library_root, args.static_orc)
