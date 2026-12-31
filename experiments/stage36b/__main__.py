"""Rebuild two palettes, inspect actual ECP5 initialization and replay before/after mapping."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess

from xumi_tools.project import ProjectError, build, digest, encoded, resolve
from . import HERE, INPUTS, PROJECT, events, image, trace
from .audit import audit, banks, compare, require

READ = {"sv": "read_verilog -sv", "v": "read_verilog", "rtlil": "read_rtlil", "gates": "read_rtlil"}


def run(work, *args):
    job = subprocess.run(args, cwd=work, text=True, capture_output=True, timeout=90)
    if job.returncode or job.stderr:
        raise ValueError(f"{args[0]}: {job.returncode}: {job.stderr[-600:]} {job.stdout[-600:]}")
    return job.stdout


def load(path):
    return json.loads(path.read_bytes())


def project(work, compiler, alt, rows):
    root = work / "project"
    shutil.copytree(PROJECT, root)
    manifest = root / "xumi.toml"
    lock = root / "xumi.lock"
    old = digest(lock)
    colors = root / "table/colors.hex"
    require(colors.read_text() == image(), "incorrect supplied palette")
    tests = root / "preview.jsonl"
    require(tests.read_text() == trace(list(events())[:24]), "incorrect short test")
    failed = []
    if alt:
        colors.write_text(image(True))
        for code, options in [("E_LOCK", dict(locked=True)), ("E_MISMATCH", dict(write_lock=True))]:
            try:
                build(manifest, compiler, events=True, **options)
            except ProjectError as error:
                require(error.code == code and digest(lock) == old, f"{error.code}: {error}")
                failed.append(code)
            else:
                raise ValueError(f"expected {code}")
    tests.write_text(trace(rows))
    built = build(manifest, compiler, events=True, locked=not alt, write_lock=alt)
    units = built.report["units"]
    require(units["@root"]["traces"]["preview"]["checked"] == len(rows), "incomplete interpreter trace")
    unit = resolve(manifest, compiler=compiler)
    unit.verify_lock()
    require(unit.images == {"PALETTE": colors} and not unit.local_images, "wrong palette scope")
    command = [compiler, unit.relative(unit.source)]
    for lib in unit.libs:
        command.extend(["--lib", unit.relative(lib)])
    for key, path in unit.image_paths().items():
        command.extend(["--image", f"{key}={path}"])
    (work/"map.json").write_text(run(root, *command, "--emit", "netmap"))
    verify = ["--verify-map", work/"map.json"]
    for fmt in READ:
        dest = work/("design."+fmt)
        dest.write_text(built.artifacts[fmt] if fmt in ("sv", "v") else run(root, *command, "--emit", fmt))
        verify.extend(["--verify-"+fmt, dest])
    result = json.loads(run(root, *command, *verify))
    require(result["ok"] and set(result["verified"]) == {"map", *READ}, "incomplete output verification")
    meta = load(work/"map.json")
    require(meta["images"] == {"PALETTE": digest(colors)}, "map image digest differs")
    bank = meta["definitions"][meta["paths"]["Pixel.lookup"]]["memories"]["colors"]
    require(bank["image"] == "PALETTE" and bank["read"]["mode"] == "read_now"
            and bank["width"] == 12 and bank["depth"] == 16 and bank["write"]["mask"], "memory contract")
    return dict(image=digest(colors), lock=digest(lock), failures=failed, events=len(rows),
                trace=digest(tests), netmap=digest(work/"map.json"))


def simulate(work, label, design, rows, model=None, fault=False):
    if model:
        # Mapped JSON carries generic library declarations. Icarus elaborates
        # the actual parameterized modules from the installed ECP5 library.
        run(work, "yosys", "-qp", f"read_json {label}.json; hierarchy -top Pixel; "
            f"write_verilog -noattr {design}")
    else:
        run(work, "iverilog", "-tnull", "-g2012" if design.endswith(".sv") else "-g2001", design)
    extra = ["-I", model.parent, model] if model else []
    run(work, "iverilog", "-g2012", "-s", "bench", "-o", label+".vvp", design, HERE/"bench.sv", *extra)
    actual = run(work, "vvp", label+".vvp")
    path = work/(label+".txt")
    path.write_text(actual)
    differences = compare(actual, rows, bool(model))
    require(bool(differences) == fault, f"{label}: unexpected comparison {differences[:1]}")
    return dict(sha256=digest(path), first=differences[0] if differences else None, count=len(differences))


def damage(work, model, rows, alt, mapped):
    # Address 11, green channel, bit 2 within the nibble (bit 6 of RGB444).
    top = mapped["modules"]["Pixel"]
    params = banks(top)[1]["parameters"]
    params["INITVAL"] = f"{int(params['INITVAL'], 2) ^ (1 << (4*11+2)):064b}"
    try:
        audit(top, alt)
    except ValueError as error:
        reason = str(error)
        require(reason.startswith("initial word 11:"), reason)
    else:
        raise ValueError("accepted damaged INITVAL")
    (work/"fault.json").write_bytes(encoded(mapped))
    trial = simulate(work, "fault", "fault.v", rows, model, fault=True)
    first = trial["first"]
    base = rows[11]["expect"]["preview"]
    require(first == dict(event=12, expected=f"{base:03x} 0 000", got=f"{base ^ 64:03x} 0 000"),
            f"fault detected at wrong sample {first}")
    return dict(reason=reason, **trial)


def measure(work, fmt, model, rows, alt):
    design = "design."+fmt
    read = READ[fmt]+" "+design
    before = design
    if fmt in ("rtlil", "gates"):
        before = "before_"+fmt+".v"
        run(work, "yosys", "-qp", f"{read}; write_verilog -noattr {before}")
    source = simulate(work, "source_"+fmt, before, rows)
    label = "mapped_"+fmt
    script = f"{read}; synth_ecp5 -top Pixel -json {label}.json; check -assert"
    (work/(label+".log")).write_text(run(work, "yosys", "-p", script))
    mapped = load(work/(label+".json"))
    names = None
    if fmt == "gates":
        bank = load(work/"map.json")["definitions"]["Palette"]["memories"]["colors"]
        names = [item["name"] for item in bank["gates"]["words"]]
    record = audit(mapped["modules"]["Pixel"], alt, names)
    trace = simulate(work, label, label+".v", rows, model)
    record.update(source=digest(work/design), mapped=digest(work/(label+".v")),
                  command=script, source_trace=source["sha256"], mapped_trace=trace["sha256"])
    if fmt == "sv":
        record["fault"] = damage(work, model, rows, alt, mapped)
    return record


def verify(work, compiler, model, alt):
    work.mkdir()
    rows = list(events(alt))
    record = project(work, compiler, alt, rows)
    (work/"stimulus.txt").write_text("".join(" ".join(str(row["inputs"][k]) for k in INPUTS)+"\n"
                                          for row in rows))
    record["formats"] = {fmt: measure(work, fmt, model, rows, alt) for fmt in READ}
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--out", type=Path, required=True, help="new directory")
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True)
    compiler = args.compiler.resolve(strict=True)
    tools = {"xumi": compiler}
    for name in ("yosys", "yosys-abc", "iverilog", "vvp"):
        path = shutil.which(name)
        require(path, f"missing {name}")
        tools[name] = Path(path).resolve()
    library = tools["yosys"].parents[1]/"share/yosys/ecp5"
    model = library/"cells_sim.v"
    for item in (model, library/"cells_io.vh", library/"cells_ff.vh", HERE/"bench.sv"):
        tools[item.name] = item
    hashes = {key: digest(path) for key, path in tools.items()}
    result = dict(tools=hashes, base=verify(out/"base", compiler, model, False),
                  inverted=verify(out/"inverted", compiler, model, True))
    # Keep both projects intact and test a rollback on a separate copy.
    restored = shutil.copytree(out/"inverted/project", out/"restored")
    for file in ("xumi.lock", "table/colors.hex", "preview.jsonl"):
        shutil.copyfile(out/"base/project"/file, restored/file)
    check = build(restored/"xumi.toml", compiler, events=True, locked=True)
    require(check.report["units"]["@root"]["traces"]["preview"]["checked"] == len(list(events()))
            and check.artifacts["sv"] == (out/"base/design.sv").read_text(), "rollback differs")
    require(all(digest(path) == hashes[key] for key, path in tools.items()), "tool or model drift")
    (out/"results.json").write_bytes(encoded(result))
    if args.compare:
        require(load(HERE/"results.json") == result, "changed result, inputs, model or tool build")
    print(out/"results.json")


if __name__ == "__main__":
    main()
