"""Host-only acceptance. No repository, Python or implicit tool search in the sandbox."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from ..stage118.cases.oracle import optics, tickets

CASES = Path("experiments/stage118/cases")
TARGETS = ("sv", "v", "rtlil", "gates")
DELAY = "--past code pixel --cycles 2 --trigger good --cancel clear"
ORDER = "--ordered issue_id retire_id --accept accepted --deliver retired --within 3 --cancel clear"
HOLD = "--stable offered grant retire_id --cancel clear"
RESPONSE = "--response closed --trigger trip --within 2 --enable run"


def require(condition, why):
    if not condition:
        raise ValueError(why)


def sandbox(root, xumi, solver=None, external=None):
    files = {"/xumi": xumi}
    if solver:
        files["/usr/bin/yosys"] = solver
    if external:
        iv, vvp = external
        files.update({"/usr/bin/iverilog": iv, "/usr/bin/vvp": vvp,
                      "/bin/sh": Path("/bin/sh")})
        ivl = iv.resolve().parent.parent / "lib/x86_64-linux-gnu/ivl"
        for name in ("ivl", "ivlpp", "vvp.conf", "vvp.tgt", "system.vpi", "v2005_math.vpi",
                     "v2009.vpi", "va_math.vpi", "vhdl_sys.vpi", "vhdl_textio.vpi"):
            files["/usr/lib/x86_64-linux-gnu/ivl/" + name] = ivl / name
    for path in list(files.values()):
        if path.suffix == ".conf":
            continue
        result = subprocess.run(["ldd", path], capture_output=True, text=True)
        for line in result.stdout.splitlines():
            lib = line.split("=>")[-1].strip().split(" ")[0]
            if lib.startswith("/"):
                files[lib] = Path(lib)
    prefix = ["bwrap", "--die-with-parent", "--unshare-all", "--clearenv",
              "--tmpfs", "/tmp", "--proc", "/proc", "--dev", "/dev"]
    for dest, src in files.items():
        prefix += ["--ro-bind", src.resolve(strict=True), dest]
    prefix += ["--ro-bind", root, "/design", "--bind", root / "prefixes", "/prefixes",
               "--chdir", "/design", "/xumi"]

    def run(*args, codes=(0,), data=""):
        proc = subprocess.run([*prefix, *args], input=data, capture_output=True,
                              text=True, timeout=75)
        require(proc.returncode in codes and not proc.stderr,
                (args, proc.returncode, proc.stdout[:800], proc.stderr[:400]))
        return proc.stdout

    return run


def lines(inputs):
    return "".join(json.dumps({"inputs": row}) + "\n" for row in inputs)


def prop(run, design, rule, args, status, data=""):
    code = {"counterexample": 1, "error": 2, "not_triggered": 3, "pending": 3,
            "unobserved": 3, "unknown": 5}
    codes = tuple(code.get(name, 0) for name in status.split())
    result = json.loads(run("properties", design + ".xum", *rule.split(), *args,
                            data=data, codes=codes))
    require(result["status"] in status.split(), (design, rule, status, result))
    return result


def check(root, args):
    (root / "prefixes").mkdir()
    for path in [CASES / "pixel_delay.xum", CASES / "dispatch.xum",
                 Path("experiments/stage109/guard.xum"), Path("examples/storage/async_fifo.xum"),
                 Path("experiments/stage118/probes/panel.xum"), Path("experiments/stage118/probes/holder.xum"),
                 Path("experiments/stage118/probes/stimulus.jsonl")]:
        shutil.copyfile(path, root / path.name)
    for original, mutant, search, replacement in [
            ("pixel_delay", "skip", "0 : captured", "0 : code"),
            ("dispatch", "noisy", "live ? front", "live ? (grant ? front : issue_id)"),
            ("dispatch", "swapped", "rp ? right", "(rp ^ (count == 2)) ? right"),
            ("dispatch", "lost", "count -% 1", "0")]:
        text = (root / (original + ".xum")).read_text()
        require(text.count(search) == 1, search)
        (root / (mutant + ".xum")).write_text(text.replace(search, replacement))
    light, route = list(optics()), list(tickets())
    (root / "pixel.jsonl").write_text(lines(light))
    (root / "job.jsonl").write_text(lines(route))
    old = json.loads((CASES / "results.json").read_text())
    native = sandbox(root, args.xumi)
    dut = ("pixel_delay.xum", "dispatch.xum")
    before = {(src, fmt): native(src, "--emit", fmt) for src in dut for fmt in TARGETS}
    engines = ["interpreter", "orc"] if args.orc else ["interpreter"]
    for engine in engines:
        for design, key, rule in [("pixel_delay", "delay", DELAY),
                                  ("pixel_delay", "mark", "--past good valid --cycles 2 --cancel clear"),
                                  ("dispatch", "order", ORDER), ("dispatch", "hold", HOLD),
                                  ("dispatch", "refill", "--cover accepted retired")]:
            stimulus = "job.jsonl" if design == "dispatch" else "pixel.jsonl"
            result = prop(native, design, rule, ["--engine", engine, "--sim", stimulus],
                          old[key]["status"])
            require(result == dict(old[key], engine=engine), (key, result))
        for mutant, rule in [("skip", DELAY), ("noisy", HOLD), ("swapped", ORDER), ("lost", ORDER)]:
            data = lines(light[:6] if mutant == "skip" else route[:6])
            report = prop(native, mutant, rule, ["--sim", "-", "--engine", engine],
                          "counterexample", data)
            require(report["first"] == old["first"][mutant], (mutant, report["first"]))
            require(report["inputs"] == (light if mutant == "skip" else route)[:report["first"]["sample"]],
                    "wrong witness prefix")
        result = prop(native, "lost", "--response retired --trigger accepted --within 3",
                      ["--sim", "-", "--engine", engine], "sampled", lines(route[:6]))
        require(result == dict(old["deadline_only"], engine=engine), result)
    stream = []
    for i in range(24):
        for src, dst in [(0, 1), (1, int(6 <= i <= 8))]:
            stream.append(dict(clk_src=src, clk_dst=dst, rst_n=int(i not in (0, 15)),
                               valid_in=int(i in (5, 6, 14, 20)), data_in=2*i, ready_out=1))
    crossing = "--ordered data_in data_out --accept valid_in ready_in --deliver valid_out ready_out"
    clocks = ["--domain", "src", "--deliver-domain", "dst", "--events", "-"]
    capture = [*clocks, "--capture", "/prefixes/late.jsonl"]
    failure = prop(native, "async_fifo", crossing+" --within 2", capture, "counterexample", lines(stream))
    prop(native, "async_fifo", crossing+" --within 2", capture, "error", lines(stream))
    replay = prop(native, "async_fifo", crossing+" --within 2", [*clocks[:-1], "/prefixes/late.jsonl"],
                  "counterexample")
    require(replay["first"] == failure["first"] and replay["events"] == 22, replay)
    require(failure["first"]["sample"] == 22 and failure["first"]["expected"] == 10, failure)
    good = prop(native, "async_fifo", crossing+" --within 4", clocks, "sampled", lines(stream))
    require([good[key] for key in ("accepted", "delivered", "cancelled", "pending")] == [4, 3, 1, []], good)
    panel = ["--sim", "stimulus.jsonl", "--lib", "holder.xum"]
    probes = "--probe panel.buf.always --probe panel.peer.always --probe panel.buf.large"
    tools = ["--iverilog", "/usr/bin/iverilog", "--vvp", "/usr/bin/vvp"]
    prop(native, "panel", probes, panel + tools, "error")
    external = sandbox(root, args.xumi, external=(args.iverilog, args.vvp))
    result = prop(external, "panel", probes, panel + tools, "observed")["probes"]
    require(result["engine"] == "iverilog", result)
    for engine in engines:
        observed = prop(native, "panel", probes, panel + ["--engine", engine], "observed")["probes"]
        require(observed == dict(result, engine=engine), observed)
    keys = ["panel.buf.always", "panel.buf.large", "panel.peer.always"]
    actual = [[row["after"][key] for key in keys] for row in result["samples"]]
    require(actual == [[0, 0, 0], [4, 0, 0], [4, 0, 5], [12, 1, 5],
                       [12, 1, 5], [0, 0, 0], [0, 0, 10]], actual)
    solver = sandbox(root, args.xumi, solver=args.yosys)
    formal = ["--yosys", "/usr/bin/yosys", "--formal"]
    prop(native, "guard", RESPONSE, [*formal, "sv"], "error")
    prop(solver, "guard", RESPONSE, [*formal, "sv", "--depth", "2"], "unobserved")
    prop(solver, "guard", RESPONSE, [*formal, "sv"], "proved")
    for target in TARGETS:
        command = [*formal, target]
        for good, bad, rule, expected in [("pixel_delay","skip",DELAY,"proved"),
                                           ("dispatch","noisy",HOLD,"bounded")]:
            prop(solver, good, rule, command, expected)
            prefix = f"/prefixes/{bad}-{target}.jsonl"
            fail = prop(solver, bad, rule, [*command, "--capture", prefix], "counterexample")
            require(fail["replay"]["first"]["sample"] == len(fail["inputs"]), fail)
            reproduced = prop(native, bad, rule, ["--sim", prefix], "counterexample")
            require(reproduced["first"] == fail["replay"]["first"], reproduced)
            prop(native, good, rule, ["--sim", prefix], "sampled pending unobserved")
        prop(solver, "dispatch", "--assert retire_id --equals 0 --trigger clear", command, "proved")
        fail = prop(solver, "dispatch", "--assert retired --trigger accepted", command, "counterexample")
        require(fail["replay"]["first"]["actual"] == 0, fail)
    for (src, fmt), value in before.items():
        require(native(src, "--emit", fmt) == value, (src, fmt))
    print(json.dumps(dict(engines=engines, samples=[len(light),len(route)], events=len(stream),
                          oracle_faults=4, icarus_samples=len(actual), formal_targets=TARGETS,
                          replayed_witnesses=3*len(TARGETS))))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("xumi", type=Path)
    parser.add_argument("--orc", action="store_true")
    for tool in ("yosys", "iverilog", "vvp"):
        parser.add_argument("--"+tool, type=Path, required=True)
    with TemporaryDirectory(prefix="xumi properties ") as tmp:
        check(Path(tmp), parser.parse_args())
