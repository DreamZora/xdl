"""Run independent name controls against an explicit second release candidate."""
import argparse
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ..evidence import read_bytes, read_json
from ..evidence_output import new_report, save_report
from ..round2.names import parse, propose
from ..round2.names.runner import CASES, conflict, load
from ..stage82patch.check import FILES
from . import HERE, check, digest, hint, inspect, preview, sites
from .compare import compare
from . import context

HOLDOUT = "6f677a156959c8fc9eab61a7f21861a76560d803e447fc33db7dcde2b0f7e91f"
HISTORY = {
    "first": "75931dd75d441c44789eebe7b3fd6dbfbb5aaade1592c72ee6d332d8465aea99",
    "renamed": "5b050c298a8b5dad2965f53c9e93cca7f190c143534898d06a7bd4ad19e09a9e",
    "initial": "d777b9eef5cc4d562ee515475534eb44d8acc3cbd120f65e3185dccd92fa9bc8",
    "modified": "832d8618ec7d08a54aa5ab5ed6faf2cd3240899dd28bcb7e0d48a6dd0e3bad7c",
}


def declarations(exe):
    cases = {}
    for key, (old, word, row, start, count) in CASES.items():
        text = load(key)
        top = Path(key).name+".xum"
        libs = {"CordicShift.xum": load("dsp/CordicShift")} if key == "dsp/Cordic" else {}
        bad = conflict(text, old, word)
        raw = hint(exe, top, {top: bad, **libs})
        diag = raw["first"]
        check(diag["code"] == "E_NAME" and diag["primary"] == dict(
            line=row, column=start, end_column=start+len(word), file=top), key)
        check("review" not in raw and "unverified" not in raw, "unexpected linkage")
        plan = propose(bad, word, libs=libs.values(), isolated=key == "conv/Quant")
        check(len(plan.spans) == count and f"Try '{plan.suggested}'" in diag["message"], key)
        check(("check callers" in diag["message"]) == (key == "conv/Quant"), key)
        context = "parsed"
        try:
            parse(bad, "context", libs.values())
        except ValueError as exc:
            check(word == "from" and str(exc).startswith(f"{row}:{start}: E_NAME:"), exc)
            context = "E_NAME"
        check((context == "E_NAME") == (word == "from"), "context changed")
        variants = {old: {top: text, **libs}, plan.suggested: {top: plan.repaired, **libs}}
        cases[key] = dict(first=diag, sites=count, context=context, reduced="parsed",
                          hardware=compare(exe, top, plan.module, old, variants))
    return cases


def channels(exe):
    cases = {}
    for name in ("event", "async_fifo"):
        text = load("storage/"+name)
        top = name+".xum"
        current = parse(text)
        for policy in ("context", "reduced"):
            other = parse(text, policy)
            check(other.syntax == current.syntax and asdict(other.design) == asdict(current.design), name)
        raw = inspect(exe, top, {top: text}, ["ir", "netmap"])
        check(raw["ok"], "original channel")
        ir = raw["artifacts"]["ir"]
        for channel, spec in current.design.channels.items():
            for field, kind, domain in spec.outputs():
                signal = ir["signals"][f"{channel}${field}"]
                ty = "bit" if kind == "bit" else f"uint[{kind}]"
                check((signal["domain"], signal["type"]) == (domain, ty), name)
        mixed = text.replace("send link(valid_in", "let send = valid_in\n        send link(send")
        trial = propose(mixed, "send")
        check(len(trial.spans) == 2 and "send link(send_data" in trial.repaired, "changed statement")
        for policy in ("context", "reduced"):
            check(parse(mixed, policy).design.channels["link"].offer.value == "send", "wrong operand")
        actual = hint(exe, top, {top: mixed})
        check("Try 'send_data'" in actual["first"]["message"] and "review" not in actual, name)
        fixed = inspect(exe, top, {top: trial.repaired}, ["ir"])
        refs = [n["at"] for n in fixed["artifacts"]["ir"]["nodes"] if n.get("signal") == "send_data"]
        check(refs == [dict(line=12, column=19, end_column=28)], name)
        ambiguous = text.replace("link", "send")
        check("send send(" in ambiguous and "send" in parse(ambiguous, "reduced").design.channels, name)
        try:
            parse(ambiguous, "context")
        except ValueError as e:
            check(str(e).startswith("8:13: E_NAME:"), e)
        else:
            raise ValueError("unexpected channel name")
        error = hint(exe, top, {top: ambiguous})["first"]
        check(error["code"] == "E_NAME" and error["primary"]["line"] == 8, error)
        cases[name] = dict(ir=digest(json.dumps(ir, sort_keys=True)), ambiguous=error, mixed=actual["first"],
                           references=refs, outputs=raw["artifacts"]["netmap"]["outputs"])
    return cases


def logical(exe):
    with TemporaryDirectory() as d:
        root = Path(d)
        (root/"Top.xum").write_text("import sample.send as M\nmodule Top(in x:bit, out y:bit) { "
                                   "inst u = M.Leaf(x=x) drive y = u.y }")
        (root/"Leaf.xum").write_text("module Leaf(in x:bit, out y:bit) { drive y=x }")
        (root/"index.xum").write_text('library L { export Leaf from "Leaf.xum" }')
        output = subprocess.check_output([exe, "Top.xum", "--library", "sample.send=index.xum",
                                          "--emit", "netmap"], cwd=root, timeout=15)
        check(json.loads(output)["top"] == "Top", "changed logical key")
        return sha256(output).hexdigest()


def patch(exe):
    def sources(label):
        path = "modified" if label == "modified" else "initial"
        return {name: read_bytes(HISTORY[label], f"experiments/stage82patch/{path}/{name}").decode()
                for name in FILES}

    top = FILES[0]
    first = sources("first")
    raw = hint(exe, top, first)
    check(not raw["checked"] and raw["first"]["code"] == "E_NAME" and
          raw["next"]["code"] == "E_RESET" and raw["next"] ==
          inspect(exe, top, sources("renamed"))["diagnostic"], "historical errors")
    check(preview(first, dict(raw["unverified"], proposed="rd_fire")) == sources("renamed"),
          "original two-file change")
    record = dict(history=HISTORY, first=raw)
    for phase in ("initial", "modified"):
        data = sources(phase)
        broken = {name: text.replace("rd_fire", "accept") for name, text in data.items()}
        result = hint(exe, top, broken)
        check(result["checked"] and len(sites(result["review"])) == 3, "patch proposal")
        plan = result["review"]
        check(preview(broken, dict(plan, proposed="rd_fire")) == data, "incorrect use set")
        variants = {"rd_fire": data, plan["proposed"]: preview(broken, plan)}
        record[phase] = dict(result=result, hardware=compare(exe, top, "PatchFlow", "rd_fire", variants, phase))
    return record


def holdout():
    spec = read_json(HOLDOUT, "experiments/stage85names/hold/fixture.json")
    original = {}
    locations = set()
    for source in [spec["top"], *spec["libs"]]:
        text = read_bytes(HOLDOUT, source).decode()
        check(spec["sha256"][source] == digest(text), source)
        original[Path(source).name] = text
        locations.update((Path(source).name, line, col) for line, col in spec["uses"].get(source, []))

    def copy(name):
        # Reconstruct all answer bytes from the *independent* source ranges.
        lines = {k: v.split("\n") for k, v in original.items()}
        for filename, row, col in sorted(locations, reverse=True):
            line = lines[filename][row-1]
            end = col-1+len(spec["original"])
            check(line[col-1:end] == spec["original"], "different seal")
            lines[filename][row-1] = line[:col-1]+name+line[end:]
        return {k: "\n".join(v) for k, v in lines.items()}

    answers = json.loads((HERE/"answers.json").read_bytes())
    check(set(answers) == {"aided", "original"}, "missing independent submission")
    variants = {spec["original"]: original}
    for role, record in answers.items():
        files = copy(record["name"])
        check({f: digest(text) for f, text in files.items()} == record["answer"], role)
        variants[record["name"]] = files
    return spec, copy(spec["reserved"]), answers, variants, locations


def review_hold(exe):
    spec, broken, answers, variants, locations = holdout()
    top = Path(spec["top"]).name
    diag = hint(exe, top, broken)
    check(answers["aided"]["received"] == diag and
          answers["original"]["received"] == dict(first=diag["first"]), "different AI inputs")
    plan = diag["review"]
    check({(s["file"], s["line"], s["column"]) for s in sites(plan)} == locations, "wrong scope")
    check(preview(broken, plan) == variants[plan["proposed"]], "different proposal")
    return compare(exe, top, spec["owner"], spec["original"], variants, "transaction")


def run(exe):
    def stamp():
        return sha256(exe.read_bytes()).hexdigest()

    receipt = read_json(HOLDOUT, "experiments/stage83build/rc2/results.json")
    package = receipt["builds"][0]["package"]
    check(stamp() == package["compiler"], "wrong program")
    report = dict(package=package, yosys=subprocess.check_output(["yosys", "-V"], text=True).strip(),
                  declarations=declarations(exe), channels=channels(exe), pins=context.compare(exe),
                  logical=logical(exe), patch=patch(exe), holdout=review_hold(exe))
    check(stamp() == package["compiler"], "program changed")
    return report


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--out", type=new_report)
    args = cli.parse_args()
    data = json.dumps(run(args.compiler.resolve(strict=True)), sort_keys=True, indent=2)+"\n"
    if args.out:
        save_report(args.out, data)
    else:
        check(data == (HERE/"results.json").read_text(), "changed result")
        print("matched binding, channel, patch and independent task results")
