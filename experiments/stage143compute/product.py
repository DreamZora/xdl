"""Check both dynamic products without synthesizing a pair of 512-bit multipliers."""
import json
from operator import and_, xor

from experiments.stage13.cases import Case
from experiments.stage46h import products
from experiments.stage50hw.wide import packed
from experiments.stage78lang.replay import bench, call, require
from experiments.stage92.mask.clients import pack
from experiments.stage92.mask.replay import FORMATS, gate_cost, simulate


def cases():
    for a, b in ((129, 7), (512, 512)):
        case = products(a, b)
        rows = [dict(inputs=pins, expect=result) for pins, result in case.vectors]
        yield case.inputs, case.outputs, rows


def direct_gates(source, inputs, outputs, rows):
    """Read only the scalar, topologically ordered RTLIL emitted for product.xum.

    As in stage50hw.wide, each wire packs all test cases. Here a cell is
    evaluated immediately to avoid materializing a second, million-cell graph.
    """
    mask = (1 << len(rows)) - 1
    ops = {
        "$_AND_": ("AB", and_),
        "$_XOR_": ("AB", xor),
        "$_NOT_": ("A", lambda a: a ^ mask),
        "$_MUX_": ("SAB", lambda s, a, b: a ^ (s & (a ^ b))),
    }
    constants = {"1'0": 0, "1'1": mask}
    buses = {
        "\\" + name: [sum(((r["inputs"][name] >> j) & 1) << i for i, r in enumerate(rows))
                      for j in range(width)] for name, width in inputs.items()
    }
    gates = []
    widths = {}

    def wire(name):
        require(name.startswith("$xumi$w") and name[6:].isdigit(), name)
        return gates[int(name[6:])]

    with source.open() as lines:
        require(next(lines).split() == ["module", r"\product"], "unexpected module")
        for i, (name, width) in enumerate((inputs | outputs).items(), 1):
            direction = "input" if name in inputs else "output"
            require(next(lines).split() == ["wire", "width", str(width), direction, str(i),
                                            "\\" + name], name)
            widths["\\" + name] = width
        for line in lines:
            fields = line.split()
            if fields == ["end"]:
                require(not lines.read(), "trailing RTLIL")
                break
            if fields[0] == "connect":
                _, target, *rhs = fields
                require(target not in buses, target)
                if rhs[0] == "{":
                    require(rhs[-1] == "}", rhs)
                    product = [wire(name) for name in reversed(rhs[1:-1])]
                else:
                    alias, = rhs
                    product = buses[alias]
                require(len(product) == widths[target], target)
                buses[target] = product
                continue
            require(fields[:2] == ["wire", "width"], fields)
            _, _, width, target = fields
            if width != "1":
                require(target not in widths, target)
                widths[target] = int(width)
                continue
            require(target == f"$xumi$w{len(gates)}", target)
            kind, op, _ = next(lines).split()
            require(kind == "cell", kind)
            pins, evaluate = ops[op]
            args = []
            for pin in pins:
                connect, key, name, *index = next(lines).split()
                require(connect == "connect" and key == "\\" + pin, key)
                if index:
                    bit, = index
                    require(bit.startswith("[") and bit.endswith("]") and bit[1:-1].isdigit(), bit)
                    args.append(buses[name][int(bit[1:-1])])
                else:
                    args.append(constants[name] if name in constants else wire(name))
            require(next(lines).split() == ["connect", r"\Y", target], target)
            require(next(lines).strip() == "end", op)
            gates.append(evaluate(*args))
        else:
            raise ValueError("unterminated RTLIL module")
    for i, row in enumerate(rows):
        for port in outputs:
            bits = buses["\\" + port]
            got = sum(((lane >> i) & 1) << j for j, lane in enumerate(bits))
            want = row["expect"][port]
            require(got == want, ("gates", i + 1, port, got, want))
    return len(gates)


def hardware(work, compiler, inputs, outputs, rows):
    params = dict(A=inputs["a"], B=inputs["b"])
    commands = [compiler, "product.xum", "-P", f'A={params["A"]}', "-P", f'B={params["B"]}']
    case = Case("product", params, inputs, outputs, [(r["inputs"], r["expect"]) for r in rows])
    (work / "bench.v").write_text(bench(inputs, outputs, "product", len(rows)))
    (work / "rows.txt").write_text("".join("".join(pack(r["inputs"], inputs)) + "\n" for r in rows))
    report = dict(raw=[], synthesized={})
    for fmt, read in FORMATS.items():
        if fmt == "gates":
            call(work, *commands, "--emit", fmt, "--no-source-comments", "-o", "direct.il")
            report["direct_cells"] = direct_gates(work / "direct.il", inputs, outputs, rows)
        if params == dict(A=129, B=7):
            cost, (source, _) = gate_cost(work, commands, case.name, fmt, inputs, outputs)
            mapped = json.loads((work / "generic.json").read_bytes())["modules"][case.name]
            packed(mapped, case)
            report["synthesized"][fmt] = cost
        elif fmt == "gates":
            report["raw"].append(fmt)
            continue
        else:
            source = "dut." + fmt
            (work / source).write_text(call(work, *commands, "--emit", fmt))
            if fmt == "rtlil":
                call(work, "yosys", "-qp", f"{read} {source}; hierarchy -check -top product; "
                     "check -assert; write_verilog -noattr raw.v")
                source = "raw.v"
        observations = simulate(work, source, case.name)
        for i, (got, row) in enumerate(zip(observations, rows, strict=True), 1):
            want = pack(row["expect"], outputs)
            require(got.split() == want, (fmt, source, i, got, want))
        report["raw"].append(fmt)
    return report
