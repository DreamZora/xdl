"""Retain both failing 88e controls and all successful 88f replies."""
import argparse
from pathlib import Path
import re

from ..stage72 import encode
from ..stage74 import digest
from ..stage74.report import require
from ..stage82delivery import read
from ..stage88release.prepare import save
from . import HERE
from .build import baseline, source
from .extra import validate

TEST_SOURCE = {
    "A": "c456e6284ece9a5a0243240a3911cb00909b4413b07589e209d30aa8099f54c2",
    "B": "5cfa844b2900d1c7ca2df625d7d130b66d28e002fd96d3a7f2b56a3d77be6ff8",
}
MODE = "guard_direct_rejects_simulation_even_for_an_otherwise_valid_map"
DRIFT = "rtlil::guard_injected::guard_generator_schema_fails_closed_and_recovers"


def evidence(root):
    def log(label):
        data = (root / (label + ".log")).read_text()
        return data.replace(str(root), "<workspace>")

    cases = {}
    for role in "AB":
        tree = root / ("test-" + role)
        cases[role] = dict(source=source(tree), api=digest(tree / "tests/guard_api.rs"),
                           generator=digest(tree / "src/rtlil/guard_injected.rs"),
                           output=log(role + "-guard"))
    return dict(cases=cases, fmt=log("B-fmt"), lint=log("B-lint"), all=log("B-all"))


def counts(text):
    return re.findall(r"^test result: (ok|FAILED)\. (\d+) passed; (\d+) failed; (\d+) ignored;",
                      text, re.M)


def check_tests(records):
    require(set(records["cases"]) == {"A", "B"}, "missing test tree")
    for role, case in records["cases"].items():
        require(case["source"] == TEST_SOURCE[role] and case["api"] == digest(HERE / "guard_api.rs")
                and case["generator"] == digest(HERE / "guard_injected.rs"), "wrong test code")
        text = case["output"]
        labels = re.findall(r"^test (\S+) \.\.\. ", text, re.M)
        require(labels == [DRIFT, "guard_direct_and_borrowed_maps_match_and_recover", MODE,
                           "guard_two_dialects_observe_simulation_mode"], "missing guard test")
        outcomes = counts(text)
        report = re.findall("GUARD panics=(\\d+) rejected=(\\d+) recovered=(\\d+)", text)
        if role == "A":
            require(report == [("32", "0", "32")]
                    and outcomes == [("FAILED", "0", "1", "0"), ("FAILED", "2", "1", "0")]
                    and text.count("generated trace row must match its schema") == 32
                    and "called `Result::unwrap_err()` on an `Ok` value: ()" in text
                    and f"thread '{MODE}'" in text, "original failure not reproduced")
        else:
            require(report == [("0", "32", "32")] and "panicked" not in text
                    and outcomes == [("ok", "1", "0", "0"), ("ok", "3", "0", "0")],
                    "guard failed or did not recover")
    results = counts(records["all"])
    require(all(ok == "ok" and not int(bad) for ok, _, bad, _ in results), "regression")
    totals = [sum(int(r[i]) for r in results) for i in (1, 3)]
    require(totals == [492, 10] and f"test {DRIFT} ... ok" in records["all"]
            and f"test {MODE} ... ok" in records["all"], "missing regression coverage")
    require(not records["fmt"] and "Finished `dev` profile" in records["lint"]
            and "error:" not in records["lint"], "format or clippy")
    return totals


def inspect(root, capture=False):
    logs = root / "rust.json.gz"
    if capture:
        data = evidence(root)
        check_tests(data)
        save(logs, data)
    totals = check_tests(read(logs))
    require(encode(read(root / "controls.json.gz")) == encode(baseline()), "changed CLI controls")
    validate(read(root / "extra.json.gz"))
    return dict(before_panics=32, after_rejected=32, after_recovered=32, tests=totals[0],
                ignored=totals[1], rows=91, matrix=167)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path, nargs="?", default=HERE / "results")
    cli.add_argument("--capture", action="store_true")
    args = cli.parse_args()
    print(inspect(args.root.resolve(), args.capture))
