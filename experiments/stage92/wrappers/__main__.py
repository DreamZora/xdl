"""Compare explicit Xumi wrappers at the same top-level pins and edges."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report, save_report
from experiments.stage62mul.__main__ import inventory
from experiments.stage78lang.replay import call, fingerprint, require
from experiments.stage91.widths.cost import FORMATS

from . import HERE, REG, SIZES, STAGE, TOP, VARIANTS, WORD, expected, project, sources, vectors
from .hardware import hardware

REPORT = HERE / "results.json"
FIRST = "u$gen$0"


def check(actual, wanted):
    require(actual == wanted, (actual, wanted))


def simulate(work, cmd, orc, n, w, *, wrong=False):
    rows = list(expected(n, w, wrong))
    for engine, exe in (("interpreter", cmd[0]), ("orc", orc)):
        text = call(work, exe, *cmd[1:], "--sim", "stim.jsonl", "--engine", engine)
        trace = [json.loads(row) for row in text.splitlines()]
        check(trace[-1], dict(rows[-1], engine=engine))
        check(trace[:-1], rows[:-1])
    return rows[:-1]


def mapping(work, cmd, n, w, form):
    info = inventory(json.loads(call(work, *cmd, "--emit", "ir")))
    net = json.loads(call(work, *cmd, "--emit", "netmap"))
    check(net["paths"], {"Top": "Top", **info["instances"]})
    merged = form == "merged"
    check(info["state_bits"], n*(w+1) + w+2)
    check(info["definitions"], 3 if merged else 5)
    check(len(info["instances"]), (n+1) * (1 if merged else 2))
    path = FIRST + (".saved" if merged else ".bank.saved")
    check(info["registers"]["Top." + path], w+1)
    defs = net["definitions"]
    stage = defs[net["paths"]["Top." + FIRST]]
    check(len(stage.get("interface_pins", {})), 0 if merged else 6)
    name = "Top." + path.rsplit(".", 1)[0]
    owner = defs[net["paths"][name]]
    saved = owner["signals"]["saved"]
    for fmt in FORMATS:
        check(saved[fmt]["name"], "saved")
        check(defs["Top"]["instances"][FIRST][fmt]["name"], FIRST)
        if not merged:
            check(stage["instances"]["bank"][fmt]["name"], "bank")
    check(owner["source"], STAGE if merged else REG)
    refs = saved["drivers"]["next"]["references"]
    require(len(refs) == 1 and "choose" in refs[0], refs)
    pins = defs["Top"]["instances"]["mirror"]["pins"]
    check(pins["b_ready"]["references"], ["dst_ready"])
    return dict(state_bits=info["state_bits"], definitions=info["definitions"],
                paths=len(net["paths"]), saved=path, source=owner["source"],
                line=saved["source"]["line"], choose_result=refs[0],
                stage_signals=sorted(stage["signals"]),
                bank_signals=sorted(owner["signals"]) if not merged else [])


def miswire(work, cmd, orc, n, w, form):
    top = work / TOP
    text = top.read_text()
    pin = "b_ready" if form == "merged" else "b.ready"
    check(text.count(pin+"=dst.ready"), 1)
    top.write_text(text.replace(pin+"=dst.ready", pin+"=src.valid"))
    net = json.loads(call(work, *cmd, "--emit", "netmap"))
    check(net["definitions"]["Top"]["instances"]["mirror"]["pins"]["b_ready"]["references"],
          ["src_valid"])
    trace = simulate(work, cmd, orc, n, w, wrong=True)
    actual, wanted = next((a, b) for a, b in zip(trace, expected(n, w)) if a != b)
    top.write_text(text)
    check(actual["sample"], 3)
    check(actual["before"], wanted["before"])
    check(dict(actual["after"], mirror_data=wanted["after"]["mirror_data"]), wanted["after"])
    return dict(sample=actual["sample"], actual=actual["after"]["mirror_data"],
                expected=wanted["after"]["mirror_data"])


def layout(work, cmd, orc, n, w, form, path):
    names = [name for name, text in sources(form).items() if WORD in text]
    check(len(names), 2 if form == "manual" else 1)

    def reorder(name):
        file = work / name
        file.write_text(file.read_text().replace(WORD, "struct Word { data:uint[W], valid:bit }"))

    reorder(STAGE if form == "merged" else REG)
    report = dict(files=sorted(names))
    if form == "manual":
        error = call(work, *cmd, "--emit", "ir", fails=True)
        require(error.startswith(STAGE+":7:15: E_TYPE:") and
                "Word field 1 (data vs valid)" in error and REG+":1:68" in error, error)
        report["one_sided"] = error
        reorder(STAGE)
    simulate(work, cmd, orc, n, w)
    report.update(hardware(work, cmd, n, w, path, reordered=True))
    return report


def compatibility(work, cmd, form):
    private = {}
    original = "mirror.b_data" if form == "merged" else "mirror.b.data"
    probes = [(TOP, original, "mirror.r"), (TOP, original, "mirror.saved")]
    if form == "fields":
        probes.append((STAGE, "bank.q_valid", "bank.q"))
    for file, before, after in probes:
        source = work / file
        text = source.read_text()
        source.write_text(text.replace(before, after))
        error = call(work, *cmd, "--emit", "ir", fails=True)
        require("E_NAME" in error and after in error, error)
        private[after] = error
        source.write_text(text)
    # Use a previous caller verbatim against the changed library.
    if form == "manual":
        return dict(unreadable=private)
    changed = STAGE if form == "fields" else TOP
    (work / changed).write_text(sources("manual")[changed])
    old = call(work, *cmd, "--emit", "ir", fails=True)
    require(("E_PORT" if form == "fields" else "E_NAME") in old, old)
    return dict(unreadable=private, old_caller=old)


def run(compiler, orc, form, n, w):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        cmd = project(work, compiler, form, n, w)
        (work / "stim.jsonl").write_text("".join(
            json.dumps(dict(inputs=row))+"\n" for row in vectors(w)))
        signature = json.loads(call(work, *cmd, "--emit", "signature"))
        trace = simulate(work, cmd, orc, n, w)
        info = mapping(work, cmd, n, w, form)
        row = dict(state_bits=info["state_bits"], definitions=info["definitions"],
                   paths=info["paths"], signature=fingerprint(signature),
                   trace=fingerprint(trace), miswire=miswire(work, cmd, orc, n, w, form))
        if (n, w) == (3, 3):
            row["mapping"] = info
        row.update(hardware(work, cmd, n, w, info["saved"]))
        row["layout"] = layout(work, cmd, orc, n, w, form, info["saved"])
        check(row["layout"]["cost"], row["cost"])
        if (n, w) == (3, 3):
            project(work, compiler, form, n, w)
            row.update(compatibility(work, cmd, form))
        return row


def summary(form):
    old, files = sources("manual"), sources(form)
    return dict(source_hash=fingerprint(files), files=len(files),
                changes=sorted(name for name in files if old[name] != files[name]),
                removed=sorted(old.keys() - files.keys()),
                word=sum(text.count(WORD) for text in files.values()),
                link=sum(text.count("interface Link") for text in files.values()),
                choose=sum(text.count("fn choose(") for text in files.values()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option, profile in [("compiler", "default"), ("orc", "orc")]:
        parser.add_argument("--"+option, type=Path, default=Path(f"target/stage92/{profile}/release/xumi"))
    parser.add_argument("--save", type=new_report, metavar="NEW_FILE")
    args = parser.parse_args()
    results = {form: dict(files=summary(form), sizes={}) for form in VARIANTS}
    for n, w in SIZES:
        for form in VARIANTS:
            row = run(args.compiler.resolve(), args.orc.resolve(), form, n, w)
            key = f"{n}x{w}"
            results[form]["sizes"][key] = row
            original = results["manual"]["sizes"][key]
            for field in ("signature", "trace", "miswire", "state_bits", "cost", "second_word"):
                check(row[field], original[field])
            print(form, key, row["cost"], row["second_word"], "->", row["layout"]["second_word"])
    if args.save:
        save_report(args.save, json.dumps(results, indent=2, sort_keys=True) + "\n")
    else:
        check(results, json.loads(REPORT.read_text()))


if __name__ == "__main__":
    main()
