"""Match each restricted input or opposing write against a known working route."""
import json
from pathlib import Path
import re
import tomllib

from faults import reached
from frames import check


def routed(root, table):
    report = json.loads((root/"report.json").read_bytes())
    layout = json.loads((root/"layout.json").read_bytes())
    bindings = report["device_bindings"]
    check(report["pins"] == {"clk":"34", "key_n":"50", "led":"23"}, "changed pins")
    check(bindings["wires"] == table["wires"], "changed wire order")
    sites = {bindings["sites"][i]["name"] for i in layout["sites"]}
    switches = {(s["from"], s["index"]):s for s in bindings["switches"]}
    used = set()
    for route in layout["routes"].values():
        for step in route:
            s = switches[tuple(step)]
            used.add((s["name"], table["wires"][s["from"]], table["wires"][s["to"]]))
    check(len(used) == report["switches"], "ambiguous switch")
    return sites, used


def note(normal, failed):
    old = normal.read_text()
    now = failed.read_text()
    marker = "candidate restrictions from declarations (not proof that all placements fail)"
    check(old.startswith("E_IMPLEMENT:") and marker not in old, "old diagnostic")
    check(now.startswith("E_IMPLEMENT:") and "joint search budget exhausted" in now, "budget")
    check(not (failed.parent/"delivery").exists(), "partial output")
    prefix, _, tail = now.partition(marker)
    return prefix.rstrip("; \n") == old.strip(), tail.strip("; \n")


def disconnect(table, used, folder, name, details):
    pins = json.loads((folder/(name+".json")).read_bytes())
    check(reached(table,pins) == dict(CI=name!="no_seed", D1=name!="no_helper"), "wrong blocked port")
    site, pin, physical = (("segment0", "CI", "data0") if name == "no_seed" else ("helper", "I0", "d"))
    consumer, = [s for s in table["sites"] if s["name"] == site]
    target = consumer["pins"][physical]
    incoming = [s for s in table["switches"] if s["to"] == target]
    check(all(s["name"] in pins["disabled_switches"] for s in incoming), "open parallel edge")
    actual, = [s for s in incoming if (s["name"], s["from"], s["to"]) in used]
    wire = table["wires"].index(target)
    head = f"{site}.{pin} on wire {wire}: all {len(incoming)} incoming switches disabled"
    mentioned = set(re.findall(r'"([^"]+)" from wire (\d+)', details))
    names = {(s["name"], str(table["wires"].index(s["from"]))) for s in incoming}
    previous = (actual["name"], str(table["wires"].index(actual["from"])))
    exact = (details.startswith(head) and details.count("incoming switches disabled") == 1
             and "configuration bit" not in details)
    return dict(endpoint=site+"."+pin, incoming=len(incoming), exact_endpoint=exact,
                valid_edges=bool(mentioned) and mentioned <= names,
                original_edge=previous in mentioned, listed=len(mentioned))


def overlap(table, used, folder, details):
    altered = tomllib.loads((folder/"conflict.toml").read_text())
    site, = [s for s in altered["sites"] if s["name"] == "segment0"]
    new = site["writes"].pop()
    check(altered == table, "not a single added write")
    point = new["bit"]
    edge, = [s for s in table["switches"] if any(w["bit"] == point for w in s.get("writes", []))]
    write, = [w for w in edge["writes"] if w["bit"] == point]
    check(edge["name"] == "tie_release" and write["value"] != new["value"], "opposing writes")
    check((edge["name"], edge["from"], edge["to"]) in used, "unused switch")
    start, finish = [table["wires"].index(edge[key]) for key in ("from", "to")]
    expected = (f'configuration bit {point}: site segment0 requires {int(new["value"])}, '
                f'switch "{edge["name"]}" (wire {start} -> {finish}) requires {int(write["value"])}')
    check(expected not in (folder/"conflict.log").read_text(), "old position present")
    return dict(site="segment0", switch=edge["name"], exact_conflict=details == expected)


def verify():
    root = Path("/production")
    revision = (root/"revision.txt").read_text().strip()
    results = dict(revision=revision, passed=True, cases={})
    for label, faults in (("helper", ("no_seed","no_helper")), ("connected", ("conflict",))):
        folder = Path("/", label)
        table = tomllib.loads((folder/"device.toml").read_text())
        reference = folder/"reference"
        baseline = root/label/"base/delivery"
        raw = (baseline/"image.bit").read_bytes()
        check(raw == (reference/"image.bit").read_bytes(), "changed image")
        sites, used = routed(baseline, table)
        check((sites,used) == routed(reference,table) and {"helper","segment0"} <= sites, "changed routing")
        if label == "helper":
            check((folder/"no_seed.log").read_bytes() == (folder/"no_helper.log").read_bytes(), "old fault")
        for name in faults:
            same, details = note(folder/(name+".log"), root/label/name/"implement.log")
            restored = root/label/("after_"+name)/"delivery"
            check((restored/"image.bit").read_bytes() == raw, "recovery")
            inspect = (overlap(table, used, folder, details) if label == "connected"
                       else disconnect(table, used, folder, name, details))
            results["cases"][name] = dict(**inspect, same_prefix=same, recovered=True)
            results["passed"] &= all(v for v in inspect.values() if type(v) is bool)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    verify()
