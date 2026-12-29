"""Collect or independently recheck the six system reports, with the exact installed identities."""
import argparse
import gzip
import json
from hashlib import sha256
from pathlib import Path
import shutil
import subprocess

from ..stage7d.measure import digest
from ..stage72 import encode, require
from ..stage72fpga import archive as fpga
from ..stage72mcu import archive as mcu
from ..stage72npu import compare
from ..stage72scale.compare import compare as compare_scale
from ..stage82 import ARCHIVES, compare as compare_projects
from ..stage83systems import check_npu, read
from .__main__ import identity, LAYERS

HERE = Path(__file__).resolve().parent
BASE = HERE.parent/"stage83systems/rc2"


def compressed(path, data):
    path.write_bytes(gzip.compress(encode(data), mtime=0))


def normalized(argv, kind, exe, folder):
    for flag, expected, saved in (("--compiler", exe, "kit/xdl"),
                                  ("--json", folder/(kind+".json"), kind+".json"),
                                  ("--export", folder/"projects", "projects")):
        if flag == "--export" and kind != "board":
            continue
        require(argv.count(flag) == 1 and argv.index(flag)+1 < len(argv)
                and argv[argv.index(flag)+1] == str(expected),
                f"{kind} {flag} path")
        argv[argv.index(flag)+1] = saved
    return argv


def normalize_commands(work, folder, exe):
    """Verify paths before removing host-specific arguments from the stored reports."""
    original = {}
    for name in ("mcu", "npu"):
        path = folder/name/"results.json"
        original[name] = digest(path)
        record = read(path)
        if name == "mcu":
            for k, row in record["runs"].items():
                normalized(row["args"], k, exe, work/name)
        else:
            logs = read(folder/name/"raw.json.gz")
            for k in ("poll", "cache", "board", "recovery"):
                key = k+".command.json"
                logs[key] = encode(normalized(json.loads(logs[key]), k, exe, work/name)).decode()
                record["evidence"][key] = sha256(logs[key].encode()).hexdigest()
            compressed(folder/name/"raw.json.gz", logs)
        path.write_bytes(encode(record))
    (folder/"original-reports.json").write_bytes(encode(original))


def verify_commands(cpu, logs):
    """Only the designated smoke runs may use --quick. N5 checks its stored evidence."""
    def command(module, key, *extra):
        return ["-m", "experiments."+module, "--compiler", "kit/xdl", "--json", key+".json", *extra]

    for key, (module, _) in mcu.INPUTS.items():
        extra = {"r7hw": ["--jobs", str(cpu["jobs"])], "short": ["--quick"]}.get(key, [])
        require(cpu["runs"][key]["args"] == command(module, key, *extra), key+" MCU command")
    commands = {name: json.loads(logs[name+".command.json"])
                for name in ("poll", "board", "cache", "recovery", "n5")}
    python = commands["poll"][0]
    require(python and commands == {
        "poll": [python, *command("n4b", "poll", "--quick", "--profile", "poll")],
        "board": [python, *command("n4b", "board", "--export", "projects")],
        "cache": [python, *command("n4b.cache", "cache")],
        "recovery": [python, *command("n4b.recovery", "recovery")],
        "n5": [python, "-m", "unittest", "discover", "-s", "experiments/n5", "-t", "."],
    }, "NPU commands")
    require("Ran 14 tests in " in logs["n5.log"] and logs["n5.log"].rstrip().endswith("OK"),
            "missing N5 archive checks")


def pack(work, folder, stamp, exe):
    # Read only the declared reports. Never collect arbitrary working directories.
    folder.mkdir(parents=True)
    program = stamp["programs"]["compiler"]
    for layer in LAYERS:
        expected = stamp if layer == "projects" else dict(stamp, programs=dict(compiler=program))
        require(read(work/layer/"identity.json") == expected, "wrong "+layer+" program")
    (folder/"identity.json").write_bytes(encode(stamp))
    mcu.save(work/"mcu", folder/"mcu", program)
    fpga.pack(work/"fpga", folder/"fpga")
    require(read(work/"fpga/invocation.json")["harness_git"] == stamp["package"]["commit"],
            "FPGA runner revision")
    (folder/"npu").mkdir()
    shutil.copyfile(work/"npu/results.json", folder/"npu/results.json")
    files = read(BASE/"npu/results.json")["evidence"]
    compressed(folder/"npu/raw.json.gz", {name: (work/"npu"/name).read_text() for name in files})
    check_npu(folder/"npu", dict(version="xdl 1.0.0", sha256=program))
    normalize_commands(work, folder, exe)
    shutil.copyfile(work/"scale/results.json", folder/"scale.json")
    reports = {}
    for name in ARCHIVES:
        suffix = name+".json" if name in {"editor", "systems"} else name+"/results.json"
        reports[name] = read(work/"projects"/suffix)
    observed = compare_projects(reports, program, stamp["programs"]["orc"])
    require(observed == read(work/"projects/summary.json"), "incomplete projects")
    compressed(folder/"projects.json.gz", reports)
    compressed(folder/"stream.json.gz", {name: read(work/"stream"/(name+".json"))
                                        for name in ("raster", "video")})


def video(data, compiler):
    compare(data["video"], dict(read(HERE.parent/"video/results.json"), compiler=compiler), "video")
    compare(data["raster"], dict(read(HERE/"stream-reference.json"), compiler=compiler), "raster")


def audit(folder):
    stamp = read(folder/"identity.json")
    package, programs = stamp["package"], stamp["programs"]
    sha, jit = programs["compiler"], programs["orc"]
    rev = package["commit"]
    build = read(HERE.parent/"release/build.json")
    require(package == {k: build["package"][k] for k in ("compiler", "commit", "version", "channel", "sha256")}
            and programs == dict(compiler=build["programs"]["static"], orc=build["programs"]["orc"]),
            "different release build")
    require(package["channel"] == "stable" and package["version"] == "1.0.0"
            and package["compiler"] == sha and len({sha, jit, rev, package["sha256"]}) == 4
            and all(len(bytes.fromhex(s)) == 32 for s in (sha, jit, rev, package["sha256"])),
            "not a stable system run")
    for name in ("mcu", "npu", "fpga"):
        record = read(folder/name/"results.json")
        scripts = record["harness" if name == "fpga" else "runner"]
        path = rev+":experiments/stage72"+name
        expected = subprocess.check_output(["git", "ls-tree", "--full-tree", "--name-only", path],
                                           cwd=HERE, text=True).splitlines()
        require(scripts == {p: sha256(subprocess.check_output(["git", "show", path+"/"+p],
                                                              cwd=HERE)).hexdigest()
                            for p in expected if p.endswith(".py")}, name+" runner mismatch")
        if name != "fpga":
            require(record["runner_revision"] == rev and record["version"] == "xdl 1.0.0"
                    and record["compiler_sha256"] == sha and record["static_verified"] is True
                    and record["quick"] is False, name+" identity")
    mcu.audit(folder/"mcu", sha)
    originals = read(folder/"original-reports.json")
    require(set(originals) == {"mcu", "npu"} and all(len(bytes.fromhex(s)) == 32 for s in originals.values()),
            "incomplete original reports")
    check_npu(folder/"npu", dict(version="xdl 1.0.0", sha256=sha))
    verify_commands(read(folder/"mcu/results.json"), read(folder/"npu/raw.json.gz"))
    board = fpga.audit(folder/"fpga")
    require(board["package"] == package and board["binary"]["version"] == "xdl 1.0.0"
            and not fpga.compare(read(BASE/"fpga/results.json"), board)["netmap_changed"], "board changes")
    sizes = read(folder/"scale.json")
    require(sizes["compiler"] == sha and sizes["quick"] is False, "incomplete scale")
    compare_scale(read(BASE/"scale.json"), sizes)
    full = sizes["scale"]["n4b_poll"]["full"]
    require(0 < full["ns"] <= 180 * 10**9 and 0 < full["peak_kib"] <= 3 << 20,
            "99-slot polling budget")
    independent = compare_projects(read(folder/"projects.json.gz"), sha, jit)
    video(read(folder/"stream.json.gz"), sha)
    reports = {str(path.relative_to(folder)): digest(path) for path in sorted(folder.rglob("*"))
               if path.is_file() and path != folder/"summary.json"}
    return dict(**stamp, reports=reports, observations=independent["observations"])


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--archive", type=Path, default=HERE/"results")
    for name in ("work", "src", "dist", "orc"):
        cli.add_argument("--"+name, type=Path)
    args = cli.parse_args()
    paths = [args.work, args.src, args.dist, args.orc]
    root = args.archive.resolve()
    if all(paths):
        work, src, dist, orc = [p.resolve(strict=True) for p in paths]
        pack(work, root, identity(src, dist, orc), dist/"kit/xdl")
        (root/"summary.json").write_bytes(encode(audit(root)))
    elif any(paths):
        cli.error("all of --work --src --dist --orc required together")
    result = audit(root)
    require(result == read(root/"summary.json"), "stale system summary")
    print("verified", result["package"]["commit"], result["programs"]["compiler"])


if __name__ == "__main__":
    main()
