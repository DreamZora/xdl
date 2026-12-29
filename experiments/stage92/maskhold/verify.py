"""Recompute expected traces from the sealed task without running any HDL tools."""
from . import HERE, PACKAGE, SOURCES, WIDTHS, check, o, pinned, seal, source, workload
from .hardware import PHASES, VIEWS, bench, check_fault


def trace_hash(rows):
    return o.sha(o.encode(rows).encode())


def expected_trace(trace, engine):
    return [*trace, dict(engine=engine, checked=len(trace), samples=len(trace), status="ok")]


def audit(report):
    check(report["seal"] == seal() and report["package"] == PACKAGE, "seal or candidate revision")
    check(report["sources"] == {k:o.sha(pinned(PACKAGE,v)) for k,v in SOURCES.items()}, "package")
    check(set(report["widths"]) == set(map(str, WIDTHS)), "missing width")
    tools = report["tools"]
    check(set(tools) == {"xdl","orc","yosys","iverilog","vvp"}
          and len({bytes.fromhex(v["sha256"]) for v in tools.values()}) == len(tools), "tools")
    for w in WIDTHS:
        row = report["widths"][str(w)]
        inputs, counts, faults, edits, text, trace = workload(w)
        check(row["independent"] is (w == o.W) and row["samples"] == len(inputs)
              and row["vectors"] == o.sha(text.encode()) and row["stats"] == counts
              and row["faults"] == faults, "changed workload")
        expected = bench(None, inputs, w)
        expected_pins = dict(first=None, samples=len(expected),
                             sha256=o.sha(("\n".join(expected)+"\n").encode()))
        hashes = {engine:trace_hash(expected_trace(trace,engine)) for engine in ("interpreter","orc")}
        check(set(row["styles"]) == {"inline","candidate","logical"}, "missing implementation")
        for style, item in row["styles"].items():
            text = source(style)
            check(item["source"] == o.sha(text.encode()) and item["traces"] == hashes
                  and item["notice"] is (style != "inline" and w != 32), "source or software replay")
            if style == "logical":
                continue
            check(set(item["hardware"]) == set(VIEWS), "missing hardware")
            for view in item["hardware"].values():
                check(view["traces"] == dict.fromkeys(PHASES, expected_pins)
                      and set(view["cost"]) == set(PHASES[1:]), "hardware traces")
                for profile in view["cost"].values():
                    check(profile["write_enable_checks"] == [w]*4 and profile["flops"] == w*5+12
                          and profile["logic"] > 0 and profile["depth"] > 0
                          and sum(profile["types"].values()) == profile["logic"] + profile["flops"]
                          and sum(v for k,v in profile["types"].items() if "FF" in k) == profile["flops"],
                          "state or enable wiring")
            check(set(item["mutations"]) == set(item["repaired"]) == set(faults), "missing mutation")
            for key, mutation in item["mutations"].items():
                n = faults[key][0]
                check_fault(mutation["sv"], expected, faults[key], w)
                prefix = trace_hash(trace[:n-1])
                repair = dict(trace=hashes["interpreter"], sv=item["hardware"]["sv"]["output"])
                check(mutation["source"] == o.sha(o.replace(text, edits[key]).encode())
                      and mutation["prefix"] == dict.fromkeys(hashes,prefix)
                      and item["repaired"][key] == repair, "fault, prefix or recovery")
