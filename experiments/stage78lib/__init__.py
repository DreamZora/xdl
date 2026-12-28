"""Count hand-written call sites in the RC tree, then inspect selected elaborated migrations."""

from collections import Counter
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import subprocess
import tarfile
from tempfile import TemporaryDirectory

from ..conv.project import stage_sources
from ..rtl_map.audit import require

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
REV = "ef9672ee2ea4bc830055faf1f48d13fc9f275b70bc3a4a0076bc79f4e9865007"
RC = "3ce5676c5fca6ea6b6458741b53cf58985a843a4c4d7447a9ca09dbcdca2b32a"
CONTRACT = "experiments/stage75/contracts.md"
MIGRATIONS = "experiments/narrow_fix/current17.json"
GENERATED = "experiments/stage46g/results.json"
EXAMPLES = ("stdlib/examples/", "examples/std/", "examples/native/", "examples/imports/", "examples/word_view/")
CALL = re.compile(r"\binst\s+\w+(?:\[[^\]]+\])?\s*=\s*(?:(\w+)\.)?(\w+)")
PROJECTS = {
    "26/Fir5": ("experiments/stage26dsp/fir/Fir5.xdl", (),
                ("std.numeric", "dsp.multiply=experiments/stage26dsp/fir/multiply.xdl")),
    "26/VideoEdge": ("experiments/stage26dsp/video/VideoEdge.xdl", (),
                     ("std.numeric", "video.rows=experiments/stage26dsp/video/rows.xdl",
                      "stream.flow=experiments/stage26dsp/video/flow.xdl")),
    "46b/Lane32": ("experiments/stage46b/Lane32.xdl", (), ("std.coding",)),
    "46b/Cordic": ("experiments/stage46b/Cordic.xdl", ("examples/dsp/CordicShift.xdl",), ("std.coding",)),
    "46d/Alu32": ("experiments/stage46d/Alu32.xdl", (), ("std.math",)),
    "46d/Fft4": ("examples/fft/Fft4.xdl", ("experiments/stage46d/Butterfly8.xdl",),
                 ("std.math", "std.numeric")),
    "46dwide/Fft4": ("examples/fft/Fft4.xdl", ("experiments/stage46d/wide/Butterfly8.xdl",
                      "experiments/stage46d/wide/Narrow8.xdl"), ("std.math", "std.numeric")),
    "46h/Fir5": ("examples/stage46h/Fir5.xdl", (), ("std.product",)),
    "46h/Mac2": ("examples/mac/Mac2.xdl", ("examples/stage46h/Mac1.xdl",), ("std.product",)),
}


def frozen():
    blob = subprocess.check_output(["git", "archive", REV, "--", "*.xdl", CONTRACT, MIGRATIONS, GENERATED],
                                   cwd=ROOT)
    with tarfile.open(fileobj=io.BytesIO(blob)) as archive:
        return {entry.name: archive.extractfile(entry).read() for entry in archive if entry.isfile()}


def public(files):
    entries = re.findall(r"^\| `(std\.\w+\.(\w+))`", files[CONTRACT].decode(), flags=re.MULTILINE)
    result = {name: key for key, name in entries}
    require(len(result) == len(entries) == 45, "unexpected public list")
    return result


def scan(files, migrations):
    names = public(files)
    sites = {name: [] for name in names}
    for path, content in files.items():
        if not path.endswith(".xdl"):
            continue
        code = re.sub(r"//[^\n]*", "", content.decode())
        role = ("project" if path in migrations else "example" if path.startswith(EXAMPLES)
                else "internal" if path.startswith("stdlib/std/") else "trial")
        for match in CALL.finditer(code):
            qualifier, name = match.groups()
            if name not in names:
                continue
            sites[name].append([path, code.count("\n", 0, match.start())+1, role, qualifier])
    return sites


def digest(data):
    return sha256(data).hexdigest()


def legacy(root, files, top, report):
    """The N3 generator remains useful only if all 14 results match the original input digests."""
    folder = root / "stage17" / top
    folder.mkdir(parents=True)
    if top == "Conv":
        stage_sources(folder)
    paths = {}
    by_hash = {digest(data): key for key, data in files.items() if key.endswith(".xdl")}
    for name, expected in report["sources"].items():
        dest = folder / name
        if expected in by_hash:
            origin = by_hash[expected]
            dest.write_bytes(files[origin])
            paths[name] = origin
        require(digest(dest.read_bytes()) == expected, f"changed stage17 input {top} {name}")
    main = top + ".xdl"
    args = [main]
    for name in sorted(set(report["sources"]) - {main}):
        args.extend(("--lib", name))
    return folder, args, paths


def modern(root, main, sources, keys):
    args = [main]
    for source in sources:
        args.extend(("--lib", source))
    for key in keys:
        if "=" not in key:
            key = key + "=stdlib/std/" + key.split(".")[1] + ".xdl"
        args.extend(("--library", key))
    return root, args, {name: name for name in (main, *sources)}


def inspect(exe, folder, args, paths, files):
    data = subprocess.check_output([exe, *args, "--emit", "netmap"], cwd=folder, timeout=30)
    mapping = json.loads(data)
    names = public(files)
    counts = Counter()
    locations = set()
    for path, kind in mapping["paths"].items():
        name = kind.rsplit("$$", 1)[-1].split("$")[0]
        if name not in names or "." not in path:
            continue
        parent, site = path.rsplit(".", 1)
        caller = mapping["definitions"][mapping["paths"][parent]]
        if caller["source"] not in paths or paths[caller["source"]].startswith("stdlib/"):
            continue
        body = mapping["definitions"][kind]
        implementation = next(p for p in files if p.startswith("stdlib/") and p.endswith("/"+name+".xdl"))
        require(mapping["sources"][body["source"]] == digest(files[implementation]), f"{path} wrong source")
        if "$$" in kind:
            require(kind.split("$$")[0].replace("$", ".") == names[name].rsplit(".", 1)[0],
                    f"{path} wrong binding")
        locations.add((name, paths[caller["source"]], caller["instances"][site]["source"]["line"]))
        counts[kind] += 1
    require(counts, f"no standard components reached in {args[0]}")
    return dict(netmap=digest(data), direct=dict(counts)), locations


def generated(files):
    rows = json.loads(files[GENERATED])["runs"]
    # Count the bridge and target once, omitting loopback, mutants and alternate packings.
    return {key: rows[key]["instances"] for key in ("AxiBridge.fork", "AxiDevice.both",
                                                     "Fabric.join", "VideoEdge.delay", "EdgeMask.all")}


def collect(exe):
    require(digest(exe.read_bytes()) == RC, "expected the 77 release candidate")
    files = frozen()
    names = public(files)
    with TemporaryDirectory(prefix="xdl-78lib-") as tmp:
        root = Path(tmp)
        for path, source in files.items():
            dest = root / path
            dest.parent.mkdir(exist_ok=True, parents=True)
            dest.write_bytes(source)
        configs = {key: modern(root, *inputs) for key, inputs in PROJECTS.items()}
        for top, trial in json.loads(files[MIGRATIONS])["trial"].items():
            configs["17/"+top] = legacy(root, files, top, trial)
        gates = {path for _, _, paths in configs.values() for path in paths.values() if not path.startswith("stdlib/")}
        sites = scan(files, gates)
        expected = {(name, path, row) for name, refs in sites.items()
                    for path, row, role, _ in refs if role == "project"}
        projects = {}
        actual = set()
        for key, config in configs.items():
            projects[key], seen = inspect(exe, *config, files)
            actual.update(seen)
        require(expected == actual, f"unresolved project calls {expected ^ actual}")
    require(digest(exe.read_bytes()) == RC, "changed compiler")
    return dict(commit=REV, compiler=RC, files=sum(p.endswith(".xdl") for p in files),
                inputs={key: digest(files[key]) for key in (CONTRACT, GENERATED, MIGRATIONS)},
                sites={names[key]: refs for key, refs in sites.items()}, projects=projects,
                generated=generated(files))


def metrics(data):
    expanded = Counter()
    for row in data["projects"].values():
        for kind, count in row["direct"].items():
            expanded[kind.rsplit("$$", 1)[-1].split("$")[0]] += count
    for key, refs in sorted(data["sites"].items()):
        if key == "std.flow.XStored":
            continue
        name = key.rsplit(".", 1)[-1]
        roles = Counter(site[2] for site in refs)
        yield (key, roles["project"], expanded[name], roles["example"], roles["trial"], roles["internal"])
