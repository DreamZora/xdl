"""Build a local Linux trial kit from committed inputs, then test the unpacked copy."""
import argparse
import gzip
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
from tempfile import TemporaryDirectory
from .source import cargo, revision

TARGET = "x86_64-unknown-linux-gnu"
BLINK = "examples/blink/next.xdl"
ROWS = "examples/blink/short.jsonl"
IMPORTS = "examples/imports"
STD = "examples/std"
WORDS = "examples/word_view"
NATIVE = "examples/native"
DOC = "experiments/stage18/QUICKSTART.md"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(data):
    return sha256(data).hexdigest()


def check_default(root, *, native=True):
    def run(*args, error=None, data=b""):
        result = subprocess.run(["./xdl", *args], cwd=root, env={}, input=data,
                                capture_output=True, timeout=20)
        if error is None:
            require(result.returncode == 0 and not result.stderr, (args, result.stderr))
        else:
            require(result.returncode == 1 and error in result.stderr, (args, result.stderr))
        return result.stdout

    args = (BLINK, "-P", "CLK_HZ=6", "--sim", ROWS)
    lines = list(map(json.loads, run(*args).splitlines()))
    require([r["after"]["led"] for r in lines[:-1]] == [0, 0, 0, 1, 0], "wrong divider")
    require(lines[-1] == dict(checked=5, engine="interpreter", samples=5, status="ok"), "blink")
    request = dict(version=1, top=BLINK, params=dict(CLK_HZ=6), sim=ROWS, stream_trace=True)
    reply = json.loads(run("--session-v1", data=json.dumps(request).encode() + b"\n"))
    require(reply["ok"] and reply["trace"] == lines, "session observations differ")
    run(BLINK, "--sim", ROWS, error=b"E_MISMATCH: sample 4 phase=after signal=led")
    run(*args, "--engine", "orc", error=b"E_TARGET")
    for name, count in [("Widen", 4), ("AudioMeter", 10), ("AlarmPanel", 8)]:
        sample = f"{IMPORTS}/{name}"
        trace = run(sample + ".xdl", "--sim", sample + ".jsonl")
        require(json.loads(trace.splitlines()[-1])["checked"] == count, name)
    sources = json.loads(run(f"{IMPORTS}/AudioMeter.xdl", "--emit", "sources"))
    require(len(sources["files"]) == 15, "incomplete transitive library graph")
    for item in sources["files"]:
        require(digest((root / item["path"]).read_bytes()) == item["sha256"], item["path"])
    for name, groups, count in [
        ("GrantPair", ["arb", "flow"], 10), ("MaskedPick", ["bits"], 4),
        ("StoredFifo", ["flow", "storage"], 10), ("Quantize", ["numeric"], 6),
        ("LevelMonitor", ["cdc"], None),
    ]:
        top = f"{STD}/{name}.xdl"
        flags = [arg for group in groups for arg in ("--library", f"std.{group}=stdlib/std/{group}.xdl")]
        run(top, error=b"E_IMPORT")
        inventory = json.loads(run(top, *flags, "--emit", "sources"))
        require({edge["key"] for edge in inventory["bindings"]} ==
                {f"std.{group}" for group in groups}, name)
        if count is None:
            signature = json.loads(run(top, *flags, "--emit", "signature"))
            require(set(signature["domains"]) == {"src", "dst"}, name)
        else:
            trace = run(top, *flags, "--sim", f"{STD}/{name}.jsonl")
            require(json.loads(trace.splitlines()[-1])["checked"] == count, name)
    view = (f"{WORDS}/ProductView.xdl", "--library", "std.words=stdlib/std/words.xdl")
    samples = run(*view, "--sim", f"{WORDS}/short.jsonl")
    require(json.loads(samples.splitlines()[-1])["checked"] == 8, "product and field window")
    for kind in ("sv", "v", "rtlil", "gates"):
        out = run(*view, "--emit", kind)
        require(b"ProductView" in out and b"XWindow" in out, f"{kind} incomplete library view")
    if native:
        block = f"{NATIVE}/BlockFold.xdl"
        observations = [json.loads(row) for row in run(block, "--sim", f"{NATIVE}/short.jsonl").splitlines()]
        require([row["after"]["dst_data"] for row in observations[:-1]] == [2, 12, 12, 9, 16, 0]
                and observations[-1]["checked"] == 6, "typed fold or illegal mode")
        for kind in ("sv", "v", "rtlil", "gates"):
            require(b"BlockFold" in run(block, "--emit", kind), f"{kind} missing fold")
        for impl in ("std", "native"):
            count = run(f"{NATIVE}/CountTop.xdl", "--library", f"std.coding=stdlib/{impl}/coding.xdl",
                        "--sim", f"{NATIVE}/count.jsonl")
            require(json.loads(count.splitlines()[-1])["checked"] == 5, impl)
    trial = root / "Local.xdl"
    trial.write_text("module T(in a:bit, out q:bit) { let v: bit = a ? 2 : 0 drive q = v }")
    run(trial.name, error=b"E_RANGE")
    trial.unlink()
    for kind in ("sv", "v", "rtlil", "gates"):
        out = run(BLINK, "--emit", kind)
        require(b"Blink" in out and BLINK.encode() in out, f"{kind} lost source mapping")
    for path in sorted((root / "stdlib/trial").glob("*.xdl")):
        sig = json.loads(run(str(path.relative_to(root)), "--emit", "signature"))
        require(sig["module"] == path.stem, path)
    sim = run("stdlib/examples/LimitStage.xdl", "--lib", "stdlib/trial/XNarrow.xdl",
              "--lib", "stdlib/trial/XStored.xdl", "--lib", "stdlib/trial/XExtend.xdl",
              "--sim", "stdlib/examples/short.jsonl")
    require(json.loads(sim.splitlines()[-1])["checked"] == 10, "library sample")


def archive(files):
    buf = io.BytesIO()
    with gzip.GzipFile(filename="", fileobj=buf, mode="wb", mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode="w") as tar:
            for name, data in sorted(files.items()):
                info = tarfile.TarInfo(name)
                info.mode = 0o755 if name in ("xdl", "xumi") else 0o644
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def static_flags(root, version):
    flags = f"-C target-feature=+crt-static --remap-path-prefix={root}=."
    if version in ("1.0.0", "1.0.1"):
        for name in ("cargo", "rustup"):
            origin = Path(os.environ.get(name.upper() + "_HOME", Path.home() / ("." + name)))
            flags += f" --remap-path-prefix={origin}=/{name}"
    if version == "1.0.1":
        # The pinned Linux static PIE uses glibc's own packed relocation reader.
        flags += " -C link-arg=-Wl,-z,pack-relative-relocs"
    return flags


def static_environment(root, version):
    """Select the distribution profile without changing Cargo's development defaults."""
    env = dict(os.environ, RUSTFLAGS=static_flags(root, version))
    env.pop("CARGO_ENCODED_RUSTFLAGS", None)
    if version == "1.0.1":
        env.update(CARGO_PROFILE_RELEASE_LTO="fat", CARGO_PROFILE_RELEASE_OPT_LEVEL="2",
                   CARGO_PROFILE_RELEASE_CODEGEN_UNITS="1", CARGO_PROFILE_RELEASE_PANIC="unwind")
    return env


def build(root, rev):
    # Read only committed sources, including the lockfile. Do not package a
    # pre-existing local executable or pick up untracked example modifications.
    config = cargo(rev)
    native = [NATIVE] if "native" in config["features"]["default"] else []
    source = subprocess.check_output(["git", "archive", rev, "Cargo.toml", "Cargo.lock",
                                      "build.rs", "src", "stdlib", "examples/*.rs", BLINK, ROWS, IMPORTS, STD, WORDS, *native, DOC])
    with tarfile.open(fileobj=io.BytesIO(source)) as tar:
        tar.extractall(root, filter="data")
    env = static_environment(root, config["package"]["version"])
    env["CARGO_TARGET_DIR"] = str(root / "target")
    subprocess.run(["cargo", "build", "--release", "--locked", "--bin", "xdl",
                    "--target", TARGET, "-j4"], cwd=root, env=env, check=True)
    binary = root / "target" / TARGET / "release/xdl"
    elf = subprocess.check_output(["readelf", "-d", "-l", binary], env=dict(os.environ, LC_ALL="C"))
    require(b"NEEDED" not in elf and b"INTERP" not in elf, "dynamic dependencies")
    paths = [root / BLINK, root / ROWS, root / WORDS / "ProductView.xdl", root / WORDS / "short.jsonl", root / "stdlib/examples/LimitStage.xdl",
             root / "stdlib/examples/short.jsonl", root / "stdlib/trial.xdl",
             *(root / "stdlib/trial").glob("*.xdl"),
             *(root / "stdlib/std").glob("*.xdl"),
             *(root / "stdlib/native").glob("*.xdl"),
             *(root / NATIVE).glob("*.xdl"), *(root / NATIVE).glob("*.jsonl"),
             *(root / STD).glob("*.xdl"), *(root / STD).glob("*.jsonl"),
             *(root / IMPORTS).rglob("*.xdl"), *(root / IMPORTS).glob("*.jsonl")]
    files = {str(path.relative_to(root)): path.read_bytes() for path in paths}
    files.update({"xdl": binary.read_bytes(), "README.md": (root / DOC).read_bytes()})
    metadata = dict(commit=rev, target=TARGET, features=config["features"]["default"], channel="local-trial",
                    version=config["package"]["version"],
                    rustc=subprocess.check_output(["rustc", "-V"], text=True).strip(),
                    lock_sha256=digest((root / "Cargo.lock").read_bytes()),
                    sha256={k: digest(v) for k, v in files.items()})
    files["manifest.json"] = (json.dumps(metadata, sort_keys=True, indent=2)+"\n").encode()
    return archive(files)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="new .tar.gz path")
    parser.add_argument("--revision", default="HEAD", help="trusted Git revision to build")
    args = parser.parse_args()
    if args.out.exists():
        parser.error("output already exists")
    rev = revision(args.revision)
    with TemporaryDirectory() as root:
        data = build(Path(root), rev)
    with TemporaryDirectory() as folder:
        root = Path(folder)
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            tar.extractall(root, filter="data")
        manifest = json.loads((root / "manifest.json").read_bytes())
        for name, expected in manifest["sha256"].items():
            require(digest((root / name).read_bytes()) == expected, name)
        check_default(root, native="native" in manifest["features"])
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("xb") as file:
        file.write(data)
    print(json.dumps(dict(commit=rev, sha256=digest(data), compiler=manifest["sha256"]["xdl"])))


if __name__ == "__main__":
    main()
