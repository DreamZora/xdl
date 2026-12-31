"""Correlate migration receipts with the separately archived RC2 build and existing vectors."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from experiments.legacy_release import ROOT as V1
from xumi_tools.coverage import require
from xumi_tools.project import digest
from ..stage75 import contracts, fingerprint as report_hash
from ..stage76 import PHASES, fingerprint
from ..stage78.__main__ import SUITES
from ..stage83build import RC1
from ..stage83build.archive import audit as builds
from . import EDITOR_SOURCES, HERE, MASK, RC2, history, library_delta, read
from .library import UPDATED, WIDTH, reference, rows, stored_reference


def subtree(files, prefix):
    return {k.removeprefix(prefix): v for k, v in files.items() if k.startswith(prefix)}


def identity(folder):
    built = builds(folder)["builds"][0]
    meta = built["package"]
    release = read(folder / "release.json")["sha256"]
    previous = history()["kits"]
    libs = subtree(release, "stdlib/")
    expected = dict(version=f"xdl {RC2}", compiler=meta["compiler"], release=built["release"],
                    trial=meta["trial"], commit=meta["commit"], stdlib=fingerprint(libs))
    old = subtree(read(RC1 / "release.json")["sha256"], "stdlib/")
    return dict(kits=dict(preview=previous["old"], rc1=previous["new"], rc2=expected),
                package=meta["sha256"], orc=built["programs"]["orc"], mask=library_delta(old, libs),
                libraries=release["LIBRARIES.md"], examples=fingerprint(subtree(release, "examples/")))


def library(stamps):
    prior = read(HERE.parent / "stage75/results.json")
    for name, path in UPDATED.items():
        artifact = HERE.parent / "stage78mask" / path
        prior["suites"][name] = dict(reference=digest(artifact), rows=len(read(artifact)["cases"]))
    src = V1 / "stdlib"
    files = {str(p.relative_to(src)): digest(p) for glob in ("trial.xdl", "std/*.xdl", "trial/*.xdl",
                                                             "examples/*.xdl") for p in src.glob(glob)}
    prior["public"].update(kit=report_hash(files), headers=report_hash(contracts()))
    prior["stored"] = stored_reference(prior)
    selected = {key: prior[key] for key in ("public", "fft", "stored", "suites")}
    return dict(programs=stamps, **{k: report_hash(v) for k, v in selected.items()},
                example=read(HERE.parent / "stage75/rc.json")["example"],
                report=report_hash(dict(programs=stamps, **selected)))


def cross(stamps):
    reports = {}
    for name, path in SUITES.items():
        source = HERE.parent / ("stage78" + name) / path
        data = read(source)
        (data["identity"] if name == "lang" else data)["compiler"] = stamps["compiler"]
        reports[name] = dict(reference=digest(source), actual=fingerprint(data))
    return dict(compiler=stamps["compiler"], baseline=stamps["baseline"], reports=reports)


def exact(width):
    source, trace = sha256(), sha256()
    for i, row in enumerate(rows(width), 1):
        source.update((json.dumps(row, sort_keys=True) + "\n").encode())
        sample = dict(after=row["expect"], before=None, sample=i)
        trace.update((json.dumps(sample, sort_keys=True, separators=(",", ":")) + "\n").encode())
    traces = {}
    for name in ("baseline", "compiler", "orc"):
        head = trace.copy()
        engine = "orc" if name == "orc" else "interpreter"
        end = dict(checked=i, engine=engine, samples=i, status="ok")
        head.update((json.dumps(end, separators=(",", ":")) + "\n").encode())
        traces[name] = head.hexdigest()
    return dict(inputs=source.hexdigest(), checked=1 << width, traces=traces)


def migration(data, stamps):
    old = history()
    require(data["observations"] == fingerprint(old["observations"])
            and data["preview"] == fingerprint(old) and set(data["phases"]) == set(PHASES),
            "incomplete protocol replay")
    phases = data["phases"]
    for name, record in phases.items():
        legacy = name in ("baseline", "rollback")
        require(record["compiler"] == stamps["baseline" if legacy else "compiler"]
                and record["added"] == old["phases"]["upgrade"]["added"]
                and record["cache"] == old["phases"][name]["cache"]
                and record["previous"] == old["phases"][name]["previous"]
                and record["lock"] == old["observations"]["lock"]
                and record["bundle"] == phases["baseline" if legacy else "fresh"]["bundle"]
                and record["catalog"] == phases["baseline" if legacy else "fresh"]["catalog"],
                f"inconsistent phase {name}")
        require((record["project"] == old["observations"]["project"]) == (name != "fresh"),
                "unexpected project change")
    require(phases["baseline"]["bundle"] == old["phases"]["upgrade"]["bundle"]
            and phases["baseline"]["bundle"] != phases["fresh"]["bundle"]
            and phases["baseline"]["catalog"] == fingerprint(old["observations"]["catalog"])
            and phases["baseline"]["catalog"] != phases["fresh"]["catalog"], "missing version change")


def audit(data, folder):
    require(set(data) == {"identity", "migration", "editor", "points", "cross", "mask", "numeric", "library"},
            "missing migration evidence")
    actual = identity(folder)
    require(data["identity"] == actual, "wrong installation")
    stamps = dict(baseline=actual["kits"]["rc1"]["compiler"], compiler=actual["kits"]["rc2"]["compiler"],
                  orc=actual["orc"])
    migration(data["migration"], stamps)
    require(data["library"] == library(stamps), "incomplete library replay")
    require(data["cross"] == cross(stamps), "wrong cross-feature evidence")
    require(data["numeric"] == {k: reference(k, stamps) for k in WIDTH}, "width suite change")
    mask = data["mask"]
    refused = {mode + "-" + state: "E_LOCK" for mode in ("locked", "default") for state in ("hot", "cold")}
    require(mask["forward"] == mask["reverse"] == mask["unused"]["refused"] == refused,
            "missing stale lock refusal")
    require(mask["old"] == mask["compiler"] == mask["rollback"] and mask["migrate"] == mask["fresh"]
            and mask["unused"]["old"] != mask["unused"]["new"]
            and mask["old"]["lock"] != mask["fresh"]["lock"]
            and mask["old"]["artifacts"] != mask["fresh"]["artifacts"]
            and mask["old"]["first"] == dict(prior=None, direct=1, changed=None, library_value=None)
            and mask["fresh"]["first"] == dict(prior=None, direct=1, changed=None, library_value=1),
            "missing F47 migration")
    editor = data["editor"]
    for label in ("rc1", "rc2"):
        revision = actual["kits"][label]["commit"]
        require(revision in EDITOR_SOURCES and editor[label]["source"] == EDITOR_SOURCES[revision],
                f"wrong {label} editor source")
    require(editor["rc1"]["source"] != editor["rc2"]["source"]
            and editor["rc2"]["rc1"] == editor["rc2"]["rc2"] == []
            and editor["rc1"]["rc1"] == editor["rc1"]["rc2"]
            and [issue["code"] for issue in editor["rc1"]["rc1"]] == ["E_IMPORT"], "F51 drift")
    expected = {f"XExtend-{w}" if w in (8, 16) else f"XNarrow-{w}": exact(w) for w in (8, 16, 9, 13)}
    require(data["points"] == expected, "missing arithmetic trace or altered output")
    return stamps


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("record", type=Path)
    cli.add_argument("build", type=Path)
    args = cli.parse_args()
    print(audit(read(args.record), args.build))
