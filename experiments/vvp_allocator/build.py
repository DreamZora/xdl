"""Build two VVP executables in one fresh local tree using a pinned source release."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile

from ..stage7d.measure import digest
from ..vvp_review.freeze import require

ARCHIVE = "a68cb1ef7c017ef090ebedb2bc3e39ef90ecc70a3400afb4aa94303bc3beaa7d"
SCHEDULE = "75478e9600a7d2f9ec0acdd3444db3912abd84bbd0f8233a42ab0a4b57b71590"
ORDINARY = "64180a20807fa98b5fe3ceb11bed3f65411a98fc95f49add113ab6bdd6337d4a"
VARIANTS = ("control", "ordinary")


def replace_pool(text):
    """Remove only the generic event pool and its lifetime/statistics hooks."""
    start = text.index("static const size_t GENERIC_CHUNK_COUNT")
    end = text.index("inline void* generic_event_s::operator new", start)
    text = text[:start] + text[end:]
    changes = {
        "generic_event_heap.alloc_slab()": "::operator new(size)",
        "generic_event_heap.free_slab(ptr)": "::operator delete(ptr)",
        "return generic_event_heap.pool;": "return 0;",
        "      generic_event_heap.delete_pool();\n": "",
    }
    for original, updated in changes.items():
        require(text.count(original), 1, original)
        text = text.replace(original, updated)
    if "generic_event_heap" in text:
        raise ValueError("unhandled generic pool use")
    return text


def build(archive, work, jobs):
    require(digest(archive), ARCHIVE, "Icarus upstream v12 tarball")
    work.mkdir(parents=True)
    with tarfile.open(archive, "r:gz") as source:
        source.extractall(work, filter="data")
    source = work / "iverilog-12_0"
    scheduler = source / "vvp/schedule.cc"
    require(digest(scheduler), SCHEDULE, "unmodified schedule.cc")
    flags = "-O2 -g0"
    env = os.environ | dict(CC="gcc", CXX="g++", CFLAGS=flags, CXXFLAGS=flags)
    info = dict(source=ARCHIVE, flags=flags, versions={}, variants={})
    for name in ("gcc", "g++", "make", "autoconf", "flex", "bison", "nm"):
        info["versions"][name] = subprocess.check_output([name, "--version"], text=True).splitlines()[0]
    with (work / "build.log").open("w") as log:
        def run(*args):
            subprocess.run(args, cwd=source, env=env, stdout=log, stderr=subprocess.STDOUT,
                           timeout=600, check=True)

        run("autoconf", "-f")
        run("./configure", "--prefix="+str(work / "local"))
        run("make", "version_tag.h")
        run("make", "-C", "vvp", "dep")
        for name in VARIANTS:
            if name == "ordinary":
                scheduler.write_text(replace_pool(scheduler.read_text()))
                require(digest(scheduler), ORDINARY, "replacement schedule.cc")
                (source/"vvp/schedule.o").unlink()
            run("make", "-C", "vvp", f"-j{jobs}", "vvp")
            binary = work / name
            shutil.copy2(source/"vvp/vvp", binary)
            obj = source/"vvp/schedule.o"
            symbols = subprocess.check_output(["nm", "-C", obj], text=True)
            has_pool = "generic_event_heap" in symbols
            require(has_pool, name == "control", "generic_event_heap symbol")
            version = subprocess.check_output([binary, "-V"], text=True, stderr=subprocess.STDOUT)
            info["variants"][name] = dict(schedule=digest(scheduler), object=digest(obj),
                executable=digest(binary), pool_symbol=has_pool, version=version.splitlines()[0])
    (work / "build.json").write_text(json.dumps(info, indent=2, sort_keys=True)+"\n")
    return info
