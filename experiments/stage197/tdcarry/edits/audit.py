"""Read all outputs only after producer exit; no TD files visible during production."""
from pathlib import Path
import json

from frames import parse, check
from whole import CASES, projection, bitmap
from worker import actual, frame_records, load, read

ROOT = Path("/run")
FILES = {"circuit.json", "layout.json", "report.json", "image.bit"}


def reference(case):
    vendor = Path("/td", case)
    receipt = read(vendor, "sample")
    check(receipt["case"] == case, "TD sample")
    sample, = receipt["steps"]
    check(sample["name"] == "td" and not sample["timeout"] and sample["exit_code"] == 0 and
          sample["wall_ns"] > 0, "TD process")
    log = (vendor/"td.log").read_text(errors="replace").lower()
    check("error:" not in log and "warning:" not in log, "TD diagnostics")
    plan = (vendor/"td/check.pnl").read_text()
    check(plan[plan.index("Pnl Version:"):] == Path("/reference", case+".pnl").read_text(),
          "TD placement")
    image = (vendor/"td/design.bit").read_bytes()
    payload = b"".join(parse(image, "yadan_blink"))
    return frame_records(image), int.from_bytes(payload,"big"), sample["wall_ns"]


def check_delivery(folder, case, graph, expected, payload, checkpoint):
    baseline = Path("/verified", case, "delivery")
    required = FILES | ({"checkpoint.json"} if checkpoint else set())
    check({p.name for p in folder.iterdir()} == required, "publication inventory")
    for name in ("circuit.json", "layout.json", "image.bit"):
        check((folder/name).read_bytes() == (baseline/name).read_bytes(), "original "+case+" "+name)
    report = read(folder, "report")
    previous = read(baseline, "report")
    for key in ("status", "pins", "device_bindings", "mapping", "resources", "constraints",
                "timing_analysis", "timing", "seed", "switches", "board", "implementation"):
        check(report[key] == previous[key], "delivery "+case+" "+key)
    settings, _, _ = actual(folder, graph, CASES[case][0])
    raw = (folder/"image.bit").read_bytes()
    check(raw == expected and projection(raw) == payload == bitmap(p for p,v in settings.items() if v),
          "frame mismatch")
    return report


def key_change(before, after):
    left, right = [ROOT/"session"/name for name in (before, after)]
    check(read(left, "layout") == read(right, "layout"), "KEY positions and routes")
    old, new = read(left, "circuit"), read(right, "circuit")
    cells = list(zip(old.pop("cells"), new.pop("cells"), strict=True))
    check(old == new, "KEY circuit")
    renamed = [(a,b) for a,b in cells if a != b]
    fixed = table = 0
    for a,b in renamed:
        check(a["name"] != b["name"] and all(c["name"].startswith("$lut") for c in (a,b)),
              "user object changed")
        if a["kind"] == "lut":
            check(a["params"] != b["params"] and dict(a, name=b["name"], params=b["params"]) == b,
                  "programmable table")
            table += 1
        else:
            check(a["kind"].startswith("truth:") and dict(a, name=b["name"]) == b, "fixed gate")
            fixed += 1
    check((fixed, table) == (17, 1), "anonymous object count")
    return dict(before=before, after=after, fixed_renamed=fixed, changed_tables=table, same_layout=True)


def rebind(report, baseline):
    prior = {row["label"]:row for row in baseline["samples"]}
    current = {row["label"]:row for row in report["samples"]}
    check(current.keys() == prior.keys() and report["key_changes"] == baseline["key_changes"],
          "changed experiment")
    for name, old in prior.items():
        check(current[name]["case"] == old["case"] and current[name]["outcome"] == old["outcome"],
              "changed outcome "+name)
    report["rebound"] = []
    for name in ("zero", "one", "restore", "resume"):
        row, old = current[name], prior[name]
        origin = "checkpoint" if name == "resume" else "session"
        check(old["origin"] == origin and old["action"] == "rebuild" and
              old["invalidated"] == ["topology"] and old["sites"] == old["edges"] == 0,
              "missing old rejection")
        receipt = read(ROOT, name)
        edit = receipt["incremental"]
        check(row["origin"] == origin and row["action"] == "reuse" and
              not row["invalidated"] and row["sites"] == 57 and row["edges"] == receipt["switches"]
              and edit["rewired_sinks"] == [], "unexpected rebind "+name)
        check(list(edit["changed_parameter_bits"].values()) == [2], "table edits "+name)
        report["rebound"].append(name)


def main():
    report = read(ROOT, "samples")
    graph = load("/verified/data/device.toml")
    baseline_revision = Path("/verified/revision.txt").read_text().strip()
    candidate = report["revision"] != baseline_revision
    refs = {case:reference(case) for case in CASES}
    report["td_wall_ns"] = {k:v[2] for k,v in refs.items()}
    for case, (_, payload, _) in refs.items():
        check((payload ^ refs["base"][1]).bit_count() == CASES[case][3], "change count")
    check(refs["base"][0] == refs["restore"][0], "TD restoration")
    report["key_changes"] = [key_change(a,b) for a,b in
                             (("base","zero"), ("both","one"), ("single","restore"))]
    for row in report["samples"]:
        label, case = row["label"], row["case"]
        if label == "damaged":
            check(not (ROOT/label/"delivery").exists() and
                  (ROOT/label/"stderr.log").read_text().startswith("E_CHECKPOINT:"), "damaged publication")
            row["error"] = "E_CHECKPOINT"
            row["outcome"] = "rejected"
            continue
        response = read(ROOT, label)
        if label in ("cut", "invalid", "occupied"):
            code = dict(cut="E_IMPLEMENT", invalid="E_CONSTRAINT", occupied="E_OUTPUT")[label]
            check(response["status"] == "failed" and code in response["error"], "session failure")
            row["error"] = code
            row["outcome"] = "rejected"
            continue
        single = label.startswith("full-") or label in ("resume","resume-same","recover")
        folder = ROOT/label/"delivery" if single else ROOT/"session"/label
        current = check_delivery(folder, case, graph, *refs[case][:2], label == "save")
        check(current == response, "published report "+label)
        row.update(outcome="matched", record_bytes=len(refs[case][0]))
        if not single or label.startswith("resume"):
            clean = read(ROOT/("full-"+case)/"delivery", "report")
            check({k:v for k,v in current.items() if k != "incremental"} == clean, "full receipt")
            edit = current["incremental"]
            row.update(action=edit["action"], origin=edit["from"], sites=edit["reused_sites"],
                       edges=edit["reused_edges"], index_reused=edit["device_index_reused"],
                       invalidated=edit.get("invalidated", []))
            row["definition_reused"] = edit["definitions_reused"] == ["divider"]
            check(edit["checkpoint_written"] == (label == "save"), "saved checkpoint")
            check(row["index_reused"] == (not single and label != "base"), "resident index")
            if single:
                check(row["origin"] == "checkpoint" and "transfer" not in edit, "disk proposal")
                if label == "resume-same":
                    check(row["action"] == "reuse" and row["edges"] == 304, "same-input restore")
                continue
            transfer = edit["transfer"]
            row.update(reused=transfer["reused_frames"], rebuilt=transfer["rebuilt_frames"],
                       reused_bytes=transfer["reused_bytes"], rebuilt_bytes=transfer["rebuilt_bytes"])
            check(row["reused"] + row["rebuilt"] == 1260 and
                  row["reused_bytes"] + row["rebuilt_bytes"] == len(refs[case][0]), "transfer totals")
            if label in ("repeat", "retry", "save"):
                check(row["action"] == "reuse" and row["rebuilt"] == 0 and row["sites"] == 57 and
                      row["edges"] == 304, "last good baseline")
    saved = read(ROOT/"session/save", "checkpoint")
    check(saved["format"] == "xumi.physical" and saved["version"] == 1, "checkpoint format")
    check(saved["payload"]["state"].keys() == {"controls","design","proposal"}, "checkpoint cache")
    if candidate:
        baseline = read(Path("/"), "baseline")
        check(baseline["revision"] == baseline_revision, "baseline binary")
        rebind(report, baseline)
    print(json.dumps(report))


if __name__ == "__main__":
    main()
