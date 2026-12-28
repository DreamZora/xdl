"""Reconstruct the RC2 evidence from the six independent sets of records."""
import gzip
import json
from pathlib import Path

from ..stage51.kit import unique
from ..stage72 import digest, encode, require
from ..stage75 import recheck
from ..stage76 import fingerprint
from ..stage83build import read
from ..stage83build.archive import audit as builds
from ..stage83feedback import audit as feedback
from ..stage83legacy.check import audit as legacy
from ..stage83legacy.review import audit as diagnostic
from ..stage83mig.audit import audit as migration
from ..stage83mig.recover import FAILURE
from ..stage83perf.decision import verify as development
from ..stage83projects import check as projects
from ..stage83rcperf.report import audit as performance
from ..stage83systems import audit as systems

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
REV = "4332b874a9a8b9724f97278b780ccf854312d108464c30277e9e77d2f0190d11"
KIT = "ba97041182bf5eb2cf66bbdc23b7fb7039232237729225bb04fae39a0a318641"


def reconcile(groups, index):
    build = groups["build"]
    required = {group for item in index.values() for group in item["groups"]}
    require(set(groups) == required and set(index) == {f"F{i:02d}" for i in range(1, 54)},
            "incomplete evidence groups")
    first, second = build["builds"]
    package = first["package"]
    require(first == second and package["commit"] == REV and package["sha256"] == KIT,
            "different rebuilds or revision")
    for key in ("projects", "systems", "legacy"):
        require(groups[key]["package"] == package, key+" candidate")
    require(first["f45"] == groups["systems"]["reports"]["f45"], "matrix receipt")
    cli, jit = package["compiler"], first["programs"]["orc"]
    require(groups["projects"]["compiler"] == cli and groups["projects"]["orc"] == jit,
            "projects engines")
    old = build["baseline"]
    require(groups["mig"]["programs"] == dict(baseline=old["compiler"], compiler=cli, orc=jit),
            "migration programs")
    perf = groups["rcperf"]
    require(perf["packages"]["B"] == perf["packages"]["replica"] == package
            and perf["packages"]["A"] == old, "performance pair")
    return dict(package=package, baseline=old, programs=first["programs"],
                reports={k: digest(encode(v)) for k, v in groups.items()},
                systems=groups["systems"]["reports"], feedback=digest(encode(index)),
                timing=groups["projects"]["physical"], quiet=perf["quiet"],
                measurements=perf["verdict"], followup=groups["legacy"]["repeated"],
                tails=groups["legacy"]["tails"])


def upgraded(receipts):
    result = read(ROOT/"stage83mig/results.json")
    programs = migration(result, receipts)
    retry = read(ROOT/"stage83mig/timeout.json")
    product = read(recheck.archive("stage46h"))
    product["tools"].update(compiler=programs["compiler"], orc=programs["orc"])
    require(retry["initial"] == FAILURE and set(retry["suites"]) == set(recheck.ALL)
            and retry["suites"]["stage46h"] == fingerprint(product), "unverified product replay")
    return dict(programs=programs, evidence=digest(encode(result)), retry=digest(encode(retry)))


def collect():
    receipts = ROOT/"stage83build/rc2"
    record = builds(receipts)
    package = record["builds"][0]["package"]
    require(package["commit"] == REV and package["sha256"] == KIT, "unknown kit")
    system = ROOT/"stage83systems/rc2"
    previous = ROOT/"stage83legacy/rc2"
    physical = ROOT/"stage83projects"
    timed = ROOT/"stage83rcperf/rc2"
    project = json.loads(gzip.decompress((physical/"reports.json.gz").read_bytes()),
                         object_pairs_hook=unique)
    groups = dict(build=record, systems=systems(system), projects=projects(project, record),
                  mig=upgraded(receipts),
                  legacy=legacy(previous, package), rcperf=performance(timed, REV))
    require(groups["systems"] == read(system/"joint.json") and
            groups["projects"] == read(physical/"summary.json") and
            groups["rcperf"] == read(timed/"summary.json") and
            groups["legacy"] == read(previous/"summary.json"), "changed summary")
    follow = ROOT/"stage83legacy/diagnostics"
    extra = diagnostic(follow)
    require(extra == read(follow/"summary.json"), "stale counter or first edit summary")
    return dict(**reconcile(groups, feedback()), development=development(ROOT/"stage83perf"),
                additional=digest(encode(extra)))
