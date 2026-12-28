"""Cross-check freshly regenerated artifacts, clock paths and independent pin results."""
from . import HERE, R8, digest, load, require, size

ECP = {"$glbnet$io_clk": 12.5, "$glbnet$sys_clk$TRELLIS_IO_IN": 25}
ICE = {clock+"$SB_IO_IN_$glb_clk": 25 for clock in ("sys_clk", "io_clk")}


def paths(report, top, rates):
    """Two checks per part. List asynchronous and cross-clock paths without inventing slack."""
    checked, excluded = {}, {}
    require(set(report["fmax"]) == set(rates), "clock identity")
    for path in report["critical_paths"]:
        edges = path["path"]
        start, end = path["from"], path["to"]
        require(edges and all(a["to"] == b["from"] for a, b in zip(edges, edges[1:])),
                "incomplete critical path")
        require(all(s["delay"] >= 0 for s in edges), "negative delay")
        delay = round(sum(s["delay"] for s in edges)*1000)
        if start != end or start == "<async>":
            excluded[f"{start} -> {end}"] = delay
            continue
        key = start.removeprefix("posedge ")
        require(start == "posedge " + key and key in rates and key not in checked, "wrong clock")
        first, last = edges[0]["from"], edges[-1]["to"]
        require((edges[0]["type"], edges[-1]["type"]) == ("clk-to-q", "setup"), "wrong boundaries")
        cells = top["cells"]
        for endpoint in (first, last):
            clock = cells[endpoint["cell"]]["connections"]["CLK"]
            require(len(clock) == 1 and clock == top["netnames"][key]["bits"], "wrong domain")
        for edge in edges:
            a, b = edge["from"], edge["to"]
            if edge["type"] == "routing":
                source = cells[a["cell"]]["connections"][a["port"]]
                sink = cells[b["cell"]]["connections"][b["port"]]
                require(len(source) == 1 and source == sink == top["netnames"][edge["net"]]["bits"],
                        "wrong routed net")
            else:
                require(a["cell"] == b["cell"], "disconnected cell arc")
        freq = report["fmax"][key]
        require(freq["achieved"] >= freq["constraint"] == rates[key]
                and round(1e6/freq["achieved"]) == delay, "inconsistent frequency or target")
        checked[key] = dict(start=first, end=last, target_mhz=rates[key], delay_ps=delay,
                            slack_ps=round(1e6/rates[key])-delay)
    pair = {"posedge " + key for key in rates} | {"<async>"}
    require(checked.keys() == rates.keys() and set(excluded) ==
            {f"{a} -> {b}" for a in pair for b in pair if a != b}, "incomplete clock coverage")
    return dict(checked=checked, unqualified_ps=excluded)


def ice40(work, compiler):
    results = load(work / "results.json")
    baseline = load(HERE.parent / "stage33b/results.json")
    require(results["tools"]["sha256"]["compiler"] == compiler, "wrong HX1K compiler")
    rows = {}
    for label in ("nominal", "swap", "fast"):
        row, folder = results["cases"][label], work / label
        require(row == baseline["cases"][label], f"changed HX1K {label} result")
        require(digest(folder / "pins.bin") == digest(folder / "copy.bin") == row["sha256"]["pins.bin"]
                and digest(folder / "decoded.log") == row["sha256"]["decoded.log"],
                f"wrong HX1K {label} replay artifact")
        report = load(folder / "timing.json")
        require(report["fmax"] == row["fmax_MHz"], "different HX1K clocks")
        timing = paths(report, load(folder / "routed.json")["modules"]["top"], ICE)
        rows[label] = dict(timing=timing, bitstream=row["sha256"]["pins.bin"],
                           decoded=row["sha256"]["decoded.log"], first=row["decoded_first_mismatch"])
    nominal = results["cases"]["nominal"]
    return dict(cases=rows, observations=results["observations_per_view"], events=results["events"],
                uart=nominal["uart"], mapped=nominal["mapped"], routed=nominal["routed"],
                traces=nominal["trace_sha256"], model=results["tools"]["sha256"]["cells_sim"],
                adapted=nominal["io_model_sha256"], raw=nominal["raw_first_mismatch"],
                reexport=nominal["reexport_first_mismatch"], strict=nominal["driver_diagnostics"],
                missing=nominal["missing_SB_GB"])


def ecp5(work, compiler, images):
    results = load(work / "results.json")
    baseline = load(HERE.parent / "stage33a/results.json")
    require(results["tools"]["compiler"] == compiler and results["firmware"] == images,
            "wrong ECP5 compiler or firmware")
    for key in ("simulation", "adapter", "carry", "memory", "raw", "device", "elaborated", "probes"):
        require(results[key] == baseline[key], f"changed ECP5 {key}")
    for key, value in results["files"].items():
        require(digest(work / key) == value, f"ECP5 artifact {key}")
    for view in ("rtl", "mapped", "packed"):
        require((work / (view+".txt")).read_bytes() == (work / "rtl.txt").read_bytes(),
                "different ECP5 waveform")
    report = load(work / "report.json")
    timing = paths(report, load(work / "physical.json")["modules"]["top"], ECP)
    for key, row in timing["checked"].items():
        require(results["device"]["same_domain"][key] ==
                dict(delay_ps=row["delay_ps"], slack_ps=row["slack_ps"]), "inconsistent ECP5 delay")
    mapping = load(work / "map.json")
    ir = mapping["timing"]
    require(ir["sta"] == "not_run" and ir["clock_relations"] == "unverified"
            and len(ir["unconstrained_io"]) == 8, "different Timing IR coverage")
    return dict(timing=timing, unbudgeted=ir["unconstrained_io"], device=results["device"],
                models=results["tools"]["model_files"], adapted=digest(work / "packed_cells.v"),
                pins=results["simulation"]["packed"], raw=results["raw"], carry=results["carry"],
                adapter=results["adapter"], elaborated=results["elaborated"], expanded=size(mapping),
                rtl=results["files"]["design.sv"], project=results["files"]["project.json"])


def hardware(work, compiler, rtl, pins):
    result = load(work / "results.json")
    baseline = load(R8 / "hardware/results.json")
    require(result["tools"]["compiler_sha256"] == compiler, "wrong hardware compiler")
    require(result["observed"] == baseline["observed"] == pins
            and result["bench_sha256"] == baseline["bench_sha256"], "different pin contract")
    for fault in ("gpio_low", "lost_frame"):
        require(result["negative"][fault] == load(R8 / "hardware/faults.json")[fault], fault)
    require(result["project"]["exports"]["sv"]["sha256"] == rtl, "ECP5 has different design")
    require(result["targets"].keys() == baseline["targets"].keys(), "missing hardware view")
    for name, row in result["targets"].items():
        for key in ("clocks", "flops", "combinational", "cells"):
            require(row[key] == baseline["targets"][name][key], f"changed {name} {key}")
        for phase in ("raw", "mapped"):
            require(row[phase]["sha256"] == pins["trace_sha256"], f"{name} {phase} mismatch")
    return dict(exports=result["project"]["exports"], targets=result["targets"],
                netmap=result["project"]["netmap"], pins=pins, links=len(result["reset"]["pins"]),
                gpio=result["negative"]["gpio_low"], lost=result["negative"]["lost_frame"])
