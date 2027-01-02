"""Offline plan editing and independent readback."""
import json
from pathlib import Path
import sys
import tomllib

import feedback
from frames import check, parse
from readback import reject

CASES = json.loads(Path("/cases.json").read_bytes())


def prepare():
    from edit import equation

    for name, (key, init, clock, _) in CASES.items():
        source = Path("/plans", "clock.pnl" if clock == "all" else "base.pnl").read_text()
        if clock == "all":
            source = source.replace("LUT0=(~(A)*~(B)*~(C)*~(D))", "LUT0=(A*B*~(C)*~(D))")
        text = equation(source, key)
        _, regs = feedback.states(feedback.netlist(text), "count", "xumi$sys$release")
        for i in range(23):
            if init >> i & 1:
                cell, lane, _ = regs[f"count[{i}]"]
                x, y, z = cell.xyz
                end = text.index(f"\n\t\tlocation x{x}y{y}_{z};")
                start = text.rindex("\n\tinstance ", 0, end)
                attr = f"REG{lane}_REGSET:"
                block = text[start:end]
                check(block.count(attr+"RESET") == 1, "reset attribute")
                text = text[:start] + block.replace(attr+"RESET", attr+"SET") + text[end:]
        feedback.states(feedback.netlist(text), "count", "xumi$sys$release", init)
        with Path("/inputs", name+".pnl").open("x") as stream:
            stream.write(text)
        with Path("/inputs", name+".adc").open("xb") as stream:
            stream.write(Path("/plans/base.adc").read_bytes())
    print(json.dumps(dict(cases=len(CASES))))


def reset_fields(graph, design):
    from whole import index
    sites = index(graph["sites"])
    _, regs = feedback.states(feedback.netlist(design), "count", "xumi$sys$release")
    fields = []
    for i in range(23):
        cell, lane, _ = regs[f"count[{i}]"]
        x, y, z = cell.xyz
        prefix = f"x{x}y{y}z{z}q{lane}_"
        alternatives = [sites[prefix+mode] for mode in ("clear", "load")]
        fixed = [{k:v for k,v in site.items() if k not in ("name", "mode", "writes")} for site in alternatives]
        check(fixed[0] == fixed[1], "reset pins or resources")
        clear, load = [{w["bit"]: w["value"] for w in site["writes"]} for site in alternatives]
        check(clear.keys() == load.keys(), "reset footprint")
        bit, = [p for p in clear if clear[p] != load[p]]
        fields.append((bit, clear[bit]))
    check(len({p for p, _ in fields}) == 23, "reset aliases")
    return fields


def audit():
    import check as reference
    from pins import at
    from predict import predictor
    from projection import frames
    from whole import bitmap, positions, projection
    from workloads import truth

    graph = tomllib.loads(Path("/device.toml").read_text())
    locate = predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
    tables = json.loads(Path("/fields.json").read_bytes())
    hand, _, _ = feedback.read("hand", locate, tables)
    signature = [c.tables for c in feedback.chain(hand)]
    rows = locate("x3y2z1")
    scope = positions(graph["sites"] + graph["switches"]) | set(rows)
    scope.update(w["bit"] for group in graph["groups"] for w in group["members"])
    complete = sys.argv[2] == "connected-16"
    check(len(scope) == (4405 if complete else 4400), "scope")
    fields = reset_fields(graph, Path("/out/inputs/base.pnl").read_text())
    base = Path("/base.bit").read_bytes()
    origin = projection(base)
    clock = projection(Path("/clock.bit").read_bytes()) ^ projection(Path("/zero.bit").read_bytes())
    check(clock.bit_count() == 47 and not clock & bitmap(rows + [p for p,_ in fields]), "clock")

    def controls(image, key, init):
        actual = sum((at(image, p) ^ zero) << i for i, (p, zero) in enumerate(fields))
        check(actual == init, "wrong reset")
        check(truth(image, rows) == 1 << key, "wrong comparison")

    report = {}
    for name, (key, init, track, count) in CASES.items():
        vendor = Path("/loaded", name)
        for ext in (".pnl", ".adc"):
            check(Path("/reference", name+ext).read_bytes() == Path("/out/inputs", name+ext).read_bytes(),
                  "changed TD inputs")
        check(json.loads((vendor/"sample.json").read_bytes())["steps"][0]["exit_code"] == 0 and
              all(word not in (vendor/"td.log").read_text(errors="replace").lower()
                  for word in ("error:", "warning:")), "TD status")
        text = (vendor/"td/check.pnl").read_text()
        check(text[text.index("Pnl Version:"):] == Path("/out/inputs", name+".pnl").read_text(), "placement")
        path = Path("/out", name, "delivery/image.bit")
        if path.exists():
            raw = path.read_bytes()
            native = frames(raw)
            value = int.from_bytes(b"".join(native), "big")
        else:
            check(name == "inverse" and "joint search budget exhausted" in
                  (path.parents[1]/"implement.log").read_text(), "missing native delivery")
            native = None
        transfer = (vendor/"td/design.bit").read_bytes()
        actual = parse(transfer, "yadan_blink")
        target = int.from_bytes(b"".join(actual), "big")
        if name == "base":
            missing = target & ~value
            first = target
            check(missing.bit_count() == (0 if complete else 5), "baseline omissions")

        delta = bitmap([p for i, (p, _) in enumerate(fields) if init >> i & 1])
        if key == 2:
            delta |= bitmap(rows[2:4])
        if track == "all":
            delta |= clock
        check(delta == (target ^ first) and delta.bit_count() == count, "TD frame changes")
        if native is not None:
            check(not (value & ~bitmap(scope)) and not ((value ^ target) & bitmap(scope)), "absolute")
            check(not (value & ~target) and target & ~value == missing, "omission set")
            check((value ^ origin) == delta, "native changes")
            controls(native, key, init)
        if name == "near":
            near = target
        if name == "inverse":
            check((near ^ target).bit_count() == 70, "complements")
        if key == 3:
            check(raw == base, "native restoration")
        controls(actual, key, init)
        if key == 2:
            reject("wrong reset", controls, feedback.corrupt(transfer, [fields[1][0]]), key, init)
            reject("wrong comparison", controls, feedback.corrupt(transfer, [rows[2]]), key, init)
        cells, _ = feedback.project(text, native if native is not None else actual, locate, tables)
        terminal = 5998975 if key == 2 else 5999999
        for lamp in (0, 1):
            check(not feedback.replay(cells, "count", "xumi$sys$release", signature, lamp, terminal, init),
                  "state transition")
        report[name] = dict(td_changed=count, native="delivered" if native is not None else "E_IMPLEMENT",
                            missed=missing.bit_count() if native is not None else None,
                            extra=0 if native is not None else None, absolute=len(scope) if native is not None else None,
                            states=2*feedback.STATES, first_toggle=terminal+1-init)
    print(json.dumps(report, indent=2))


if sys.argv[1] == "produce":
    prepare()
else:
    audit()
