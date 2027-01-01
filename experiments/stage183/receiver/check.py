"""Host-side oracle for the independent batch receiver. No producer files in the SV sandbox."""
import argparse
import json
from pathlib import Path
from shutil import copyfile
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage78lang import require
from experiments.stage92.mask.clients import edit
from experiments.stage92.mask.replay import FORMATS
from experiments.stage133bind.sandbox import isolate
from experiments.stage170.downstream import run
from experiments.stage171.cases import Case
from experiments.stage171.receiver import reject, verify

HERE = Path(__file__).resolve().parent
SOURCES = ["peak_port.xum", "--lib", "peak_fold.xum"]
WIDTHS = (5, 8, 11)


def case(width):
    # Compute the result once per completed batch from the list of accepted amounts.
    msb, largest = 1 << (width - 1), (1 << width) - 1
    sequence = [
        (15, largest), (6, msb), (5, 3), (7, 3), (3, largest), (7, 1), (7, 0),
        (6, 2), (3, 4), (7, largest), (6, largest), (15, 2), (7, 4),
        (6, 3), (4, 7), (4, 7), (6, 7), (7, 6), (2, 0),
    ]
    batch, rows = [], []
    result = None
    for flags, amount in sequence:
        rst, valid, ready, last = map(int, f"{flags:04b}")
        row = dict(inputs=dict(rst=rst, valid=valid, ready=ready, last=last, amount=amount))
        if rows:
            row["before"] = rows[-1]["expect"]
        publish = 0
        if rst:
            batch.clear()
            result = 0
        elif valid and ready:
            batch.append(amount)
            if last:
                publish, result = 1, max(batch)
                batch.clear()
        row["expect"] = dict(q=result, pulse=publish)
        rows.append(row)
    require(not batch and sum(r["expect"]["pulse"] for r in rows) == 6, width)
    return Case(str(width), "peak_port", {"W": width},
                dict(clk=1, rst=1, valid=1, ready=1, last=1, amount=width),
                dict(q=width, pulse=1), rows, 2*width+1, notice=width == 11)


def request(cmd, *args, notice=False, code=0, error=None):
    proc = subprocess.run([*cmd, *args], capture_output=True, text=True, timeout=90)
    require(proc.returncode == code, (args, proc.returncode, proc.stderr, proc.stdout[-400:]))
    if error:
        require(not proc.stdout and error in proc.stderr, (args, proc.stderr))
    else:
        messages = proc.stderr.splitlines()
        require(len(messages) == int(notice) and all("N_UNVERIFIED_PARAMS" in m for m in messages),
                (args, messages))
    return proc.stdout


def native(folder, cmd, engine, c, *, fault=False):
    args = [*SOURCES, "-P", "W=" + c.name, "--engine", engine, "--sim", "pins.jsonl"]
    pins = folder / "pins.jsonl"
    if not fault:
        pins.write_text("".join(json.dumps(r) + "\n" for r in c.rows))
        trace = list(map(json.loads, request(cmd, *args, notice=c.notice).splitlines()))
        require(trace.pop() == dict(engine=engine, status="ok", samples=19, checked=19), c.name)
        for n, (record, row) in enumerate(zip(trace, c.rows, strict=True), 1):
            require(record == dict(sample=n, before=row.get("before"), after=row["expect"]),
                    (c.name, n, record))
    for count in ([19] if fault else [2, 19]):
        pins.write_text("".join(json.dumps({"inputs": r["inputs"]}) + "\n" for r in c.rows[:count]))
        report = json.loads(request(cmd, *args, "--verify", notice=c.notice, code=int(fault)))
        require(report["engine"] == engine and report["rows"] == count, report)
        rule, = report["rules"]
        expected = "failed" if fault else "untriggered" if count == 2 else "bounded_pass"
        require(rule["name"] == "transfer" and rule["status"] == expected
                and rule["triggered"] == rule["checked"] == (0 if count == 2 else 15)
                and rule["unknown"] == 0 and rule["failures"] == int(fault), rule)
        if fault:
            first = report["first"]
            require((first["row"], first["phase"]) == (4, "before"), first)


def export(folder, cmd, name, c=None):
    params = ["-P", "W=" + c.name] if c else ["--parametric"]
    args = ["export", *SOURCES, "--format", "sv", "--require", "transfer", "--out", name, *params]
    notice = c.notice if c else False
    manifest = json.loads(request(cmd, *args, notice=notice))
    require(json.loads(request(cmd, *args, "--check", notice=notice)) == manifest, name)
    check = manifest["verification"]
    bundle = folder / name
    require(manifest["mode"] == ("fixed" if c else "parametric")
            and manifest["top"] == "peak_port" and manifest["compile_order"] == ["design.sv"]
            and check["required"] == ["transfer"] and check["execution"] == "not_run"
            and check["file"] == ("checks.v" if c else "checks.sv"), manifest)
    rule, = check["rules"]
    require(rule["module"] == "XumiCheck_transfer" and rule["status"] == "exported"
            and rule["phase"] == "before", rule)
    return bundle


def receive(work, bundle, widths, *, fault=False):
    # The producer is inaccessible. One symbolic delivery feeds three live instances.
    work.mkdir()
    symbolic = len(widths) > 1
    flags = ["-DPARAMETRIC"] if symbolic else [f"-DWIDTH={widths[0]}"]
    checks = "checks.sv" if symbolic else "checks.v"
    for source in ("design.sv", checks):
        copyfile(bundle / source, work / source)
    for source in ("peak_sink.sv", "peak_tb.sv"):
        copyfile(HERE / source, work / source)
    for short in ([False] if fault else [True, False]):
        run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", "-DXUMI_CHECK", *flags,
            *(["-DSHORT"] if short else []), "design.sv", checks, "peak_sink.sv", "peak_tb.sv")
        log = run(work, "vvp", "sim", fail=fault).splitlines()
        if fault:
            require(any("batch peak or transfer checker failed" in line for line in log), log)
        else:
            require(("UNTRIGGERED" if short else "PASS") in log, log)
        observations = sorted(line for line in log if line.startswith("OBSERVED "))
        require(observations == sorted(f"OBSERVED {w} {3 if short else 37}" for w in widths), log)
        for width in widths:
            diff = [line for line in log if line.startswith(f"DIFF {width} ")]
            if fault:
                require(diff and diff[0] == f"DIFF {width} 3 after 1 {1 << (width - 1)}", diff)
            else:
                require(not diff, diff)
            rules = [line for line in log if line.startswith(f"RULE {width} ")]
            for n in range(1, 3 if short else 20):
                bits = "000" if n in (1, 2, 12, 13) else "111" if fault and n == 4 else "110"
                require(rules[n-1] == f"RULE {width} {n} {bits}", (width, n, rules))
            require(len(rules) == (2 if short else 19), rules)


def check(compiler: Path, work: Path, engine="interpreter"):
    producer = work / "producer"
    producer.mkdir(parents=True)
    for source in (SOURCES[0], SOURCES[2]):
        copyfile(HERE / source, producer / source)
    cmd = [*isolate(compiler, producer), "/xumi"]
    top = producer / SOURCES[0]
    original = top.read_text()
    request(cmd, *SOURCES, "-P", "W=0", "--emit", "sv", code=1, error="E_PARAM")
    request(cmd, "export", *SOURCES, "--format", "sv", "--parametric", "--require", "absent",
            "--out", "missing", code=1, error="E_EXPORT_RULE")
    require(not (producer / "missing").exists(), "published an incomplete kit")
    top.write_text(edit(original, "peak_fold[W = W]", "peak_fold[W = W - 1]"))
    request(cmd, *SOURCES, "--emit", "sv", code=1, error="E_TYPE")
    top.write_text(edit(original, "let received = valid & ready", "let received = valid"))
    native(producer, cmd, engine, case(8), fault=True)
    receive(work / "blocked", export(producer, cmd, "bad"), WIDTHS, fault=True)
    top.write_text(original)
    symbolic = export(producer, cmd, "symbolic")
    receive(work / "combined", symbolic, WIDTHS)
    sv = (symbolic / "design.sv").read_text()
    rejected = reject(work / "invalid", sv, "peak_port", {"W": 0})
    costs = {}
    for width in WIDTHS:
        c = case(width)
        native(producer, cmd, engine, c)
        fixed = export(producer, cmd, f"fixed_{width}", c)
        receive(work / f"single_{width}", fixed, [width])
        concrete = {}
        for fmt in FORMATS:
            rtl = request(cmd, *SOURCES, "-P", f"W={width}", "--emit", fmt, notice=c.notice)
            if fmt == "sv":
                require((fixed / "design.sv").read_text() == rtl, "changed fixed RTL")
            concrete[fmt] = verify(work / f"{fmt}_{width}", c, rtl, fmt)
        concrete["symbolic"] = verify(work / f"param_{width}", c, sv, symbolic=True)
        costs[c.name] = concrete
    return dict(checked_before=15, untriggered_prefix=2, samples=19, groups=6,
                bad_after=3, bad_before=4, rejected_zero=rejected, hardware=costs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--engine", choices=["interpreter", "orc"], default="interpreter")
    args = parser.parse_args()
    with TemporaryDirectory() as path:
        print(json.dumps(check(args.compiler, Path(path), args.engine), indent=2))
