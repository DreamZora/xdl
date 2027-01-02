"""Prepare one restricted architecture. No image or physical netlist is mounted."""
import json
from pathlib import Path
import tomllib

from frames import check


def read(name):
    return json.loads(Path("/"+name+".json").read_bytes())


def main():
    book = read("book")
    functions = read("functions")
    ports = read("ports")
    check(book["target"] == functions["target"] == "yadan_monitor/timing-23", "architecture scope")
    layout = tomllib.loads(Path("/device.toml").read_text())
    check(layout["schema"] == 2 and not layout.get("ones"), "unsupported packet")
    # Preserve physical pin lists, candidate switches and mode controls.
    # Remove the producer's site settings, function truth and usage flags.
    tables = []
    used = set()
    for item in functions["functions"].values():
        size = 16 if item["kind"] == "M_F" else 32
        writes = item["writes"]
        addresses = [addr for addr, _ in writes[:size]]
        controls = writes[size:]
        check(set(addresses).isdisjoint(used), "table overlap")
        used.update(addresses)
        tables.append(dict(inputs=item["inputs"], output=item["output"], rows=addresses,
                           kind=item["kind"], controls=controls))
    check(len(used) == 149*16, "physical tables")
    resources = []
    physical = {p for site in ports.values() for p in site.values()}
    for item in layout["sites"]:
        wire = item["pins"]["p"]
        mode = layout["modes"][item["mode"]]
        role = mode["role"]
        table = []
        if role == "fixed":
            check(not mode["inputs"], "unrecognized fixed source")
            if item.get("writes"):
                table = [w["bit"] for w in item["writes"]]
                check(len(set(table)) == len(table) == 16 and used.isdisjoint(table), "auxiliary table")
                used.update(table)
            else:
                check(mode["truth"] == "0", "unverified tie")
        checks = []
        if wire in physical:
            checks = [(w["bit"], w["value"]) for w in item.get("writes", [])]
        resources.append(dict(wire=wire, role=role, controls=checks, table=table))
    controls = [item for site in resources for item in site["controls"]]
    check(len(controls) == 38, "pad coverage")
    check(all(p not in used for p, _ in controls), "leaked truth")
    switches = []
    for s in layout["switches"]:
        check(not s.get("invert") and not s.get("share"), "unsupported switches")
        check(all(w["bit"] not in used for w in s["writes"]), "leaked operating table")
        switches.append(dict(src=s["from"], dst=s["to"], claims=s.get("claims", {}),
                             controls=[[w["bit"], w["value"]] for w in s["writes"]]))
    result = dict(tables=tables, states=list(book["registers"].values()), pad=book["pad"], ports=ports,
                  switches=switches, resources=resources, pools=layout["pools"])
    with Path("/out/architecture.json").open("x") as stream:
        json.dump(result, stream)


if __name__ == "__main__":
    main()
