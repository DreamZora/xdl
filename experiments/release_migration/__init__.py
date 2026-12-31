"""Check both real installations and validate the archived upgrade against RC2."""
from pathlib import Path
import subprocess

from xumi_tools.coverage import require
from ..stage76 import PHASES, fingerprint
from ..stage76.__main__ import compare
from ..stage83build import read
from ..stage83mig import history

HERE = Path(__file__).resolve().parent
BUILD = HERE.parent / "release/build.json"
RC = read(HERE.parent / "stage83mig/results.json")
BASE = RC["identity"]["kits"]["rc2"]
CASES = ("test_exact_key_wins", "test_lock_blocks_rename_until_overlay_undone",
         "test_transitive_overlay_and_conflict")
TOOLS = ("xdl_tools", "experiments/editor", "experiments/stage81editor")


def git(*args):
    return subprocess.check_output(["git", *args], cwd=HERE.parents[1])


def editor_source(revision):
    return {name: git("rev-parse", f"{revision}:{name}").decode().strip() for name in TOOLS}


def check_protocol(matrix, package, release):
    kits = matrix["kits"]
    expected_kit = dict(compiler=package["compiler"], commit=package["commit"], version="xdl 1.0.0",
                        release=release, stdlib=BASE["stdlib"], trial=package["trial"])
    require(kits == dict(old=BASE, new=expected_kit), "wrong compiler or standard library")
    shared = matrix["observations"]
    phases = matrix["phases"]
    require(set(phases) == set(PHASES) and not matrix["preflight"], "missing actual upgrade")
    for detail in phases.values():
        require(not shared.keys() & detail.keys(), "ambiguous observations")
        require(detail["added"] == RC["migration"]["phases"]["fresh"]["added"], "lost bound pin")
    expected_peer = dict(verified=["gates", "map", "rtlil", "sv", "v"], rejected="E_STALE_MAP", restored=True)
    require(matrix["peers"] == dict(upgrade=expected_peer, rollback=expected_peer), "peer map recovery")
    records = {name: shared | details for name, details in phases.items()}
    require(compare(records, kits) == shared, "changed common report")
    reference = RC["migration"]["phases"]["fresh"]
    require(phases["baseline"]["bundle"] == reference["bundle"]
            and phases["fresh"]["bundle"] != reference["bundle"], "wrong bundle")
    require(len(shared["catalog"]) == 45 and fingerprint(shared["catalog"]) == reference["catalog"],
            "default signatures")
    expected = history()["observations"] | dict(project=reference["project"], catalog=shared["catalog"])
    require(shared == expected, "changed protocol, lock, extension, or diagnostics")


def review(result, build):
    package, programs = build["package"], build["programs"]
    require(set(programs) == {"default", "static", "orc"}
            and package["version"] == "1.0.0" and package["channel"] == "stable"
            and package["compiler"] == programs["static"] and len(set(programs.values())) == 3,
            "stable package identity")
    require(result["identity"] == dict(rc2=RC["identity"]["package"], stable=package["sha256"],
                                      programs=programs, examples=RC["identity"]["examples"]),
            "wrong delivery")
    check_protocol(result["migration"], package, build["release"])
    require(result["points"] == RC["points"], "different installed arithmetic or engine")
    expected = dict(active=RC["mask"]["fresh"], unused=RC["mask"]["unused"]["new"],
                    **{k: RC["mask"]["reverse"] for k in ("active_fault", "unused_fault")})
    require(result["locks"] == dict(old=expected, new=expected), "wrong mask dependency or recovery")
    editors = {}
    for name, kit in result["migration"]["kits"].items():
        editors[name] = dict(source=editor_source(kit["commit"]),
                             runs={key: dict(compiler=item["compiler"], cases=list(CASES))
                                   for key, item in result["migration"]["kits"].items()})
    require(result["editor"] == editors, "incomplete editor scenarios")
    return dict(commit=package["commit"], compiler=package["compiler"], phases=len(PHASES),
                signatures=len(result["migration"]["observations"]["catalog"]),
                checked_per_engine=sum(p["checked"] for p in result["points"].values()),
                lsp_cases=4 * len(CASES))
