"""Cross-check destination queries on previously frozen TD captures, offline only."""
from argparse import ArgumentParser
from collections import Counter
import json
import os
from pathlib import Path

from ...evidence_output import save_report
from ...stage133bind.sandbox import libs
from ..td.reports import require, Rejected
from ..tddata.boards import SERIAL, SWITCHES, SELECTORS
from ..tdpins.compare import run


def observation(recipe, queries, wider, fault=None):
    # Every candidate is declared, even those indistinguishable on the
    # measured fields. No selected predecessor or image value enters here.
    destinations = [f"d{i}" for i in range(len(queries))]
    origins = [f"s{i}" for i in range(max(len(q[4]) for q in queries))]
    text = recipe.replace('wires=["probe"]', 'wires='+json.dumps(["probe", *destinations, *origins]))
    text = text.replace('requires=["frames"]', 'requires=["frames","routing"]')
    sections = [text]
    for i, (_, _, addresses, _, candidates, old) in enumerate(queries):
        width = len(addresses) if wider else old
        for j, code in enumerate(candidates):
            values = []
            for k, (pos, value) in enumerate(zip(addresses[:width], code[:width], strict=True)):
                if fault == (i, j, k):
                    value = 1-value
                values.append(f"{{bit={pos},value={json.dumps(bool(value))}}}")
            sections.append(f'[[switches]]\nname="at{i}_{j}"\nfrom="s{j}"\nto="d{i}"\n'
                            f'writes=[{",".join(values)}]\n')
    return "\n".join(sections)


def validate(matches, queries, actual, wider):
    counts = Counter()
    for i, (row, query) in enumerate(zip(matches, queries, strict=True)):
        _, _, positions, _, choices, old = query
        if not wider:
            positions = positions[:old]
        require(row["wire"] == f"d{i}" and row["wire_id"] == i+1, "target identity")
        found = 0
        for j, (entry, code) in enumerate(zip(row["incoming"], choices, strict=True)):
            require(entry["switch"] == f"at{i}_{j}" and entry["from"] == f"s{j}"
                    and entry["from_id"] == j+len(matches)+1 and not entry["invert"]
                    and entry["line"] > 0, "switch identity")
            conflict = next((dict(bit=bit, expected=bool(value), actual=bool(actual[bit]), sent=True)
                             for bit, value in zip(positions, code) if actual[bit] != value), None)
            require(entry["conflict"] == conflict and entry["compatible"] == (conflict is None),
                    "conflicting setting")
            found += int(conflict is None)
            counts["incoming"] += 1
        require(row["compatible_count"] == found and found > 0, "compatible count")
        counts["unique" if found == 1 else "ambiguous"] += 1
        counts["destinations"] += 1
        counts["compatible"] += found
    return counts


def exercise(args, i, folder, design, command):
    prefix = args.out/str(i)
    prefix.mkdir()
    prepared = args.check/"inspected"
    recipe = (prepared/f"{i}.toml").read_text()
    queries = json.loads((args.check/"predicted"/(design.replace("/", "-")+".json")).read_text())
    points = json.loads((prepared/f"{i}.json").read_text())
    actual = {pos: observed for pos, _, observed in points}
    require(len(actual) == len(points), "overlap")
    original = (folder/design/"td/design.bit").resolve(strict=True)
    options = [s for n in range(len(queries)) for s in ("--wire", f"d{n}")]

    def read(label, part, image=original, *, bad=False):
        result = run([*command, "--ro-bind", part, "/data/device.toml", "--ro-bind", image, "/image.bit",
                      "/xumi", "device", "inspect", "/data", "--image", "/image.bit", *options],
                     prefix/(label+".log"))
        if bad:
            require(result.returncode == 1 and not result.stdout and "E_DEVICE_INSPECT" in result.stderr,
                    "accepted short file")
            return
        require(result.returncode == 0, "wire inspection: "+label)
        receipt = json.loads(result.stdout)
        require(receipt["image"]["packets"] == 1280, "partial transfer")
        return receipt["matches"]

    result = {}
    for label, wider in (("previous", False), ("extended", True)):
        model = prefix/(label+".toml")
        save_report(model, observation(recipe, queries, wider))
        reply = read(label, model)
        result[label] = validate(reply, queries, actual, wider)
    if i == 0:
        def expect_failure(items):
            try:
                validate(items, queries, actual, True)
            except Rejected as error:
                require(str(error) == "conflicting setting", "unexpected rejection")
            else:
                raise Rejected("missed mismatch")

        # Flip a setting on an actually compatible candidate so the first
        # mismatch cannot be hidden by an earlier conflicting requirement.
        index = next(j for j, e in enumerate(reply[0]["incoming"]) if e["compatible"])
        fake = json.loads(json.dumps(reply))
        fake[0]["incoming"][index]["compatible"] = False
        expect_failure(fake)
        changed = prefix/"changed.toml"
        save_report(changed, observation(recipe, queries, True, fault=(0, index, 0)))
        expect_failure(read("changed", changed))
        truncated = prefix/"short.bit"
        with truncated.open("xb") as f:
            f.write(original.read_bytes()[:-1])
        read("truncated", model, truncated, bad=True)
        require(read("restored", model) == reply, "restoration")
        result["controls"] = ["wrong compatibility", "changed first setting", "truncated", "restored"]
    return result


def main():
    cli = ArgumentParser(description=__doc__)
    for field in ("kit", "check", "serial", "switches", "selectors", "out"):
        cli.add_argument("--"+field, required=True, type=Path)
    args = cli.parse_args()
    os.umask(0o077)
    args.out = args.out.resolve()
    args.out.mkdir()
    exe = (args.kit/"xumi").resolve(strict=True)
    version = (args.kit/"revision.txt").read_text().strip()
    require(version == "cf3ac622f2bb5832714a2fb575dc99ac51b6c00dd098953391d9ef4ce8317d9f", "revision")
    command = ["--ro-bind", exe, "/xumi", *libs([exe]), "--chdir", "/tmp"]
    folders = [(args.serial, SERIAL), (args.switches, SWITCHES), (args.selectors, SELECTORS)]
    actual = [name for group in json.loads((args.check/"cases.json").read_text()).values() for name in group]
    require(actual == list(SERIAL+SWITCHES+SELECTORS), "wrong comparison")
    report = dict(revision=version, cases={})
    for folder, group in folders:
        for design in group:
            index = len(report["cases"])
            report["cases"][design] = exercise(args, index, folder, design, command)
    for label, group, destinations, old, extended in [
        ("original", SERIAL+SWITCHES, 4816, 1169, 3997), ("fresh", SELECTORS, 1412, 306, 1197)
    ]:
        totals = report[label] = {}
        for scenario, count in (("previous", old), ("extended", extended)):
            row = totals[scenario] = sum((report["cases"][d][scenario] for d in group), Counter())
            require(row["destinations"] == destinations and row["unique"] == count, "coverage")
        require(totals["previous"]["incoming"] == totals["extended"]["incoming"], "different graph")
    save_report(args.out/"report.json", json.dumps(report, indent=2)+"\n")


if __name__ == "__main__":
    main()
