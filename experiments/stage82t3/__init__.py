"""Routed DEF, OpenRCX and endpoint evidence, with separate missing-annotation controls."""
from hashlib import sha256
import json
from pathlib import Path
import re

from ..stage82patch.check import require

HERE = Path(__file__).resolve().parent
REF = json.loads((HERE.parent/"stage82t2/results.json").read_bytes())
SCENARIOS = ("fast", "typ", "slow", "tight", "omitted", "partial")


def sha(text):
    return sha256(text.encode()).hexdigest()


def constraints(graph, period):
    lines = [f"create_clock -name clk -period {period} [get_ports {{clk}}]"]
    for side, early, late in (("input", "0.1", "0.2"), ("output", "-0.05", "0.15")):
        for pin in graph[side+"s"]:
            for mode, value in (("min", early), ("max", late)):
                lines.append(f"set_{side}_delay -clock clk -{mode} {value} [get_ports {{{pin}}}]")
    lines += ["set_input_transition 0.05 [get_ports {"+" ".join(graph["inputs"])+"}]",
              "set_load 0.01 [all_outputs]"]
    return "\n".join(lines)+"\n"


def without_clock(spef):
    sections = spef.split("*D_NET ")
    cut, = [s for s in sections[1:] if "\n*P clk I\n" in s]
    sections.remove(cut)
    return "*D_NET ".join(sections)


def check_nets(layout, spef):
    section = layout.split("\nNETS ")[1].split("\nEND NETS")[0]
    count = int(section.split()[0])
    pins = {}
    for net in section.split("\n    - ")[1:]:
        name = net.split()[0].replace("\\", "")
        pins[name] = set(re.findall(r"\( (\S+) (\S+) \)", net.split("+")[0]))
        require(net.count("+ ROUTED") == 1, "unrouted DEF")
    require(len(pins) == count, "wrong DEF nets")
    mapping = dict(re.findall(r"^\*(\d+) (\S+)", spef, re.M))
    nets = [mapping[n] for n in re.findall(r"^\*D_NET \*(\d+)", spef, re.M)]
    # OpenRCX escapes hierarchy punctuation differently from DEF.
    names = [s.replace("\\", "") for s in nets]
    require(len(names) == count and set(names) == set(pins), "wrong SPEF nets")
    for name, block in zip(names, spef.split("*D_NET ")[1:], strict=True):
        connections = {(mapping[i], pin) for i, pin in re.findall(r"^\*I \*(\d+):(\S+)", block, re.M)}
        connections.update(("PIN", p) for p in re.findall(r"^\*P (\S+)", block, re.M))
        require(pins[name] == connections, "DEF/SPEF pin mismatch")
        require(float(block.split()[1]) > 0 and "\n*CAP\n" in block and
                "\n*RES\n" in block and block.strip().endswith("*END"), "incomplete RC")
    return count


def check_view(files, graph, scenario, total):
    log = files[scenario+".log"]
    missing, = re.findall(r"Found (\d+) unannotated drivers\.", log)
    expect = {"omitted": total, "partial": 1}.get(scenario, 0)
    require(int(missing) == expect and "Found 0 partially unannotated drivers." in log
            and (scenario != "partial" or "\n clk\n" in log), "annotation")
    require(log.endswith("DONE STA\n") and not re.search("WARNING|ERROR|VIOLATED|Warning:", log),
            "check_setup, fanout, slew or capacitance")
    result = dict(unannotated=expect, partially_unannotated=0)
    pairs = set(map(tuple, graph["pairs"]))
    ends = {b for a, b in pairs}
    for mode in ("min", "max"):
        prefix = scenario+"."+mode
        checks = json.loads(files[prefix+".json"])["checks"]
        require(len(checks) == len(ends) and {c["endpoint"] for c in checks} == ends, "missing endpoint")
        for c in checks:
            src, dst = c["startpoint"], c["endpoint"]
            require((src, dst) in pairs and c["path_type"] == mode and
                    c["source_clock"] == c["target_clock"] == c["path_group"] == "clk" and
                    c["source_clock_edge"] == c["target_clock_edge"] == "rise", "wrong endpoints or clock")
            for pin, key in ((src, "source"), (dst, "target")):
                if "/" in pin:
                    path = c[key+"_clock_path"]
                    require(path[0]["pin"] == "clk" and path[-1]["pin"] == pin.split("/")[0]+"/CLK"
                            and path[-1]["arrival"] > 0 and len(path) > 2, "clock not propagated")
        worst = min(checks, key=lambda c: c["slack"])
        slack, = re.findall(r"([-.\d]+) +slack \(", files[prefix+".rpt"])
        require(abs(float(slack)-worst["slack"]*1e9) < .006, "rounded vs full slack")
        negative = sum(c["slack"] < 0 for c in checks)
        require(bool(negative) == (scenario == "tight" and mode == "max"), "unexpected violations")
        result[mode] = dict(endpoints=len(ends), negative=negative, worst_ns=slack,
                            path=[worst["startpoint"], worst["endpoint"]])
    return result


def audit(files, phase):
    expected = REF["phases"][phase]
    graph = json.loads(files["graph.json"])
    require(sha(files["graph.json"]) == expected["graph"] and sha(files["mapped.v"]) == expected["mapped"],
            "unmatched pre-layout design")
    require([sha(files[n]) for n in ("normal.txt", "compat.txt") if n in files] == expected["trace"],
            "post-route behavior")
    require(files["base.sdc"] == constraints(graph, 10) and files["tight.sdc"] == constraints(graph, 1),
            "wrong SDC")
    log = files["route.log"]
    require(log.endswith("DONE RCX\n") and not files["route.drc"] and
            re.findall(r"Number of violations = (\d+)", log)[-1] == "0", "route DRC")
    require(f'Number of sinks covered: {len(graph["regs"])}.' in log, "missing clock sinks")
    total = check_nets(files["routed.def"], files["routed.spef"])
    require(f"Extract {total} nets," in log and files["partial.spef"] == without_clock(files["routed.spef"]),
            "extraction or missing clock fault")
    views = {s: check_view(files, graph, s, total) for s in SCENARIOS}
    for mode in ("min", "max"):
        baseline = float(views["typ"][mode]["worst_ns"])
        require(abs(baseline-float(views["tight"][mode]["worst_ns"])-(9 if mode=="max" else 0)) < .00001
                and views["typ"][mode] != views["omitted"][mode], "ineffective control")
    def last(pattern):
        return int(re.findall(pattern, log)[-1])
    return dict(nets=total, clock_sinks=len(graph["regs"]), area_um2=last(r"Design area (\d+)"),
                wire_um=last(r"Total wire length = (\d+)"), vias=last(r"Total number of vias = (\d+)"),
                final_drc=0, unsupported=re.findall(r"Skipping for layer (\w+)", log),
                traces=expected["trace"], views=views,
                hashes={n: sha(files[n]) for n in ("mapped.v", "routed.v", "routed.def", "routed.spef")})
