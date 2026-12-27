"""Read actual supervised runs and check the evidence without executing simulation."""
import json
from pathlib import Path
import re

from ..vvp_review.freeze import require
from ..vvp_review.report import SAVED, check as check_baseline
from .build import ARCHIVE, ORDINARY, SCHEDULE, VARIANTS, digest
from .replay import STACK, baseline

HERE = Path(__file__).parent
CASES = {"full": ["-v", "sim"], "first_bit": ["sim"],
         "four": ["sim"], "swapped": ["sim", "+swap"]}
STATES = "01xzxx0z"
MUTATION = "180570e3cafa1aa15c0bd9f5e90d07601bca984e7f740d75a18ce92735a27836"
FIRST_BIT = "sample 1 after d_rlast: expected 1, got 0"


def full_output(text):
    if re.findall(r"^(?:PASS|FAIL).*", text, re.M) != ["PASS 10746"]:
        raise ValueError("missing or incorrect VVP end marker")
    counts = {"marker": "PASS 10746"}
    for label in ("time steps", "thread schedule events", "assign events", "other events"):
        matches = re.findall(rf"^ +(\d+) {label}(?: \(pool=(\d+)\))?$", text, re.M)
        if len(matches) != 1:
            raise ValueError(f"missing or repeated count for {label}")
        counts[label] = int(matches[0][0])
        if label == "other events":
            counts["generic_pool"] = int(matches[0][1])
    return counts


def first_bit(text, trace):
    """The first low bit belongs to post-edge d_rlast, not to the inputs."""
    fields = text.split()
    require(fields[:3], ["FAIL", "1", "after"], "first mismatch")
    require(len(fields), 5, "mismatch field count")
    with trace.open() as stream:
        first = int(stream.readline(), 16)
    value = first & ((1 << 1694)-1)
    require(fields[3:], [f"{value ^ 1:01694b}", f"{value:01694b}"], "d_rlast mutation")
    return FIRST_BIT


def collect(work, folder):
    build = json.loads((work/"build.json").read_bytes())
    frozen = baseline(folder)
    require((folder/"tb.v").read_text().count(", d_rlast};"), 1, "last observed port")
    evidence = dict(build=build, frozen=frozen, four_sha256=digest(work/"short/four.v"), runs={})
    for variant in VARIANTS:
        binary = work/variant
        require(digest(binary), build["variants"][variant]["executable"], variant)
        records = evidence["runs"][variant] = {}
        for case, argv in CASES.items():
            location, = (work/case/variant).glob("attempt-*")
            request = json.loads((location/"request.json").read_bytes())
            result = json.loads((location/"result.json").read_bytes())
            require(request["argv"], [str(binary), *argv], "runtime argument order")
            require(request["executables"], {str(binary): digest(binary)}, "executable identity")
            require(request["inputs"], {k: digest(location/"inputs"/k) for k in request["inputs"]},
                    "actual inputs")
            stdout = (location/"stdout").read_text()
            stderr = (location/"stderr").read_text()
            if case == "full":
                observed = full_output(stdout)
                require(stderr.splitlines(), [" ... Linking", " ... Removing symbol tables",
                                              " ... Compiletf functions"], "verbose status")
            else:
                require(stderr, "", "unexpected diagnostics")
                observed = first_bit(stdout, folder/"trace.hex") if case == "first_bit" else stdout.splitlines()
            records[case] = dict(inputs=request["inputs"], process=result, argv=argv,
                                 vpi={Path(path).name: h for path, h in request["dependencies"].items()},
                                 observed=observed)
    return evidence


def check(record):
    reference = json.loads(SAVED.read_bytes())
    check_baseline(reference)
    frozen = record["frozen"]
    expected = reference["frozen"]
    expected["files"]["sim"] = frozen["files"]["sim"]
    require(frozen, expected, "replay manifest")
    require(record["four_sha256"], digest(HERE/"four.v"), "four-state fixture")
    build = record["build"]
    require(build["source"], ARCHIVE, "source release")
    require(build["flags"], "-O2 -g0", "compiler flags")
    require(record["runs"].keys(), set(VARIANTS), "runtime pair")
    variants = build["variants"]
    for key in ("object", "executable"):
        if variants["control"][key] == variants["ordinary"][key]:
            raise ValueError(f"no change to {key}")
    for name in VARIANTS:
        stock = name == "control"
        variant = variants[name]
        require(variant["schedule"], SCHEDULE if stock else ORDINARY, "scheduler source")
        require(variant["pool_symbol"], stock, "generic pool linkage")
        require(variant["version"], frozen["tools"]["vvp"], "runtime version")
        runs = record["runs"][name]
        require(runs.keys(), CASES.keys(), "case list")
        for case, run in runs.items():
            require(run["argv"], CASES[case], "arguments")
            require(run["vpi"], reference["vpi"], "VPI identity")
            status = run["process"]
            require(status["stack_bytes"][0], STACK, "inherited stack limit")
            require((status["status"], status["returncode"], status["signal"], status["timeout"],
                     status["orphan_pids"], status["diagnostic"], status["cancelled"],
                     status["dependency_errors"]), ("ok", 0, None, False, [], None, None, []),
                    "process completion")
            require(run["inputs"], record["runs"]["control"][case]["inputs"], "paired inputs")
        require(runs["full"]["inputs"], {f: frozen["files"][f] for f in ("sim", "trace.hex")},
                "frozen program")
        sampled = runs["full"]["process"]["resources"]
        require(sampled["stack_soft_bytes"], [STACK], "measured stack")
        if sampled["samples"] <= 0:
            raise ValueError("missing process measurement")
        counts = runs["full"]["observed"]
        require(counts["marker"], f"PASS {frozen['samples']}", "complete replay")
        if counts["other events"] <= 0 or (counts["generic_pool"] > 0) != stock:
            raise ValueError("generic event coverage or pool disagreement")
        for key in ("time steps", "thread schedule events", "assign events", "other events"):
            require(counts[key], record["runs"]["control"]["full"]["observed"][key], key)
        bad = runs["first_bit"]
        require(bad["inputs"]["sim"], frozen["files"]["sim"], "same executable on counterexample")
        require(bad["inputs"]["trace.hex"], MUTATION, "first bit mutation")
        require(bad["observed"], FIRST_BIT, "first wrong bit")
        require(runs["four"]["inputs"], runs["swapped"]["inputs"], "short program")
        require(runs["four"]["observed"], [f"{x} {x}" for x in STATES], "resolved and captured bus")
        swap = {"x": "z", "z": "x"}
        require(runs["swapped"]["observed"], [f"{x} {swap.get(x, x)}" for x in STATES],
                "corrupt X/Z report")
