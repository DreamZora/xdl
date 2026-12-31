"""Use only xumi, data and the Linux runtime inside the isolated project."""
import argparse
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from ..iteration.standalone import isolated_run
from ..stage6a.oracle import vectors_text
from ..stage12d.layouts import vectors
from ..stage21.cases import case, intent
from ..stage47c.oracles import audio, decoder, queue
from ..stage72 import digest, require

RECORDS = Path("experiments/stage47b")
ENUMS = Path("experiments/stage47c")
HERE = Path("experiments/stage130records")


def simulate(run, args, rows):
    trace = list(map(json.loads, run(*args, "--sim", "-", data=rows).splitlines()))
    summary = trace.pop()
    require(summary == dict(status="ok", samples=len(trace), checked=len(trace), engine="interpreter"),
            (args, summary))
    for index, (line, actual) in enumerate(zip(rows.splitlines(), trace, strict=True), 1):
        row = json.loads(line)
        expected = dict(sample=index, before=row.get("before"), after=row["expect"])
        require(expected == actual, (args, index, expected, actual))
    return len(trace)


def codecs(root, run):
    shutil.copyfile(RECORDS / "records.json", root / "records.json")
    catalog = json.loads(run("records", "export", "records.json"))
    pixel = catalog["records"]["Pixel"]["members"][2]
    require(pixel == dict(path="axis[1].pos", pin="axis_1_pos", type="uint[3]", low=11, high=13,
                          origins=["records.json#/records/Pixel/fields/1",
                                   "records.json#/records/Position/fields/0"]), pixel)
    fields = dict(Pixel=dict(strength=8, axis_0_pos=3, axis_1_pos=3, last=1), Flags=dict(valid=1, code=1),
                  One=dict(code=1), Accept=dict(ready=1))
    samples = {}
    for name, layout in fields.items():
        file = name + ".xum"
        (root / file).write_bytes(run("records", "codec", "records.json", name))
        rows = "".join(json.dumps(row) + "\n" for row in vectors(layout)).encode()
        samples[name] = simulate(run, [file], rows)
    spec = root / "signed pair.json"
    text = (HERE / "fields.json").read_text()
    args = ["records", "codec", spec.name, "Pair"]
    spec.write_text(text.replace('"tag", 8', '"tag", 7'))
    run(*args, error="expected low 8, got 7")
    spec.write_text(text)
    (root / "pair.xum").write_bytes(run(*args))
    signature = json.loads(run("pair.xum", "--emit", "signature"))
    for name, kind in [("read_lane_1_delta", "sint[3]"), ("read_lane_1_valid", "bit"), ("read_tag", "uint[1]")]:
        require(signature["outputs"][name]["type"] == kind, name)
    samples["Pair"] = simulate(run, ["pair.xum"], (HERE / "pair.jsonl").read_bytes())
    return samples


def connections(root, run, name, binding, wrong):
    spec, fixture, _ = case(name)
    caller = root / (name + ".xum")
    libs = []
    for source in spec.SOURCES:
        # stage21 binds the original filenames in the frozen example tree.
        filename = source.with_suffix(".xum").name
        shutil.copyfile(source, root / filename)
        if filename != caller.name:
            libs.extend(["--lib", filename])
    plan = name + ".json"
    contract = name + ".intent.json"
    template = name + ".xum.in"
    for file in (plan, contract):
        shutil.copyfile(RECORDS / file, root / file)
    shutil.copyfile(Path("experiments/stage21/templates") / template, root / template)
    independent = intent(name)
    require(json.loads((root / contract).read_bytes()) == independent, contract)
    options = ["--intent", contract, *libs]
    verify = ["records", "check", "records.json", plan, caller.name, *options]
    connect = ["records", "connect", "records.json", plan, template, *options]
    original = json.loads(run(*verify))
    design = [caller.name, *libs]
    outputs = {fmt: run(*design, "--no-source-comments", "--emit", fmt)
               for fmt in ("sv", "v", "rtlil", "gates")}
    generated = run(*connect)
    require(generated.count(binding.encode()) == 1, (name, binding))
    caller.write_bytes(generated.replace(binding.encode(), wrong.encode()))
    run(*verify, error="expression at")
    caller.write_bytes(generated)
    report = json.loads(run(*verify))
    require(report["members"] == original["members"], (name, "changed fields"))
    require(report["catalog"] == digest((root / "records.json").read_bytes())
            and report["plan"] == digest((root / plan).read_bytes())
            and report["intent"] == dict(path=contract, sha256=digest((root / contract).read_bytes())),
            (name, "wrong declaration identity"))
    for pin, (_, width, src) in independent["checks"].items():
        member = report["members"][pin.removeprefix(name + ".")]
        require(member["source"] == src and report["checked"][pin]["width"] == width
                and report["checked"][pin]["expression"].startswith(caller.name + ":"), (name, pin))
    for fmt, expected in outputs.items():
        require(run(*design, "--no-source-comments", "--emit", fmt) == expected, (name, fmt))
    samples = simulate(run, design, vectors_text(fixture).encode())
    return dict(inputs=len(report["members"]), samples=samples, matched=list(outputs))


def rom(root, run):
    for name in ("display.xum.in", "display.json", "display.intent.json", "fields.json"):
        shutil.copyfile(HERE / name, root / name)
    shutil.copytree(HERE / "lib", root / "lib")
    for name in ("rom.xum", "rom.hex", "rom.jsonl"):
        shutil.copyfile(Path("examples/storage") / name, root / name)
    args = ["--intent", "display.intent.json", "--lib", "rom.xum"]
    connect = ["records", "connect", "fields.json", "display.json", "display.xum.in", *args]
    library = ["--library", "demo.words=lib/demo/words.xum"]
    image = ["--image", "CODE=rom.hex"]
    run(*connect, *image, error="E_IMPORT")
    run(*connect, *library, error="E_IMAGE")
    (root / "display.xum").write_bytes(run(*connect, *library, *image))
    inputs = ["--library-root", "lib", *image]
    report = json.loads(run("records", "check", "fields.json", "display.json", "display.xum", *args, *inputs))
    require(set(report["sources"]) == {"display.xum", "rom.xum", "lib/demo/words.xum", "lib/demo/tap.xum"},
            report["sources"])
    events = run("display.xum", "--lib", "rom.xum", *inputs, "--events", "rom.jsonl")
    lines = list(map(json.loads, events.splitlines()))
    require(lines.pop() == dict(status="ok", engine="interpreter", events=5, checked=5), "ROM events")
    values = [event["after"]["q"] for event in lines]
    require(values == [10, 165, 255, 0, 165], values)
    return values


def enum_case(root, run, name, client):
    spec, source, trace = name + ".json", name + ".xum", name + ".map"
    top = client.name + ".xum"
    shutil.copyfile(ENUMS / top, root / top)
    raw = (ENUMS / spec).read_bytes()
    (root / spec).write_bytes(raw)
    result = {}
    for compact in (False, True):
        cmd = ["enums", spec] + (["--compact"] if compact else [])
        check = [*cmd, "--check", source, trace]
        code = run(*cmd)
        origins = run(*cmd, "--map")
        metadata = json.loads(origins)
        lines = metadata["lines"]
        require(list(lines) == [str(i + 1) for i in range(len(code.splitlines()))], trace)
        (root / source).write_bytes(code + b"\n")
        (root / trace).write_bytes(origins)
        run(*check, error="E_STALE_SOURCE")
        (root / source).write_bytes(code)
        (root / trace).write_bytes(origins.replace(b"/members/", b"/changed/"))
        run(*check, error="E_STALE_MAP")
        (root / trace).write_bytes(origins)
        (root / spec).write_bytes(raw + b"\n")
        run(*check, error="E_STALE_MAP")
        (root / spec).write_bytes(raw)
        run(*check, empty_stdout=True)
        netmap = json.loads(run(top, "--lib", source, "--emit", "netmap"))
        require(metadata["spec_sha256"] == digest(raw) and metadata["xumi_sha256"] == netmap["sources"][source],
                (name, "decoder identity"))
        signals = netmap["definitions"][name]["signals"]
        for label in json.loads(raw)["members"]:
            pointer = "/members/" + label
            hit = signals.get("hit_" + label)
            if hit:
                require(lines[str(hit["source"]["line"])] == [pointer], (name, label, hit))
            else:
                require(compact and any(pointer in row and row[0].startswith("/invalid/") for row in lines.values()),
                        (name, label, "missing folded origin"))
        decoded = simulate(run, [source], vectors_text(decoder(name)).encode())
        samples = simulate(run, [top, "--lib", source], vectors_text(client).encode())
        result["compact" if compact else "ordinary"] = dict(codes=decoded, samples=samples)
    return result


def check(compiler):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        run = isolated_run(root, compiler)
        layout = codecs(root, run)
        projects = {name: connections(root, run, name, expected, wrong) for name, expected, wrong in [
            ("AxiLoop", "awaddr = bridge.awaddr", "awaddr = bridge.wdata"),
            ("RoundRobinTx", "data_a = a.data_out", "data_a = b.data_out"),
            ("Mac2", "act = first.act_out", "act = first.weight")]}
        (root / "bad.json").write_bytes((ENUMS / "AudioMode.json").read_bytes().replace(b'"Pass": 1', b'"Pass": 0'))
        run("enums", "bad.json", error="E_ENCODING #/members/Pass")
        enums = {name: enum_case(root, run, name, caller) for name, caller in
                 [("AudioMode", audio()), ("QueueOp", queue())]}
        rom_values = rom(root, run)
    return dict(codecs=layout, connections=projects, decoders=enums, rom=rom_values)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    print(json.dumps(check(parser.parse_args().compiler.resolve(strict=True)), indent=2))
