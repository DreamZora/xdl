"""Host-only acceptance of the native UP5K product package."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess

from experiments.stage53db.audit import verify
from experiments.stage53db.library import parameters, read
from experiments.stage59dsp.replay import BENCH, vectors

ROOT = Path(__file__).resolve().parents[3]


def checked(cmd, *, error=None, cwd=None):
    process = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd, timeout=180)
    if error:
        if process.returncode == 0 or error not in process.stderr:
            raise AssertionError(f"expected {error}: {process.stderr}")
    elif process.returncode:
        raise AssertionError(f"{cmd}: {process.stderr}")
    return process.stdout


def replay(folder, tools, signed, stages):
    """Compare the delivered mapped.v with a separate arithmetic history."""
    model = Path(tools["yosys"]).parent.parent / "share/yosys/ice40/cells_sim.v"
    rows = list(vectors(signed, stages))
    (folder / "vectors.hex").write_text("".join(rows))
    sim = folder / "simulation"
    sim.mkdir()
    checked([tools["iverilog"], "-g2005", "-DNO_ICE40_DEFAULT_ASSIGNMENTS",
             "-s", "bench", f"-Pbench.ROWS={len(rows)}", "-o", "sim", model,
             folder / "map/mapped.v", BENCH], cwd=sim)
    result = checked([tools["vvp"], "sim"], cwd=sim)
    if result.strip() != "PASS 65567 196702":
        raise AssertionError(result)
    return result.strip()


def run(xdl, work, tools, icestorm):
    """xdl can include an isolation prefix. Only work and native dependencies are needed inside."""
    work = work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    package = work / "product package"
    shutil.copytree(ROOT / "extensions/ice40/product_native", package)
    source = work / "Product.xdl"
    shutil.copyfile(ROOT / "experiments/stage51timing/Product.xdl", source)
    lock = work / "product.lock"
    base = [*xdl, "extensions", "--extension", package]
    checked([*base, "--write-lock", lock])
    base += ["--locked", lock, "--trust", "--tool", f"yosys={tools['yosys']}"]
    abc = ["--tool", f"abc={tools['abc']}"]
    router = ["--tool", f"nextpnr={tools['nextpnr']}"]
    codes, data = read(Path(icestorm))

    def route(folder, sign):
        key = f"SB_MAC16_MUL_{sign}_16X16_BYPASS"
        return verify(folder, data[key], parameters(codes[key]))

    delivery = work / "single"
    checked([*base, "--run", "ice40.product:map", *abc, "--input", f"source={source}",
             "--out", delivery])
    mapped = delivery / "map/mapped.json"
    net = json.loads(mapped.read_bytes())
    cells = net["modules"]["Product"]["cells"].values()
    dsp, = [cell for cell in cells if cell["type"] == "SB_MAC16"]
    dsp["parameters"]["A_SIGNED"] = "1".zfill(32)
    mixed = work / "mixed.json"
    mixed.write_text(json.dumps(net))
    place = [*base, *router, "--out", work / "routed"]
    checked([*place, "--run", "ice40.product:place", "--input", f"netlist={mixed}"],
            error="A_SIGNED")
    if (work / "routed").exists():
        raise AssertionError("rejected route left a delivery")
    task = checked([*place, "--run", "iceproduct", "--input", f"netlist={mapped}",
                    "--param", "seed=41"])
    if json.loads(task)["task"] != "ice40.product:place":
        raise AssertionError("alias selected a different task")
    result = {"unsigned": route(work / "routed", "U")}
    checked([*base, "--run", "ice40.product:build", *abc, *router, "--out", work / "tool"])
    result["signed"] = route(work / "tool", "S")

    for name, src, mode, stages in [
        ("explicit", "examples/stage59/Product.xdl", 2, 3),
        ("packed", "experiments/stage59packed/Product.xdl", 1, 2),
    ]:
        design = work / f"{name}.xdl"
        shutil.copyfile(ROOT / src, design)
        out = work / name
        checked([*base, "--run", "ice40.product:external", *abc, "--input", f"source={design}",
                 "-P", f"MODE={mode}", "-P", f"STAGES={stages}", "--out", out])
        report = json.loads((out / "map/report.json").read_bytes())
        if report["cells"] != {"SB_DFF": 16 * stages, "SB_DFFSR": 32, "SB_MAC16": 1}:
            raise AssertionError(report["cells"])
        result[name] = {"cells": report["cells"], "replay": replay(out, tools, mode == 2, stages)}
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    paths = ["xdl", "icestorm", "yosys", "abc", "nextpnr", "iverilog", "vvp"]
    for arg in [*paths, "work"]:
        parser.add_argument("--" + arg, type=Path, required=True)
    args = parser.parse_args()
    selected = {name: getattr(args, name).absolute() for name in paths[2:]}
    print(json.dumps(run([args.xdl], args.work, selected, args.icestorm), indent=2))
