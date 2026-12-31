"""Run public multi-file declaration sharing checks, without editing the examples."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report, save_report
from . import HERE, POINTS, stimuli
from .hardware import FORMATS, hardware
from .layout import (BAND, EDIT, REG, ROOTS, STAGE, TEMPLATES, change, digest,
                     prepare, regenerate, render, replace, same, shared)

OUTPUT = HERE / "results.json"


def fingerprint(value):
    return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def request(root, suite, params, *, inclusive=False):
    rows = list(stimuli(suite, params, inclusive=inclusive))
    path = root / "stim.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    req = dict(version=1, top="Top.xum" if suite == "pipe" else "Monitor.xum",
               params=params, library_roots=ROOTS[suite],
               emit=[*FORMATS, "signature", "netmap", "ir"], sim=path.name)
    return req, rows


def cold(compiler, root, req, ok=True):
    proc = subprocess.run([compiler, "--session-v1"], cwd=root, input=json.dumps(req) + "\n",
                          capture_output=True, timeout=30, text=True)
    same(proc.returncode, 0 if ok else 1, "clean process exit " + proc.stderr[:200])
    result = json.loads(proc.stdout)
    same(result["ok"], ok, "clean result")
    return result


def hot(process, req):
    process.stdin.write(json.dumps(req) + "\n")
    process.stdin.flush()
    return json.loads(process.stdout.readline())


def compare(compiler, process, auto, hand, suite, params, edit, *, replay):
    req, rows = request(auto, suite, params, inclusive=edit == "range")
    other, _ = request(hand, suite, params, inclusive=edit == "range")
    fresh = cold(compiler, auto, req)
    same(cold(compiler, hand, other), fresh, "handwritten vs generated")
    live = hot(process, req)
    same(live["ok"], True, "warm result")
    for key in ("artifacts", "trace"):
        same(live[key], fresh[key], "warm vs clean " + key)
    same(live["trace"][-1], dict(status="ok", engine="interpreter", samples=len(rows),
                                  checked=len(rows)), "interpreter coverage")
    for i, (row, sample) in enumerate(zip(rows, live["trace"]), 1):
        same((sample["sample"], sample["after"]), (i, row["expect"]), "interpreter")
        if "before" in row:
            same(sample["before"], row["before"], "before")
    same(sorted(live["rebuilt"] + live["reused"]), sorted(fresh["rebuilt"]), "dirty closure")
    same(fresh["reused"], [], "new process")
    warm = hot(process, req)
    same(warm["rebuilt"], [], "unchanged sources")
    same(sorted(warm["reused"]), sorted(fresh["rebuilt"]), "warm definitions")
    for key in ("artifacts", "trace"):
        same(warm[key], fresh[key], "unchanged " + key)
    art = live["artifacts"]
    result = dict(rebuilt=live["rebuilt"], reused=live["reused"], warm=warm["reused"],
                  trace=fingerprint(live["trace"]), artifacts={k: fingerprint(v) for k, v in art.items()})
    if suite == "pipe":
        expected = (["src_valid", "src_data", "dst_valid", "dst_data"] if edit == "link"
                    else ["src_data", "src_valid", "dst_data", "dst_valid"])
        for fmt in ("v", "sv"):
            header = art[fmt].split("module Top(")[1].split(");")[0]
            same(re.findall(r"\b(?:src|dst)_(?:valid|data)\b", header), expected, "port order")
        result["data_valid_order"] = expected
    if replay:
        # Handwritten, generated and warm artifacts are byte-identical, so
        # replay each of the four payloads only once for this point.
        result.update(hardware(auto, suite, params, rows, art))
    return result


def missed_update(compiler, hand, suite, params):
    if suite == "pipe":
        file, key, error = REG, "word", "E_TYPE"
    else:
        file, key, error = BAND, "range", "E_MISMATCH"
    replace(hand / file, *EDIT[key])
    req, rows = request(hand, suite, params, inclusive=key == "range")
    # Elaboration alone must distinguish layout drift. A missed change in
    # behavior is found only by an independent expectation.
    no_sim = {k: v for k, v in req.items() if k != "sim"}
    compile_only = cold(compiler, hand, no_sim, ok=suite == "monitor")
    diagnostic = cold(compiler, hand, req, ok=False)["diagnostic"]
    same(diagnostic["code"], error, "missed edit")
    result = dict(code=error, elaborates=compile_only["ok"], primary=diagnostic["primary"])
    if suite == "pipe":
        same(diagnostic["primary"]["file"], STAGE, "layout consumer")
    else:
        wrong = list(stimuli(suite, params, inclusive=True, missed=True))
        first = next(i for i, (a, b) in enumerate(zip(rows, wrong), 1) if a != b)
        if f"sample {first} " not in diagnostic["message"]:
            raise ValueError(diagnostic)
        result.update(first=first, differences=sum(a != b for a, b in zip(rows, wrong)))
        (hand / req["sim"]).write_text("".join(json.dumps(row) + "\n" for row in wrong))
        same(cold(compiler, hand, req)["trace"][-1]["checked"], len(wrong), "mixed behavior")
    replace(hand / file, *reversed(EDIT[key]))
    return result


def bad_declaration(compiler, auto, suite):
    if suite == "pipe":
        key, old, new = "choose", "enable ? fresh", "absent ? fresh"
    else:
        key, old, new = "range", "x<upper", "x<absent"
    path = auto / shared(key)
    replace(path, old, new)
    callers = [p for p, keys in TEMPLATES[suite].items() if key in keys]
    sites = []
    for name in callers:
        pair = [auto / name, auto / (name + ".json")]
        prior = list(map(digest, pair))
        include = name + ".in"
        line = next(i for i, text in enumerate((auto / include).read_text().splitlines(), 1)
                    if "#use demo." + key in text)
        site = f"{shared(key)}:1 from {include}:{line}"
        try:
            render(auto, suite, compiler, name)
        except ValueError as error:
            message = str(error)
            for text in ("E_COMPILER", "E_NAME", "absent", site):
                if text not in message:
                    raise ValueError(f"missing {text} in {message}") from error
        else:
            raise ValueError("invalid declaration published")
        same(list(map(digest, pair)), prior, "last good pair")
        sites.append(site)
    replace(path, new, old)
    for name in callers:
        render(auto, suite, compiler, name, check=True)
    return dict(code="E_NAME", sites=sites)


def audit(compiler, suite, params):
    with TemporaryDirectory() as work:
        auto, hand = Path(work) / "generated", Path(work) / "manual"
        prepare(auto, suite, True)
        prepare(hand, suite, False)
        maps = regenerate(auto, hand, suite, compiler)
        result = dict(params=params, maps=maps)
        edits = ("word", "link") if suite == "pipe" else ("range",)
        with subprocess.Popen([compiler, "--session-v1"], cwd=auto, text=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
            def run(name, replay=True):
                return compare(compiler, process, auto, hand, suite, params, name, replay=replay)

            base = result["base"] = run("base")
            for key in edits:
                stale, updated = change(auto, hand, suite, compiler, key)
                same([name for name in maps if maps[name] != updated[name]], stale, "map invalidation")
                result[key] = dict(stale=stale, maps=updated, **run(key))
                same(base["trace"] == result[key]["trace"], key != "range", "semantic change")
                stale_again, reverted = change(auto, hand, suite, compiler, key, restore=True)
                same((stale_again, reverted), (stale, maps), "reverted maps")
                restored = run("base", replay=False)
                for attr in ("trace", "artifacts"):
                    same(restored[attr], base[attr], "revert " + attr)
                result[key]["restore_rebuilt"] = restored["rebuilt"]
            result["partial"] = missed_update(compiler, hand, suite, params)
            result["bad"] = bad_declaration(compiler, auto, suite)
            last = run("base", replay=False)
            same(last["rebuilt"], [], "failed declaration must not dirty compiler inputs")
            same(last["artifacts"], base["artifacts"], "post-failure restore")
            process.stdin.close()
            same(process.wait(timeout=20), 0, "session exit")
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--save", type=new_report, metavar="NEW_FILE")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    result = {name: [audit(compiler, name, point) for point in points]
              for name, points in POINTS.items()}
    result["compiler"] = digest(compiler)
    for name, flag in (("iverilog", "-V"), ("yosys", "-V"), ("vvp", "-V")):
        version = subprocess.run([name, flag], capture_output=True, text=True, check=True)
        result[name] = (version.stdout or version.stderr).splitlines()[0]
    if args.save:
        save_report(args.save, json.dumps(result, sort_keys=True, ensure_ascii=False, indent=2) + "\n")
    else:
        same(result, json.loads(OUTPUT.read_text()), "archive")
    print("Compared 6 configurations, 15 states, 60 hardware replays and both edit recoveries.")


if __name__ == "__main__":
    main()
