"""Pack a local Xumi acceptance kit and verify the extracted binary, libraries and examples."""

import argparse
import json
from pathlib import Path

from experiments.iteration.standalone import (
    MEMBERS, PUBLIC, RUNTIME, examples, exercise, isolated_run, trace_launches,
)
from experiments.stage72 import archive, dependencies, digest, encode, install, read_members, require
from experiments.stage84bom import check_tree

KIT = "xumi-local-linux-x86_64.tar.gz"
NOTICES = ("LICENSE", "LICENSE.zh-CN.md", "RIGHTS.md")
SOURCE_COUNT = 55


def sources(*, suffix=".xum"):
    # The directory is intentionally recursive: equally named stream and
    # word components live in different files. Exclude all other materials.
    root = Path("stdlib")
    files = {p for p in root.rglob("*" + suffix)}
    require(len(files) == SOURCE_COUNT and all(
        p.is_file() and p.resolve().is_relative_to(root.resolve()) for p in files
    ), f"expected {SOURCE_COUNT} local standard-library sources")
    return {str(p): p.read_bytes() for p in files | {root / "catalog.toml"}}


def catalog(run):
    root = ("--std", "--library-root", "stdlib", "--json")
    report = json.loads(run("catalog", "check", *root))
    samples = {"std.stream." + name: {"T": "uint[8]"} for name in PUBLIC["std.stream"]}
    require(report["status"] == "ok" and set(report["keys"]) == set(PUBLIC)
            and set(report["checked"]) == MEMBERS and report["sources"] == SOURCE_COUNT
            and report["samples"] == samples, "unexpected installed signatures or samples")
    explicit = json.loads(run("catalog", "check", "--catalog", "stdlib/catalog.toml", "--json"))
    require(report == explicit, "explicit catalog and standard root disagree")
    fifo = ("catalog", "show", "std.stream.fifo", *root, "--type", "T=sint[17]")
    run(*fifo, "-P", "D=0", error="E_PARAM")
    sig = json.loads(run(*fifo, "-P", "D=5"))["signature"]
    require(sig["inputs"]["src_data"]["type"] == sig["outputs"]["dst_data"]["type"] == "sint[17]"
            and sig["outputs"]["used"]["width"] == 3, "incorrect specialization after recovery")
    crossing = ("catalog", "show", "std.stream.crossing", *root, "--type", "T=sint[17]")
    run(*crossing, "-P", "D=3", error="E_CHANNEL")
    sig = json.loads(run(*crossing, "-P", "D=2"))["signature"]
    require(sig["parameters"]["D"] == 2 and all(
        sig[direction][pin]["type"] == "sint[17]" and sig[direction][pin]["domain"] == domain
        and sig["domains"][domain]["clock"] == clock
        for direction, pin, domain, clock in (
            ("inputs", "src_data", "tx", "clk_src"), ("outputs", "dst_data", "rx", "clk_dst"))
    ), "incorrect crossing payload or domains after recovery")
    groups = ("catalog", "show", "std.stream.group_arbiter", *root, "--type", "T=sint[17]")
    run(*groups, "-P", "N=0", error="E_PARAM")
    sig = json.loads(run(*groups, "-P", "N=5"))["signature"]
    require(sig["inputs"]["src_data"]["layout"] ==
            dict(element="sint[17]", name="Lanes", shape=[5], width=85)
            and sig["inputs"]["last"]["width"] == sig["outputs"]["grant"]["width"] == 5
            and sig["outputs"]["dst_data"]["type"] == "sint[17]"
            and sig["outputs"]["final_item"]["type"] == "bit", "wrong group or lane layout")
    return dict(keys=report["keys"], sources=report["sources"], samples=samples,
                group_recovery="N=0: E_PARAM; N=5: five sint[17] inputs and five tail flags",
                crossing_recovery="D=3: E_CHANNEL; D=2: sint[17], tx -> rx",
                fifo_recovery="D=0: E_PARAM; D=5: sint[17], used:uint[3]")


def launches(path):
    """Reconcile every command with its original strace span before counting it."""
    raw = path.read_bytes()
    log = path.with_suffix(".jsonl")
    if not log.exists():
        # Older logs have no command boundaries; only the chains can be checked.
        return trace_launches(raw.decode("utf-8", "surrogateescape"))
    offset = count = 0
    with log.open(encoding="utf-8") as stream:
        for count, line in enumerate(stream, 1):
            entry = json.loads(line)
            require("error" not in entry, f"invocation {count}: {entry.get('error')}")
            chunk = entry["raw"].encode("utf-8", "surrogateescape")
            require(entry["offset"] == offset and raw.startswith(chunk, offset),
                    f"invocation {count}: trace mismatch at byte {offset}")
            require(trace_launches(entry["raw"]) == 1, f"invocation {count}: extra exec chain")
            offset += len(chunk)
    require(count and offset == len(raw), f"incomplete invocation log: covered {offset}/{len(raw)} bytes")
    return count


def build(compiler, out, static_orc):
    require(not out.is_relative_to(Path.cwd()), "choose a new output directory outside the repository")
    out.mkdir(parents=True)
    notices = {name: Path(name).read_bytes() for name in NOTICES}
    for name, data in notices.items():
        require(b"LicenseRef-NCRL-1.0-draft.12" in data, f"missing Draft 12 notice: {name}")
    files = {"xumi": compiler.read_bytes(), **notices,
             "START.md": Path(__file__).with_name("START.md").read_bytes(),
             "dependencies.json": encode(dependencies()), **sources(), **examples()}
    package = out / KIT
    package.write_bytes(archive(files))
    restored = read_members(package.read_bytes())
    require(restored == files, "local kit changed during packaging")
    root = out / "kit"
    install(restored, root)
    check_tree(root, files)

    # Record the exact binary and process chain actually used, not just the
    # semantic version (shared with earlier packages).
    executable = root / "xumi"
    trace = out / "exec.log"
    run = isolated_run(root, executable, runtime=() if static_orc else RUNTIME, trace=trace)
    report = {"archive": KIT, "channel": "local-acceptance", "compiler_sha256": digest(executable.read_bytes()),
              "version": run("--version").decode().strip(), "catalog": catalog(run)}
    report.update(exercise(root, executable, static_orc=static_orc, trace=trace))
    report["isolated_invocations"] = launches(trace)
    (out / "report.json").write_bytes(encode(report))
    print(f"{executable}: {len(report['modules'])} exports in {len(report['designs'])} examples, "
          f"{report['isolated_invocations']} isolated invocations")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--static-orc", action="store_true")
    args = parser.parse_args()
    build(args.compiler.resolve(strict=True), args.out.resolve(), args.static_orc)
