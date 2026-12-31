"""Generate a locked Dispatch project from one grouping choice, including checked events."""
import argparse
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from xumi_tools.project import build, digest, ProjectError
from ..stage35b import latency, source
from ..stage40a import source as core40a
from . import HERE, reference, require, schedule

RADICES = ("8x9", "8")
HEADER = '''version = 1
top = "Dispatch"
source = "Dispatch.xum"

[params]
L = {lag}

[dependencies]
probe = {{ path = "probe/xumi.toml", version = "1.0.0" }}

[tests]
latency = "events.jsonl"
'''
CHILD = '''version = 1
top = "Probe"
source = "Probe.xum"

[package]
name = "probe"
version = "1.0.0"
'''


def group(radix):
    require(radix in RADICES, "choose 8x9 or 8")
    probe = source(65, radix, True)
    lag = latency(65, radix, True)
    if radix == "8x9":
        require(probe == core40a(), "40a selector changed")
    return lag, probe


def generate(directory, radix, *, full=False):
    lag, probe = group(radix)
    top = (HERE/"Dispatch.xum").read_text()
    for old, new in (("L: pos = 2", f"L: pos = {lag}"),
                     ("where L >= 2 where L <= 3", f"where L == {lag}")):
        require(top.count(old) == 1, "updated Dispatch template needs a new binding")
        top = top.replace(old, new)
    directory.mkdir(parents=True, exist_ok=False)
    (directory/"probe").mkdir()
    (directory/"probe/Probe.xum").write_text(probe)
    (directory/"probe/xumi.toml").write_text(CHILD)
    (directory/"Dispatch.xum").write_text(top)
    manifest = directory/"xumi.toml"
    manifest.write_text(HEADER.format(lag=lag))
    rows = schedule()
    expected, _ = reference(rows, lag)
    # Default to the short check. The full trace also exercises stalls, cancellation and drain.
    with (directory/"events.jsonl").open("w") as events:
        for i, (_, pins) in enumerate(rows if full else rows[:72]):
            for clk in (0, 1):
                record = dict(inputs=dict(pins, clk=clk), expect=expected[2*i+clk])
                print(json.dumps(record, separators=(",", ":")), file=events)
    return manifest


def check_failure(manifest, compiler, code, *, repin=False):
    try:
        build(manifest, compiler, events=True, write_lock=repin, locked=not repin)
    except ProjectError as exc:
        require(exc.code == code, f"expected {code}, got {exc.code} {exc}")
        return exc
    raise ValueError(f"missing {code}")


def verify(directory, radix, compiler, *, full=False):
    manifest = generate(directory, radix, full=full)
    normal = build(manifest, compiler, events=True, write_lock=True)
    lock = directory/"xumi.lock"
    locked = digest(lock)
    lag, _ = group(radix)
    alt, other = group(next(option for option in RADICES if option != radix))
    graph = normal.artifacts["ir"]
    require(graph["definitions"]["Dispatch"]["parameters"] == {"L": lag} and
            graph["definitions"]["Probe$W$65"]["source"] == "probe/Probe.xum", "unbound selector")
    result = normal.report["units"]["@root"]["traces"]["latency"]
    require(result["checked"] == (8792 if full else 144), result)

    # Corrupt a private copy only. A failed rebuild must never replace the working lock.
    with TemporaryDirectory() as tmp:
        bad = Path(tmp)/"copy"
        shutil.copytree(directory, bad)
        local = bad/manifest.name
        local.write_text(HEADER.format(lag=alt))
        wrong = check_failure(local, compiler, "E_CONSTRAINT")
        require(f"L == {lag} failed" in str(wrong), str(wrong))
        local.write_bytes(manifest.read_bytes())
        probe = bad/"probe/Probe.xum"
        probe.write_text(other)
        stale = check_failure(local, compiler, "E_LOCK")
        require(stale.context["changed"] == ["packages", "probe", "sha256", "probe/Probe.xum"],
                stale.context)
        relock = check_failure(local, compiler, "E_MISMATCH", repin=True)
        require(f"event {2*(2+lag)} signal=grant expected=0 actual=1" in str(relock), str(relock))
        require(digest(bad/lock.name) == locked, "failed update changed lock")
        probe.write_bytes((directory/"probe/Probe.xum").read_bytes())
        restored = build(local, compiler, events=True, locked=True)
        require(restored.artifacts == normal.artifacts, "restore changed the design")
        require(restored.report["units"]["@root"]["traces"]["latency"] == result,
                "restore changed the checked trace")
    return dict(radix=radix, latency=lag, checked=result["checked"], wrong_lag=wrong.code,
                stale=stale.code, repin=str(relock), lock=locked)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--radix", choices=RADICES, required=True)
    parser.add_argument("--out", type=Path, required=True, help="new directory")
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--full", action="store_true", help="include all 4,396 cycles")
    args = parser.parse_args()
    print(json.dumps(verify(args.out, args.radix, args.compiler, full=args.full), ensure_ascii=False))


if __name__ == "__main__":
    main()
