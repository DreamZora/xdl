"""Reproduce the known 0.52 compatibility issue; check workarounds using ordinary netlists."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import resource
import shutil
import signal
import subprocess

from ..stage54bind import require, run
from ..stage54bind.trials import digest
from ..stage59dsp.replay import BENCH, MODEL, vectors

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parents[1] / "examples/stage59/Product.xdl"
READ = {"v": "read_verilog", "sv": "read_verilog -sv", "rtlil": "read_rtlil"}


def synth(folder, program, fmt, variant):
    folder.mkdir()
    command = f"{READ[fmt]} dut.{fmt}; "
    if variant == "keep":
        command += "select -assert-count 1 w:product; setattr -set keep 1 w:product; "
    command += "synth_ice40 -device u -top Product -dsp; check -assert; write_json net.json; write_verilog -noattr mapped.v"
    proc = subprocess.run([program, "-p", command], cwd=folder.parent, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, timeout=120, text=True)
    (folder / "synth.log").write_text(proc.stdout)
    if variant == "failed":
        require(proc.returncode == -signal.SIGSEGV and "Executing ICE40_DSP pass" in proc.stdout.splitlines()[-1]
                and not (folder.parent / "net.json").exists(), (program, proc.returncode, proc.stdout[-500:]))
        return {"signal": "SIGSEGV", "last_pass": "ICE40_DSP"}
    require(not proc.returncode, proc.stdout[-700:])
    for file in ("net.json", "mapped.v"):
        (folder.parent / file).rename(folder / file)
    cells = json.loads((folder / "net.json").read_bytes())["modules"]["Product"]["cells"].values()
    dsp, = (c for c in cells if c["type"] == "SB_MAC16")
    return dict(cells=Counter(c["type"] for c in cells),
                parameters={name: int(value, 2) for name, value in dsp["parameters"].items()})


def ordinary(work, latest):
    work.mkdir()
    body = (HERE / "two.v").read_text()
    (work / "dut.v").write_text(body)
    results = dict(two=synth(work / "two", "yosys", "v", "failed"),
                   updated=synth(work / "updated", latest, "v", "updated"))
    (work / "dut.v").write_text(body.replace("    reg [15:0] product;\n", "")
                               .replace("product <= a*b;\n        result <= product;", "result <= a*b;"))
    results["one"] = synth(work / "one", "yosys", "v", "one")
    return results


def trial(work, compiler, latest, model, mode, depth, fmt):
    work.mkdir()
    shutil.copyfile(SOURCE, work / "Product.xdl")
    text = run(compiler, "Product.xdl", "-P", f"MODE={mode}", "-P", f"STAGES={depth}", "--emit", fmt, cwd=work)
    source = work / f"dut.{fmt}"
    source.write_text(text)
    rows = list(vectors(mode == 2, depth))
    (work / "vectors.hex").write_text("".join(rows))
    result = dict(source=digest(source), vectors=digest(work / "vectors.hex"))
    for variant in ("failed", "keep", "updated"):
        folder = work / variant
        entry = result[variant] = synth(folder, latest if variant == "updated" else "yosys", fmt, variant)
        if variant == "failed":
            continue
        run("iverilog", "-g2005", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", "bench",
            f"-Pbench.ROWS={len(rows)}", "-o", "sim", model, "mapped.v", BENCH, cwd=folder)
        out = run("vvp", "sim", cwd=folder)
        require(out == f"PASS {len(rows)} {3*len(rows)+1}\n", (work, variant, out[:120]))
        entry["observations"] = 3 * len(rows) + 1
    print(work.name, "checked", flush=True)
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--updated", type=Path, required=True, help="path to YoWASP Yosys")
    cli.add_argument("--model", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    compiler, latest, model, root = (p.resolve() for p in [args.compiler, args.updated, args.model, args.out])
    require(digest(model) == MODEL, "wrong ice40 model")
    root.mkdir(parents=True)
    stock = run("yosys", "-V").strip()
    require(stock.startswith("Yosys 0.52 (git sha1 fee39a3"), stock)
    result = dict(stock=stock, updated=run(latest, "-V").strip(), compiler=digest(compiler),
                  source=digest(SOURCE), model=MODEL, bench=digest(BENCH), two=digest(HERE / "two.v"),
                  ordinary=ordinary(root / "bare", latest))
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {f"{m}-{d}-{fmt}": pool.submit(trial, root / f"{m}-{d}-{fmt}", compiler, latest, model, m, d, fmt)
                   for m, d, fmt in [(1, 2, "v"), (1, 2, "sv"), *((m, d, "rtlil") for m in (1, 2) for d in (2, 3))]}
        result["cases"] = {name: job.result() for name, job in futures.items()}
    require(result["compiler"] == digest(compiler) and result["source"] == digest(SOURCE), "input changed")
    (root / "report.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    if args.compare:
        old = json.loads((HERE / "report.json").read_bytes())
        if old["compiler"] != result["compiler"]:
            print("compiler changed; comparing all other fields")
            old["compiler"] = result["compiler"]
        require(result == old, "compatibility report changed")


if __name__ == "__main__":
    main()
