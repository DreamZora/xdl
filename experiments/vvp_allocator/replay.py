"""Replay identical compiled inputs under the paired runtimes without replacing PATH."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import resource

from xumi_tools.process import execute, checked
from xumi_tools.process.vvp import plugins
from ..vvp_review.freeze import require
from ..vvp_review.report import SAVED, check
from .build import VARIANTS, digest

STACK = 8 * 1024 * 1024


def baseline(folder):
    evidence = json.loads(SAVED.read_bytes())
    check(evidence)
    frozen = json.loads((folder/"frozen.json").read_bytes())
    # Compiled VVP includes run-specific labels and absolute plugin filenames.
    # Check reproducible inputs against both archives and this sim against
    # its own freeze manifest. Do not change or recompile it between trials.
    for key, sha in frozen["files"].items():
        require(digest(folder/key), sha, key)
    expected = evidence["frozen"]
    expected["files"]["sim"] = frozen["files"]["sim"]
    require(frozen, expected, "frozen project")
    modules = plugins(folder/"sim")
    require(len(modules), 5, "absolute VPI modules")
    require({p.name: digest(p) for p in modules}, evidence["vpi"], "VPI modules")
    return frozen


def pair(folder, work, case, *, verbose=False):
    args = ["-v", "sim"] if verbose else ["sim"]
    if case == "swapped":
        args.append("+swap")
    files = ["sim", "trace.hex"] if (folder/"trace.hex").is_file() else ["sim"]
    modules = plugins(folder/"sim")

    def run(name):
        attempt = execute(folder, work/name, *args, inputs=files, records=work/case/name,
                          runtime_files=modules, timeout=900, sample_resources=verbose)
        print(case, name, attempt.status, attempt.directory.name, flush=True)
        require(attempt.status, "ok", f"{case} {name} process, see {attempt.directory}")

    original = resource.getrlimit(resource.RLIMIT_STACK)
    resource.setrlimit(resource.RLIMIT_STACK, (STACK, original[1]))
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(run, VARIANTS))
    finally:
        resource.setrlimit(resource.RLIMIT_STACK, original)


def controls(folder, work):
    """Keep the failed expectation separate. Never touch the frozen artifact."""
    frozen = baseline(folder)
    negative = work/"changed"
    negative.mkdir()
    shutil.copyfile(folder/"sim", negative/"sim")
    data = (folder/"trace.hex").read_bytes()
    first, tail = data.split(b"\n", 1)
    require(first[-1:], b"0", "first result nibble")
    (negative/"trace.hex").write_bytes(first[:-1]+b"1\n"+tail)
    pair(negative, work, "first_bit")

    short = work/"short"
    short.mkdir()
    compiler = Path(shutil.which("iverilog")).resolve()
    require(digest(compiler), frozen["binaries"]["iverilog"], "short probe compiler")
    shutil.copyfile(Path(__file__).with_name("four.v"), short/"four.v")
    checked(short, compiler, "-g2001", "-s", "tb", "-o", "sim", "four.v",
            records=work/"compile", inputs=["four.v"], outputs=["sim"])
    pair(short, work, "four")
    pair(short, work, "swapped")
