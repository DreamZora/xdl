"""Compile ordinary and generated modules; verify HX1K cell simulations."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
from tempfile import mkdtemp

from ..stage33b.__main__ import digest, run
from ..stage39c import require
from ..stage39c.hardware import READ, bench, pack
from ..stage45a.hardware import replay
from .oracle import CONFIGS
from .project import HERE, FORMATS, prepare, cycle


def hardware(work, design, rows, fmt, text, model):
    work.mkdir()
    (work/"source").write_text(text)
    (work/"tb.sv").write_text(bench(design))
    (work/"pins.txt").write_text("".join(pack(design.inputs, r["inputs"])+"\n" for r in rows))
    raw = "source"
    if fmt in ("rtlil", "gates"):
        run(work, "yosys", "-qp", "read_rtlil source; write_verilog -noattr raw.v")
        raw = "raw.v"
    run(work, "iverilog", "-g2012" if fmt == "sv" else "-g2001", "-tnull", raw)
    reference = replay(work, design, rows, raw)
    script = (READ.get(fmt, "read_rtlil source") + f"; synth_ice40 -device hx -top {design.top} "
              "-json mapped.json; check -assert; write_verilog -noattr mapped.v")
    (work/"map.log").write_text(run(work, "yosys", "-p", script, log="map.err"))
    cells = json.loads((work/"mapped.json").read_bytes())["modules"][design.top]["cells"]
    counts = Counter(c["type"] for c in cells.values() if c["type"] != "$scopeinfo")
    require(replay(work, design, rows, "mapped.v", model) == reference, "changed mapped behavior")
    return dict(source=digest(work/"source"), trace=reference, cells=counts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/p43/default/release/xumi"))
    parser.add_argument("--jit", type=Path, default=Path("target/p43/jit/release/xumi"))
    parser.add_argument("--compare", action="store_true")
    parser.add_argument("--jobs", type=int, default=3)
    args = parser.parse_args()
    compiler, jit = (path.resolve(strict=True) for path in (args.compiler, args.jit))
    tools = {name: Path(shutil.which(name)).resolve() for name in ("yosys", "yosys-abc", "iverilog", "vvp")}
    model = tools["yosys"].parents[1]/"share/yosys/ice40/cells_sim.v"
    tools.update(model=model, compiler=compiler, jit=jit)
    root = Path("target/stage47a")
    root.mkdir(parents=True, exist_ok=True)
    work = Path(mkdtemp(dir=root)).resolve()
    print(work, flush=True)
    report = dict(tools={key: digest(path) for key, path in tools.items()},
                  loop=cycle(work, compiler), cases={})
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        jobs = {}
        for top, configs in CONFIGS.items():
            for n in [-1, *range(len(configs))]:
                key = top+("Hand" if n == -1 else str(n))
                info, outputs, d, rows = prepare(work/key, top, configs[max(n, 0)], compiler, jit,
                                                hand=n == -1, fault=n == 0)
                info["hardware"] = {}
                report["cases"][key] = info
                for fmt, source in outputs.items():
                    jobs[key, fmt] = pool.submit(hardware, work/key/fmt, d, rows, fmt, source, model)
        for (key, fmt), job in jobs.items():
            info = report["cases"][key]
            row = job.result()
            require(sum(n for k, n in row["cells"].items() if k.startswith("SB_DFF")) == info["state"],
                    f"{key} {fmt} unexpected state {row['cells']}")
            info["hardware"][fmt] = row
            print(key, fmt, row["cells"], flush=True)
    for top in CONFIGS:
        hand, expanded = (report["cases"][top+k] for k in ("Hand", "0"))
        require(hand["vectors"] == expanded["vectors"], "different hand inputs")
        for fmt in FORMATS:
            a, b = hand["hardware"][fmt], expanded["hardware"][fmt]
            require(a["trace"] == b["trace"], "transaction mismatch")
    require(report["tools"] == {key: digest(path) for key, path in tools.items()}, "tools changed")
    (work/"results.json").write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")
    if args.compare:
        archived = json.loads((HERE/"results.json").read_bytes())
        for key in ("compiler", "jit"):
            if archived["tools"][key] != report["tools"][key]:
                print(key, "changed binary, checking artifacts")
                archived["tools"][key] = report["tools"][key]
        require(report == archived, "different source, tools, diagnostics, or outputs")


if __name__ == "__main__":
    main()
