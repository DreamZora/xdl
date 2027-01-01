"""Check receiver wiring, source locations and passive rules using only delivered files."""

import json
from random import Random

from experiments.stage78lang import require
from experiments.stage92.mask.clients import edit
from experiments.stage170.downstream import run
from experiments.stage171.cases import Case, pair
from experiments.stage171.receiver import overrides, reject, verify


def cases():
    """Use a log of input samples since reset, not a copy of the RTL pipeline."""
    for w in (6, 14, 127):
        width = w + 2
        rng = Random(180 + w)
        sent = []
        rows = []
        for i in range(65):
            rst = i in (0, 32)
            values = (1 << (width-1), (1 << width)-1, 0)
            d = values[len(sent)] if len(sent) < len(values) else rng.getrandbits(width)
            row = dict(inputs=dict(rst=int(rst), watch=int(i % 5 != 1), d=d))
            if i:
                row["before"] = dict(q=sent[-2] if len(sent) >= 2 else 0)
            if rst:
                sent.clear()
            else:
                sent.append(d)
            row["expect"] = dict(q=sent[-2] if len(sent) >= 2 else 0)
            rows.append(row)
        yield Case(f"bits{width}", "relay", dict(W=w), dict(clk=1, rst=1, watch=1, d=width),
                   dict(q=width), rows, width*2, notice=w != 6)


def signals(case, *, bypass=False, disabled=False):
    """Expected hit, checked and failed at each BEFORE phase, in that order."""
    sent = []
    for row in case.rows:
        pins = row["inputs"]
        if pins["rst"]:
            sent.clear()
        active = not disabled and pins["watch"] and len(sent) >= 2
        if not active:
            yield "000"
        else:
            # The injected fault makes the second register sample the current
            # input; in the next before phase it holds the previous input.
            failed = bypass and sent[-1] != sent[-2]
            yield "111" if failed else "110"
        if not pins["rst"]:
            sent.append(pins["d"])


def metadata(package, sources):
    """All lines in the symbol map and both callers must point into the selected files."""
    params = json.loads((package / "params.json").read_text())
    mapping = json.loads((package / "map.json").read_text())
    rtl = (package / "design.sv").read_text().splitlines()
    checks = (package / "checks.sv").read_text().splitlines()
    manifest = json.loads((package / "manifest.json").read_text())
    require(manifest["top"] == "relay" and manifest["compile_order"] == ["design.sv"]
            and manifest["definitions"] == params["definitions"] == ["delay_word", "relay"]
            and manifest["mode"] == "parametric" and manifest["signature_scope"] == "default", manifest)
    verification = manifest["verification"]
    require(verification["required"] == ["pipeline"] and verification["status"] == "exported"
            and verification["file"] == "checks.sv" and verification["execution"] == "not_run", verification)
    rule, = verification["rules"]
    require(rule["module"] == "XumiCheck_pipeline" and rule["phase"] == "before"
            and rule["first_line"] == 1 and rule["last_line"] == len(checks), rule)
    require(mapping["format"] == "xumi-parametric-map-v2" and params["format"] == "xumi-parameters-v2",
            (mapping["format"], params["format"]))
    require({p["name"]: p["default"] for p in params["parameters"]} == dict(W=6, IN_W=8, OUT_W=8),
            params["parameters"])
    modules = params["modules"]
    require(set(modules) == {"relay", "delay_word"}, modules.keys())

    def token(module, at):
        line = sources[module][at["line"]-1]
        return line[at["column"]-1:at["end_column"]-1]

    require(token("relay", rule["at"]) == "pipeline", rule)
    for module, record in modules.items():
        require(record["source"] == module + ".xum", record["source"])
        pins = record["ports"]
        require(set(pins) == ({"clk", "rst", "d", "q", "watch"} if module == "relay"
                              else {"clk", "rst", "d", "q"}), pins)
        widths = ("IN_W", "OUT_W") if module == "relay" else ("SIZE", "SIZE")
        require((pins["d"]["type"], pins["q"]["type"]) ==
                tuple(f"uint[{width}]" for width in widths), pins)
        for pin, spec in pins.items():
            require(token(module, spec["at"]) == pin and
                    spec["direction"] == ("output" if pin == "q" else "input"), spec)
        for guard in record["requirements"]:
            require(any(guard["diagnostic"] in line for line in rtl), guard)
    child, root = modules["delay_word"], modules["relay"]
    require(child["derived"][0]["expression"] == "BITS + 1"
            and child["where"][0]["expression"] == "SIZE <= 129", child)
    inst = root["instances"]
    require(set(inst) == {"first", "second"}, inst)
    for name, arg, data in (("first", "BASE", "d"), ("second", "W + 1", "first.q")):
        call = inst[name]
        require(call["module"] == "delay_word" and token("relay", call["at"]) == name and
                call["parameters"] == {"BITS": arg} and call["inputs"]["d"] == data, call)
    lines = mapping["lines"]
    require({s["module"] for s in lines} == set(modules), lines[:1])
    for n, (line, site) in enumerate(zip(rtl, lines, strict=True), 1):
        at = site["at"]
        module = site["module"]
        require(site["sv_line"] == n and site["source"] == modules[module]["source"]
                and token(module, at) and line.endswith(f":{at['line']}:{at['column']}"), (line, site))
    return dict(files=sorted(sources), sv_lines=len(lines), checker_lines=len(checks))


def monitors(work, case, checker, *, legs=None, disabled=False, bypass=False):
    """Add only a passive observer per instance to the existing pin-level receiver bench."""
    headers = []
    probes = []
    expected = []
    for lane, prefix in (zip(legs, ("a_", "b_"), strict=True) if legs else [(case, "")]):
        instance = prefix + "monitor"
        pins = [f".{pin}({pin if pin == 'clk' else prefix+pin})" for pin in (*lane.inputs, *lane.outputs)]
        results = ["xumi_hit", "xumi_checked", "xumi_failed"]
        for output in results:
            headers.append(f"  wire {prefix}{output};")
            pins.append(f".{output}({prefix}{output})")
        headers.append(f"  XumiCheck_pipeline #({overrides(lane.params)}) {instance}({', '.join(pins)});")
        probes.append("{" + ", ".join(prefix + name for name in results) + "}")
        expected.append(list(signals(lane, disabled=disabled, bypass=bypass)))

    plain = (work / "bench.v").read_text()
    body = edit(plain, "  integer n;", "\n".join(headers) + "\n  integer n;")
    check = '$display("CHECK ' + " ".join("%b" for _ in probes) + '", ' + ", ".join(probes) + ');'
    body = edit(body, "      clk=1;", f"      {check}\n      clk=1;")
    if disabled:
        body = edit(body, "#1; if(n>0)", "watch = 0; #1; if(n>0)")
    (work / "bench.sv").write_text(body)
    (work / "checks.sv").write_text(checker)

    for design in (["design.sv", "receiver.sv"], ["mapped.v"]):
        run(work, "iverilog", "-g2012", "-s", "bench", "-o", "observed", *design, "checks.sv", "bench.sv")
        output = run(work, "vvp", "observed").splitlines()
        actual = [tuple(line.split()[1:]) for line in output if line.startswith("CHECK ")]
        for index, (want, got) in enumerate(zip(zip(*expected, strict=True), actual, strict=True), 1):
            require(want == got, (case.name, design, index, want, got))
        traces = [line.split()[1:] for line in output if line.startswith("TRACE ")]
        expected_pins = [tuple(row[k].values()) for row in case.rows for k in ("before", "expect") if k in row]
        for i, (want, got) in enumerate(zip(expected_pins, traces, strict=True), 1):
            require(tuple(int(v, 2) for v in got) == want, (case.name, design, i, want, got))
    return [dict(checked=sum(bits != "000" for bits in lane), failures=lane.count("111"))
            for lane in zip(*actual, strict=True)]


def receive(root, rtl, checker, fault, plain, concrete, invalid):
    results = {}
    for name, params in invalid.items():
        iv, ys = reject(root / name, rtl, "relay", params)
        if name in ("input_width", "output_width"):
            require(all(d.startswith("XUMI_INVALID_CONNECTION_") for d in (iv, ys)), (iv, ys))
        if name == "child_limit":
            require(all(d.startswith("XUMI_INVALID_WHERE_") for d in (iv, ys)), (iv, ys))
        results[name] = dict(arguments=params, icarus=iv, yosys=ys)

    entries = list(cases())
    legs = [entries[0], entries[-1]]
    combined = pair(*legs)
    combined.notice = True  # Only the second instance is outside the declared samples.
    for case in [*entries, combined]:
        stats = dict(rows=len(case.rows), observations=2*len(case.rows)-1)
        expected = dict(flops=case.flops, combinational=0, depth=0)
        if case is not combined:
            for fmt, code in concrete[case.name].items():
                stats[fmt] = verify(root / f"{case.name}-{fmt}", case, code, fmt)
                require(stats[fmt] == expected, stats)
        current = legs if case is combined else None
        work = root / case.name
        stats["receiver"] = verify(work, case, rtl, symbolic=True, legs=current)
        require(stats["receiver"] == expected, stats)
        stats["monitors"] = monitors(work, case, checker, legs=current)
        if case is not combined:
            # The same port connections, no observer or verification block.
            stripped = verify(root / (case.name + "-plain"), case, plain, symbolic=True)
            require(stripped == expected, stripped)
        results[case.name] = stats

    first = entries[0]
    disabled = monitors(root / first.name, first, checker, disabled=True)
    require(disabled == [dict(checked=0, failures=0)], disabled)
    results["disabled"] = "untriggered"

    # Check the faulty design against the timeline of a bypass, not its own outputs.
    rows = []
    saved = 0
    for row in first.rows:
        current = dict(inputs=row["inputs"])
        if rows:
            current["before"] = dict(q=saved)
        saved = 0 if current["inputs"]["rst"] else current["inputs"]["d"]
        current["expect"] = dict(q=saved)
        rows.append(current)
    require(rows[1]["expect"]["q"] == 128 and first.rows[1]["expect"]["q"] == 0
            and rows[3]["before"]["q"] == 255 and first.rows[3]["before"]["q"] == 128, rows[:4])
    broken = Case("bypass", first.top, first.params, first.inputs, first.outputs, rows, 8)
    work = root / "bypass"
    counts = verify(work, broken, fault, symbolic=True)
    checks = monitors(work, broken, checker, bypass=True)
    require(checks[0]["failures"] > 0, checks)
    results["bypass"] = dict(first_pin_after=2, first_rule_before=4, counts=counts, monitors=checks)
    work = root / "restored"
    restored = dict(receiver=verify(work, first, rtl, symbolic=True),
                    monitors=monitors(work, first, checker))
    require(all(results[first.name][k] == v for k, v in restored.items()), restored)
    results["restored"] = restored
    return results
