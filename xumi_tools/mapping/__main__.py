"""Map Xumi to a trusted local target, or rebuild and check an existing delivery."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory

from ..project.manifest import digest, encoded, library_options
from . import choose, inspect, operations, profile, require


def assignments(pairs, convert=str):
    values = {}
    for pair in pairs:
        name, sep, value = pair.partition("=")
        require(sep and name and value and name not in values, f"invalid or duplicate {pair!r}")
        values[name] = convert(value)
    return values


def executable(name):
    path = shutil.which(name)
    require(path, f"missing executable: {name}")
    return Path(path).resolve()


def compile_design(compiler, req):
    proc = subprocess.run([compiler, "--session-v1"], input=json.dumps(req).encode()+b"\n",
                          capture_output=True, timeout=120)
    if not proc.stdout:
        raise ValueError(proc.stderr.decode(errors="replace"))
    reply = json.loads(proc.stdout)
    require(proc.returncode == 0 and reply["ok"] and reply["version"] == 1,
            f"Xumi rejected input: {reply.get('diagnostic')}")
    return reply["artifacts"]


def dependencies(path):
    """Bind the persistent files in Yosys's dependency record, not ABC scratch names."""
    files = {}
    for word in path.read_text().split(": ", 1)[1].split():
        if word == "design.il" or re.fullmatch(r".*/yosys-abc-[A-Za-z0-9]+/output\.aig", word):
            continue
        source = Path(word)
        require(source.is_absolute(), f"unsupported dependency path: {word}")
        files[str(source.resolve())] = digest(source)
    path.unlink()
    return files


def check_synthesis(proc):
    if not proc.returncode:
        return
    detail = proc.stderr.decode(errors="replace").strip()
    if proc.returncode < 0:
        number = -proc.returncode
        try:
            reason = signal.Signals(number).name
        except ValueError:
            reason = f"signal {number}"
    else:
        reason = f"exit {proc.returncode}"
    raise ValueError(f"yosys failed ({reason})" + (f": {detail}" if detail else ""))


def build(args, work, *, adapter=None):
    config = args.target.read_bytes()
    doc = profile(config)
    kinds = sorted(args.require or [])
    fmt = choose(doc, kinds)
    caps = {k: doc["capabilities"][k] for k in kinds}
    compiler, yosys = executable(args.compiler), executable("yosys")
    tools = dict(compiler=compiler, yosys=yosys, abc=yosys.with_name("yosys-abc"))
    inputs = {k: digest(p) for k, p in tools.items()}
    req = dict(version=1, top=args.source, libs=args.lib, libraries=library_options(args.library),
               images=assignments(args.image), params=assignments(args.params, int),
               emit=["ir", "sources", fmt])
    images = {k: digest(p) for k, p in req["images"].items()}
    art = compile_design(compiler, req)
    top, rows = operations(art["ir"], caps)
    (work/"design.il").write_text(art[fmt])
    (work/"ir.json").write_bytes(encoded(art["ir"]))
    (work/"sources.json").write_bytes(encoded(art["sources"]))
    flags = doc["options"] + [f for cap in caps.values() for f in cap["options"]]
    # Only explicitly executed package code can supply an alternative flow.
    # The user's profile and CLI still accept no script fragments.
    synth = (" ".join([doc["synth"], "-top", top, *flags]) if adapter is None
             else adapter.synthesis(top, doc, kinds))
    script = (f"read_rtlil design.il; hierarchy -check -top {top}; flatten; "
              f"check -assert; write_json raw.json; {synth}; check -assert; scc -expect 0; "
              "write_json mapped.json; write_verilog -noattr mapped.v")
    proc = subprocess.run([yosys, "-E", "deps", "-qp", script], cwd=work,
                          capture_output=True, timeout=180)
    check_synthesis(proc)
    tech = dependencies(work/"deps")
    raw, mapped = (json.loads((work/p).read_bytes())["modules"][top]
                   for p in ("raw.json", "mapped.json"))
    matches = inspect(raw, mapped, rows, caps)
    if adapter is not None:
        adapter.verify(mapped, matches)
    evidence = None
    if args.replay is not None:
        from ..replay.runner import replay
        evidence = replay(contract_path=args.replay, netlist=work/"mapped.json",
                          vectors=args.vectors, model_root=args.model_root, receipt=args.receipt)
        require(evidence["top"] == top, "replay selected a different top")
        require(evidence["status"] == "passed",
                f"replay failed: first={evidence['first']}, links={evidence['pins']['mismatches']}")
        require(evidence["inputs"]["netlist"] == digest(work/"mapped.json"), "replayed netlist changed")
        (work/"replay.json").write_bytes(encoded(evidence))
    for row in art["sources"]["files"]:
        require(row["sha256"] == digest(row["path"]), f"source changed: {row['path']}")
    require(config == args.target.read_bytes()
            and images == {k: digest(p) for k, p in req["images"].items()}
            and inputs == {k: digest(p) for k, p in tools.items()}, "input changed during build")
    report = dict(format="xumi-mapping-v1", top=top, target=doc["target"],
                  profile_sha256=sha256(config).hexdigest(), request=req, required=kinds,
                  backend=fmt, operations=rows, matches=matches, image_sha256=images,
                  tools=inputs, dependencies=tech, script=script,
                  cells=Counter(c["type"] for c in mapped["cells"].values()),
                  artifacts={p.name: digest(p) for p in work.iterdir()},
                  status="mapped", timing="not_run", functional_replay="not_run")
    if evidence is not None:
        report["functional_replay"] = evidence["functional_replay"]
        report["replay"] = dict(events=evidence["events"], checked=evidence["checked"],
                                pins=evidence["pins"], binding=evidence["binding"])
    (work/"report.json").write_bytes(encoded(report))
    return report


def compare(actual, expected):
    require(actual.is_dir() and not actual.is_symlink(), "expected an existing delivery directory")
    require({p.name for p in actual.iterdir()} == {p.name for p in expected.iterdir()},
            "different file set")
    for p in sorted(expected.iterdir()):
        file = actual/p.name
        require(not file.is_symlink() and file.is_file() and digest(file) == digest(p),
                f"different file: {p.name}")


def main(*, target: Path | None = None, required: str | None = None, adapter=None):
    """An explicit adapter can pin a profile and its default hard operation."""
    cli = argparse.ArgumentParser(description=__doc__)
    if (target is None) != (required is None) or (adapter is not None and target is None):
        cli.error("E_PROFILE: an adapter must specify both target and operation")
    cli.add_argument("source", help="top .xum source")
    cli.add_argument("--target", type=Path, required=target is None,
                     help="trusted target TOML" if target is None else argparse.SUPPRESS)
    cli.add_argument("--compiler", default="target/release/xumi")
    cli.add_argument("--lib", action="append", default=[])
    cli.add_argument("--library", action="append", default=[])
    cli.add_argument("--image", action="append", default=[])
    cli.add_argument("-P", dest="params", action="append", default=[])
    # Preserve the old unambiguous --require prefixes now shared with --replay and --receipt.
    if target is None:
        mode = cli.add_mutually_exclusive_group(required=True)
        mode.add_argument("--require", "--r", "--re", action="append", choices=("product", "ram"),
                          help="require one hard block per selected operation")
    else:
        mode = cli
        cli.add_argument("--require", "--r", "--re", help=argparse.SUPPRESS)
    mode.add_argument("--logic", action="store_true", help="use ordinary direct gates")
    cli.add_argument("--replay", type=Path, metavar="CONTRACT", help="require independent mapped replay")
    cli.add_argument("--vectors", type=Path, help="complete replay events (JSONL)")
    cli.add_argument("--model-root", type=Path, help="trusted directory of pinned simulation models")
    cli.add_argument("--receipt", type=Path, help="independent replay digests")
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--check", action="store_true", help="rebuild and compare, without writing")
    args = cli.parse_args()
    if args.replay is not None and args.vectors is None:
        cli.error("--replay requires --vectors")
    if not args.replay and any((args.vectors, args.model_root, args.receipt)):
        cli.error("--vectors, --model-root and --receipt require --replay")
    if target is not None:
        if args.target is not None or args.require is not None:
            cli.error("E_PROFILE: --target and --require are fixed by the adapter")
        args.target, args.require = target, [] if args.logic else [required]
    try:
        if not args.check:
            require(not args.out.exists() and not args.out.is_symlink(), "output already exists")
            args.out.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=None if args.check else args.out.parent) as tmp:
            work = Path(tmp)/"stage"
            work.mkdir()
            report = build(args, work, adapter=adapter)
            if args.check:
                compare(args.out, work)
            else:
                work.rename(args.out)
        print(json.dumps(report, sort_keys=True, indent=2))
        return 0
    except (OSError, ValueError, TypeError, IndexError, KeyError, subprocess.TimeoutExpired) as exc:
        print(f"E_MAPPING: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
