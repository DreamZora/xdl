"""Verify stream clients in an empty namespace using only xdl, XDL sources and stimuli."""
import argparse
import json
from pathlib import Path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory

from experiments.iteration.standalone import RUNTIME, isolated_run
from experiments.stage78lang.replay import require
from experiments.stage92.mask.replay import FORMATS
from experiments.stage107.__main__ import expected
from .audio.traffic import workload as monitor
from .dispatch.traffic import workload as dispatch

HERE = Path(__file__).resolve().parent


def verify(work, compiler, root, static_orc):
    key = "std" if (root / "std/stream.xdl").is_file() else "trial"
    copytree(root / key, work / key)
    run = isolated_run(work, compiler, runtime=() if static_orc else RUNTIME)
    for folder, top, samples in (("dispatch", "dispatch", 9), ("audio", "monitor", 10)):
        name = top + ".xdl"
        source = (HERE / folder / name).read_text().replace("trial.stream", key + ".stream")
        (work / name).write_text(source)
        copyfile(HERE / folder / "short.jsonl", work / "short.jsonl")
        cmd = (name, "--library-root", ".")
        run(name, "--emit", "sv", error="E_IMPORT")
        run(*cmd, "-P", "N=0", error="E_PARAM")
        for fmt in FORMATS:
            require(b"stream" in run(*cmd, "--emit", fmt), (name, fmt))
        for engine in (("interpreter", "orc") if static_orc else ("interpreter",)):
            trace = run(*cmd, "--engine", engine, "--sim", "short.jsonl")
            summary = json.loads(trace.splitlines()[-1])
            require(summary == dict(engine=engine, status="ok", checked=samples, samples=samples), summary)
            print(top, summary)

    if static_orc:
        base = ("dispatch.xdl", "--library-root", ".")
        run(*base, "-P", "W=124", "--sim", "-", "--engine", "orc",
            data=(HERE / "dispatch/short.jsonl").read_bytes(), error="E_TARGET")
        for top, params, rows in (
            ("dispatch", [], dispatch(10, 3, 2)[2]),
            ("dispatch", ["-P", "W=65", "-P", "D=5", "-P", "N=3"], dispatch(70, 5, 3)[2]),
            ("monitor", [], monitor(8, 3, 2)[2]),
        ):
            data = "".join(json.dumps(row) + "\n" for row in rows).encode()
            result = run(top + ".xdl", "--library-root", ".", *params, "--engine", "orc", "--sim", "-",
                         data=data)
            want = expected(rows)
            want[-1]["engine"] = "orc"
            require(list(map(json.loads, result.splitlines())) == want, (top, params))
            print(top, params, want[-1])

    camera = HERE / "imaging"
    for source in (camera / "typed").glob("*.xdl"):
        copyfile(source, work / source.name)
    copyfile(camera / "pixel.jsonl", work / "pixel.jsonl")
    scan = ("scan.xdl", "--lib", "async_slot.xdl", "--lib", "pick.xdl")
    pick = work / "pick.xdl"
    good = pick.read_text()
    pick.write_text(good.replace("Grid[ROWS, COLS]", "Grid[COLS, ROWS]"))
    run(*scan, "--emit", "gates", error="E_TYPE")
    pick.write_text(good)
    for engine in (("interpreter", "orc") if static_orc else ("interpreter",)):
        result = run(*scan, "--events", "pixel.jsonl", "--engine", engine)
        summary = json.loads(result.splitlines()[-1])
        require(summary == dict(engine=engine, status="ok", checked=19, events=19), summary)
        print("scan", summary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--library-root", type=Path, default=HERE / "lib")
    parser.add_argument("--static-orc", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        verify(Path(tmp), args.compiler.resolve(strict=True), args.library_root.resolve(strict=True),
               args.static_orc)
