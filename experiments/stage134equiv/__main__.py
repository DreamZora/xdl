"""Host-only acceptance: expose the requested native tools and original inputs to bwrap."""

import argparse
from collections import Counter, namedtuple
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from experiments.stage25.models import CASES

HERE = Path(__file__).parent
Frame = namedtuple("Frame", "inputs before after")
REORDERS = {
    "Adder": ("a +& b", "b +& a"),
    "Elastic": ("!full | ready_out", "ready_out | !full"),
    "AlarmPanel": ("raised = power, ack = ack_power", "ack = ack_power, raised = power"),
}


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def sandbox(root, compiler, yosys=None):
    prefix = ["bwrap", "--die-with-parent", "--unshare-all", "--clearenv", "--tmpfs", "/tmp"]
    tools = {"/xumi": compiler}
    if yosys:
        prefix += ["--proc", "/proc", "--dev", "/dev"]
        tools["/yosys"] = yosys
    libraries = {}
    for destination, binary in tools.items():
        binary = binary.resolve(strict=True)
        prefix += ["--ro-bind", binary, destination]
        deps = subprocess.run(["ldd", binary], capture_output=True, text=True)
        if deps.returncode and "not a dynamic executable" not in deps.stderr:
            raise ValueError(deps)
        for line in deps.stdout.splitlines():
            path = Path(line.split("=>")[-1].strip().split()[0])
            if not path.is_absolute():
                continue
            base = "/lib64" if path.name.startswith("ld-linux") else "/lib/x86_64-linux-gnu"
            mount = Path(base) / path.name
            resolved = path.resolve(strict=True)
            require(libraries.setdefault(mount, resolved) == resolved, (mount, path))
    for destination, library in libraries.items():
        prefix += ["--ro-bind", library, destination]
    prefix += ["--ro-bind", root, "/project", "--chdir", "/project", "/xumi", "verify"]

    def run(status, *args):
        result = subprocess.run([*prefix, *args], capture_output=True, timeout=45)
        codes = {"error": 2, "timeout": 4, "unknown": 5, "uncovered": 3,
                 "failed": 1, "counterexample": 1}
        require(result.returncode == codes.get(status, 0), (args, result))
        report = json.loads(result.stdout)
        require(report["status"] == status, (args, report))
        return report

    return run


def prepare(root):
    for name in ["examples/imports/alerts.xum", "examples/imports/alerts/lane.xum",
                 "examples/imports/alerts/detail/flags.xum"]:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(name, root / name)
    for name, case in CASES.items():
        source = Path(case.source)
        path = root / source
        path.parent.mkdir(parents=True, exist_ok=True)
        text = source.read_text()
        require(text.count(case.original) == 1, case.source)
        left, right = REORDERS[name]
        require(text.count(left) == 1, case.source)
        path.write_text(text)
        path.with_name("equivalent.xum").write_text(text.replace(left, right))
        mutant = text.replace(case.original, case.mutation)
        if name == "Elastic":
            require((HERE / "overwrite/Elastic.xum").read_text() == mutant, "unexpected fixture edit")
        path.with_name("bad design.xum").write_text(mutant)
        shutil.copyfile(f"experiments/stage25/{name}.v", root / f"{name}.v")
    for path in (HERE / "trials").glob("*.json"):
        shutil.copyfile(path, root / path.name)


def validate_witness(case, name, item):
    seq = item["replay"]["phase"] == "before"
    step = 4 if seq else 1
    inputs = item["inputs"]
    require(item["step"] == len(inputs) == step and item["replay"]["engine"] == "interpreter", item)
    oracle = list(case.reference(inputs))
    samples = item["replay"]["samples"]
    require(len(samples) == step - int(seq), item)
    previous = Frame(inputs[0], None, None) if seq else None
    for i, row in enumerate(samples, 1 + int(seq)):
        require(row["step"] == i and row["expected"] == oracle[i - 1][0 if seq else 1], row)
        actual = row["actual"]
        frame = Frame(inputs[i - 1], actual if seq else None, None if seq else actual)
        hit, ok = case.monitor(previous, frame)
        previous = frame
        if "trigger" in row:
            require(row["trigger"] == bool(hit) and (not hit or row["ok"] == bool(ok)), row)
        observed = {"activation": hit, "assertion": hit and not ok,
                    "equivalence": actual != row["expected"]}[name]
        require(bool(observed) == (i == step), (name, row))


def formal(root, run, local):
    counts = Counter()
    versions = set()
    for name, case in CASES.items():
        for logical in ([False, True] if name == "AlarmPanel" else [False]):
            source = Path(case.source)
            mutant = source.with_name("bad design.xum")
            equivalent = source.with_name("equivalent.xum")
            library = []
            if name == "AlarmPanel":
                if logical:
                    library = ["--library", f"platform.alerts={source.with_name('alerts.xum')}"]
                    binding = "import platform.alerts"
                else:
                    binding = 'import alerts from "alerts.xum"'
                # Cover both dependency forms without changing the checked-in example.
                for path in (source, mutant, equivalent):
                    header, body = (root / path).read_text().split("\n", 1)
                    require(header.startswith("import alerts"), header)
                    (root / path).write_text(binding + "\n" + body)
                if logical:
                    missing = run("error", source, "--spec", "AlarmPanel.v", "--yosys", "/yosys")
                    require("E_IMPORT" in missing["error"], missing)
            for target in ["sv", "v", "rtlil", "gates"]:
                for pair in [False, True]:
                    for bad in [False, True]:
                        actual = mutant if bad else equivalent if pair else source
                        mode = [source, "--equiv", actual] if pair else [actual, "--spec", f"{name}.v"]
                        success = "proved" if name == "Adder" else "bounded"
                        status = "counterexample" if bad else success
                        report = run(status, *mode, *library, "--target", target, "--yosys", "/yosys")
                        versions.add(report["solver"])
                        require((report["first"], report["last"]) == (
                            (1, 1) if name == "Adder" else (2, 8)), report)
                        checks = report["checks"]
                        expected = {"equivalence": status}
                        if not pair:
                            expected.update(assertion=status, activation="reached")
                        require({k: v["status"] for k, v in checks.items()} == expected, report)
                        for check, result in checks.items():
                            if "inputs" in result:
                                validate_witness(case, check, result)
                                counts["witnesses"] += 1
                        counts[status] += 1
                        if bad:
                            (root / "witness.json").write_text(json.dumps(report))
                            args = ["--report", "witness.json", *library]
                            failed = local("failed", "replay", mutant, *args)
                            require(failed["reproduced"] and
                                    failed["first"]["step"] == checks["equivalence"]["step"], failed)
                            repaired = local("sampled", "replay", source, *args)
                            require(not repaired["reproduced"] and repaired["first"] is None, repaired)
                            counts["recovered"] += 1
                            (root / "witness.json").unlink()
    return dict(counts, solvers=sorted(versions))


def controls(root, run, local):
    source = CASES["Adder"].source
    elastic = CASES["Elastic"].source
    args = [source, "--spec", "Adder.v", "--yosys", "/yosys"]
    for options, diagnostic in [
        (args[:3], "--yosys"), (args[:-1] + ["/missing"], "E_TOOL"),
        (args + ["-P", "W=7"], "interface mismatch"), (args + ["--depth", "1"], "depth")
    ]:
        require(diagnostic in run("error", *options)["error"], options)
    run("timeout", *args, "--timeout", "0.000001")
    report = run("uncovered", elastic, "--spec", "Elastic.v", "--yosys", "/yosys", "--depth", "2")
    require(report["checks"]["activation"]["status"] == "not_reached" and
            report["checks"]["equivalence"]["status"] == "bounded", report)
    invalid = (root / "Elastic.v").read_text().replace("xumi_ok = valid_out", "xumi_ok = clk")
    (root / "clock.v").write_text(invalid)
    clock = run("error", elastic, "--spec", "clock.v", "--yosys", "/yosys")
    require("clock used as data" in clock["error"], clock)
    text = (root / "Adder.v").read_text()
    for trigger, status in [("1'b0", "uncovered"), ("1'bx", "error")]:
        (root / "Adder.v").write_text(text.replace("xumi_trigger = cin;", f"xumi_trigger = {trigger};"))
        report = run(status, *args)
        if status == "error":
            require("undefined bit" in report["error"], report)
        else:
            require(report["checks"]["activation"]["status"] == "unreachable" and
                    report["checks"]["equivalence"]["status"] == "proved", report)
    (root / "Adder.v").write_text(text.replace("assign xumi_ok = ", "assign xumi_ok = 1'b0 && "))
    report = run("counterexample", *args)
    require(report["checks"]["equivalence"]["status"] == "proved" and
            report["checks"]["assertion"]["status"] == "counterexample", report)
    (root / "Adder.v").write_text(text)
    run("proved", *args)
    inputs = local("generated", "stimulus", elastic, "--seed", "2501", "--count", "8")["inputs"]
    require(inputs[0] == dict(rst=1, valid_in=0, ready_out=0, data_in=45), inputs)
    for design in ["Adder", "Elastic", "AlarmPanel"]:
        library = ["--library-root", "examples/imports"] if design == "AlarmPanel" else []
        local("sampled", "score", CASES[design].source, *library, "--trials", f"{design.lower()}.json")
    bad = local("failed", "score", "examples/elastic/bad design.xum", "--trials", "elastic.json")
    require(bad["first"]["difference"]["step"] == 3 and bad["first"]["assertion"]["step"] == 4, bad)
    table = json.loads((root / "adder.json").read_text())
    table["monitor"] = dict(when={}, check={"sum_out": "previous.after.sum_out"})
    (root / "missing.json").write_text(json.dumps(table))
    local("unknown", "score", source, "--trials", "missing.json")
    local("sampled", "score", source, "--trials", "adder.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--yosys", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        prepare(root)
        local = sandbox(root, args.compiler)
        run = sandbox(root, args.compiler, args.yosys)
        controls(root, run, local)
        print(json.dumps(formal(root, run, local), indent=2))
