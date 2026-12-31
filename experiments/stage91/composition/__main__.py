"""Run with python3 -m experiments.stage91.composition from the checkout."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from experiments.evidence_output import new_report, save_report
from . import HERE, expected, vectors
from .frozen import ENTRY, FIXTURE, MUTATIONS, REG, REJECTIONS, STAGE, TOP

OUTPUT = HERE / "results.json"
ROOTS = ["blocks", "storage"]
EMIT = ["netmap", "signature", "source-graph"]


def check(actual, wanted):
    if actual != wanted:
        raise ValueError(f"{str(actual)[:700]} != {str(wanted)[:700]}")


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def identities(programs):
    base = HERE.parents[1]
    ids = {
        "default": json.loads((base / "patch_matrix/results.json").read_text())["hashes"]["default"],
        "published": json.loads((base / "patch_release/build.json").read_text())["package"]["compiler"],
    }
    for name, exe in programs.items():
        check(hashlib.sha256(exe.read_bytes()).hexdigest(), ids[name])
        check(subprocess.check_output([exe, "--version"], text=True).strip(), "xdl 1.0.1")
    return ids


def location(loc):
    return f"{loc['file']}:{loc['line']}:{loc['column']}" if loc else None


def rejection(d, cwd, case, cli):
    loc = d["primary"]
    line = (cwd / loc["file"]).read_text().splitlines()[loc["line"] - 1]
    token = line[loc["column"] - 1:loc["end_column"] - 1]
    check((d["code"], loc["file"], loc["line"], token), REJECTIONS[case])
    check(cli.returncode, 1)
    check(cli.stdout, "")
    check(cli.stderr.startswith(f"{location(loc)}: {d['code']}: {d['message']}"), True)
    return dict(code=d["code"], primary=location(loc), secondary=location(d["secondary"]),
                token=token, instance=d["instance"], message=d["message"])


def verify_artifacts(art, cwd, n, w, wrong):
    graph = art["source-graph"]
    check([(edge["source"], edge["key"], edge["local"]) for edge in graph["bindings"]],
          [(TOP, "demo.pipe", "P"), (STAGE, "parts.regbank", "R")])
    check({f["path"]: f.get("owner") for f in graph["files"]},
          {TOP: None, "blocks/demo/pipe.xdl": None, STAGE: "blocks/demo/pipe.xdl",
           ENTRY: None, REG: ENTRY})
    for f in graph["files"]:
        check(f["sha256"], hashlib.sha256((cwd / f["path"]).read_bytes()).hexdigest())
    sig, net = art["signature"], art["netmap"]
    check({k: v["width"] for k, v in sig["inputs"].items()},
          dict(clk=1, rst=1, src_data=w, src_valid=1, dst_ready=1))
    check({k: v["width"] for k, v in sig["outputs"].items()},
          dict(dst_data=w, dst_valid=1, src_ready=1, mirror_data=w + 1))
    check(net["definitions"]["Top"]["interface_pins"], sig["interface_pins"])
    check({k: (v["role"], v["path"]) for k, v in sig["interface_pins"].items()},
          {f"{port}_{key}": (role, f"{port}.{key}")
           for port, role in [("src", "sink"), ("dst", "source")]
           for key in ("data", "valid", "ready")})
    paths = {"Top": "Top"}
    for name in ["mirror", *("u$gen$" + str(i) for i in range(n))]:
        width = w + (name == "mirror")
        paths[f"Top.{name}"] = "demo$pipe$$Stage$W$" + str(width)
        paths[f"Top.{name}.bank"] = "parts$regbank$$Register$W$" + str(width)
    check(net["paths"], paths)
    check(set(net["definitions"]), set(paths.values()))
    pins = net["definitions"]["Top"]["instances"]["mirror"]["pins"]
    check(pins["b_ready"]["references"], ["src_valid" if wrong else "dst_ready"])


def probe(exe, cwd, session, case, n=3, w=3):
    roots = {"reverse": ROOTS[::-1], "missing_root": ROOTS[:1],
             "collision": ROOTS + ["other"]}.get(case, ROOTS)
    if case == "zero":
        n = 0
    if case in MUTATIONS:
        file, old, new = MUTATIONS[case]
        src = (FIXTURE / file).read_text()
        check(old in src, True)
        (cwd / file).write_text(src.replace(old, new))
    stimulus = cwd / "stim.jsonl"
    stimulus.write_text("".join(json.dumps({"inputs": row}) + "\n" for row in vectors(w)))
    req = dict(version=1, top=TOP, library_roots=roots, params={"N": n, "W": w},
               emit=EMIT, sim=stimulus.name)
    session.stdin.write(json.dumps(req) + "\n")
    session.stdin.flush()
    response = json.loads(session.stdout.readline())
    args = [exe, TOP]
    for root in roots:
        args.extend(["--library-root", root])

    def once(*flags):
        # The standalone source graph reads headers only. V1 can combine emissions.
        params = [] if flags == ("--emit", "source-graph") else ["-P", f"N={n}", "-P", f"W={w}"]
        return subprocess.run([*args, *params, *flags], cwd=cwd, capture_output=True,
                              text=True, timeout=15)

    check(response["ok"], case not in REJECTIONS)
    if case in REJECTIONS:
        result = rejection(response["diagnostic"], cwd, case, once("--emit", "netmap"))
    else:
        art, trace = response["artifacts"], response["trace"]
        for kind in EMIT:
            run = once("--emit", kind)
            run.check_returncode()
            check(json.loads(run.stdout), art[kind])
        sim = once("--sim", stimulus.name)
        sim.check_returncode()
        check([json.loads(row) for row in sim.stdout.splitlines()], trace)
        wrong = case == "same_width_error"
        verify_artifacts(art, cwd, n, w, wrong)
        check(trace, list(expected(n, w, wrong)))
        result = dict(n=n, w=w, samples=trace[-1]["samples"], trace=digest(trace),
                      artifacts=digest(art), paths=len(art["netmap"]["paths"]),
                      definitions=len(art["netmap"]["definitions"]))
        if wrong:
            first = next((a, b) for a, b in zip(trace, expected(n, w)) if a != b)
            result["first_mismatch"] = dict(sample=first[0]["sample"], actual=first[0]["after"],
                                            expected=first[1]["after"])
    if case in MUTATIONS:
        (cwd / file).write_text(src)
    return result


def audit(exe):
    with tempfile.TemporaryDirectory() as tmp:
        cwd = Path(tmp)
        shutil.copytree(FIXTURE, cwd, dirs_exist_ok=True)
        shutil.copytree(cwd / "storage", cwd / "other")
        # Keep one public module in the temporary private-member variant.
        (cwd / ENTRY).with_name("Stub.xdl").write_text("module Stub(in x:bit,out y:bit){drive y=x}")
        cli = subprocess.run([exe, TOP, "--library-root", "blocks", "--library-root", "storage",
                              "-P", "N=3", "--emit", "source-graph"], cwd=cwd,
                             capture_output=True, text=True, timeout=15)
        check(cli.returncode, 1)
        check(cli.stderr.strip(), "--emit source-graph accepts only source files and -o")
        with subprocess.Popen([exe, "--session-v1"], cwd=cwd, text=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as session:
            positive = {case: probe(exe, cwd, session, case, n, w) for case, n, w in [
                ("base", 3, 3), ("reverse", 3, 3), ("single", 1, 1), ("wide", 4, 33),
                ("interface_name", 3, 3), ("same_width_error", 3, 3)]}
            check(positive["reverse"], positive["base"])
            check(positive["interface_name"]["trace"], positive["base"]["trace"])
            rejected = {}
            for case in REJECTIONS:
                rejected[case] = probe(exe, cwd, session, case)
                check(probe(exe, cwd, session, "restore"), positive["base"])
            session.stdin.close()
            check(session.wait(timeout=15), 1)  # The session includes rejected requests.
    return dict(positive=positive, rejected=rejected, restored=len(rejected),
                cli_source_graph_with_params=cli.stderr.strip())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--published", default="target/v101/revised/published-download/kit/xdl")
    parser.add_argument("--default", default="target/v101/revised/matrix/default/release/xdl")
    parser.add_argument("--save", type=new_report, metavar="NEW_FILE")
    args = parser.parse_args()
    programs = {k: Path(getattr(args, k)).resolve() for k in ("published", "default")}
    identities_by_build = identities(programs)
    result = audit(programs["published"])
    check(audit(programs["default"]), result)
    sources = {str(p.relative_to(FIXTURE)): hashlib.sha256(p.read_bytes()).hexdigest()
               for p in FIXTURE.rglob("*.xdl")}
    report = dict(compilers=identities_by_build, sources=sources, **result)
    if args.save:
        save_report(args.save, json.dumps(report, indent=2, sort_keys=True) + "\n")
    else:
        check(report, json.loads(OUTPUT.read_text()))
    print(f"Both builds agree: {len(result['positive'])} accepted (one miswire), "
          f"{len(result['rejected'])} rejected, {result['restored']} restored per build.")


if __name__ == "__main__":
    main()
