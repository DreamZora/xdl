"""Compare the same reader contract on replicated RAM and a small register table."""
import argparse
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from experiments.rtl_map.audit import require
from experiments.stage7a.runner import check_ports, invoke, success
from experiments.stage8b.simulation.trace import compare, stimuli
from experiments.stage8b.storage.rtl import bits
from experiments.stage13.hardware import logic
from experiments.stage33b.__main__ import run
from experiments.stage39c.hardware import bench, pack, READ

from .change import switches
from .oracle import arbitration, dimensions, vectors


HERE = Path(__file__).resolve().parent
SIZES = ((1, 1, 1), (2, 3, 3), (2, 8, 4), (3, 5, 7))


def args(compiler, name, r, w, d, policy):
    cmd = [compiler, name + ".xum", "-P", f"R={r}", "-P", f"W={w}", "-P", f"D={d}",
           "-P", f"POLICY={policy}"]
    if name == "bank":
        cmd.extend(["--library-root", "lib"])
    return cmd


def project(root, path):
    family = "std" if (root / "std/memory.xum").exists() else "trial"
    copytree(root, path / "lib")
    top = (HERE / "bank.xum").read_text().replace("import trial.memory", f"import {family}.memory")
    (path / "bank.xum").write_text(top)
    (path / "registers.xum").write_text((HERE / "registers.xum").read_text())
    return family


def check_model(work, cmd, rows, outputs):
    (work / "events").write_text(stimuli(rows))
    text = success(invoke(work, cmd, "--events", "events", "--known-bits"))
    return compare(rows, outputs, text)


def exercise(work, compiler, name, r, w, d, policy, rows):
    ports = dimensions(r, w, d)
    outputs = dict(q=r*w)
    cmd = args(compiler, name, r, w, d, policy)
    if name == "bank":
        graph = json.loads(success(invoke(work, cmd, "--emit", "ir")))
        top = graph["definitions"]["bank"]["instances"]["table"]
        fanout = graph["definitions"][top["definition"]]["instances"]
        copies = [v["definition"] for k, v in fanout.items() if k.startswith("copy$gen$")]
        require(len(copies) == r and len(set(copies)) == 1, "replication topology")
        ram = graph["definitions"][copies[0]]["memories"]["words"]
        require((ram["width"], ram["depth"], ram["read"]["mode"], ram["read"]["latency"])
                == (w, d, "read_old", 1), "underlying RAM contract")

    return replay(work, cmd, name, ports, outputs, rows)


def replay(work, cmd, name, ports, outputs, rows):
    diff = check_model(work, cmd, rows, outputs)
    require(not diff, (cmd, diff))
    (work / "tb.sv").write_text(bench(SimpleNamespace(top=name, inputs=ports, outputs=outputs)))
    (work / "pins.txt").write_text("".join(pack(ports, row["inputs"]) + "\n" for row in rows))
    expected = [phase + " " + "".join(bits(row[phase][pin], width) for pin, width in outputs.items())
                for idx, row in enumerate(rows) for phase in ("before", "after")
                if phase == "after" or idx]
    costs = {}
    for target, reader in {**READ, "gates": "read_rtlil source"}.items():
        (work / "source").write_text(success(invoke(work, cmd, "--emit", target)))
        mode = "-g2012" if target == "sv" else "-g2005"
        direct = target in ("rtlil", "gates")
        script = (f"{reader}; hierarchy -check -top {name}; proc; check -assert; "
                  "write_verilog -noattr raw.v; synth -flatten -noabc; check -assert; "
                  "write_json mapped.json; write_verilog -noattr mapped.v")
        run(work, "yosys", "-qp", script)
        for source in ("raw.v" if direct else "source", "mapped.v"):
            run(work, "iverilog", mode, "-tnull", "-s", name, source)
            run(work, "iverilog", mode, "-s", "tb", "-o", "check", source, "tb.sv")
            actual = run(work, "vvp", "check").splitlines()
            require(len(actual) == len(expected), "missing samples")
            for i, (value, want) in enumerate(zip(actual, expected, strict=True)):
                require(value == want, (cmd, target, source, i, value, want))
        module = json.loads((work / "mapped.json").read_text())["modules"][name]
        check_ports(module, dict(clk=1, **ports), outputs)
        costs[target] = logic(module)
    return costs


def main(compiler, root):
    result = {}
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        family = project(root, work)
        for r, w, d in SIZES:
            for policy in (1, 2):
                rows, counts = vectors(r, w, d, policy)
                name = f"{r}x{w}x{d}_{policy}"
                stats = dict(cycles=len(rows), counts=counts)
                for impl in ("bank", "registers"):
                    stats[impl] = exercise(work, compiler, impl, r, w, d, policy, rows)
                result[name] = stats
        for file in ("unsafe_clock.xum", "dual_client.xum"):
            text = (HERE / file).read_text().replace("import trial.memory", f"import {family}.memory")
            (work / file).write_text(text)
        cmd = [compiler, "dual_client.xum", "--library-root", "lib"]
        inputs = dict(rst=1, re=2, raddr=4, requests=2, addresses=4, data=16, masks=16)
        rows, counts = arbitration()
        costs = replay(work, cmd, "dual_client", inputs, dict(grant=2, q=16), rows)
        result["dual_client"] = dict(cycles=len(rows), counts=counts, costs=costs)
        cdc = invoke(work, [compiler, "unsafe_clock.xum", "--library-root", "lib"], "--emit", "sv")
        require(cdc.returncode == 1 and "E_CDC: offer belongs to sender" in cdc.stderr
                and "table.we" in cdc.stderr and not cdc.stdout, cdc.stderr)
        result["cross_domain"] = cdc.stderr.split("offer")[0].strip()
        result["edits"] = switches(work, compiler, family)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--library-root", type=Path, default=HERE / "lib")
    opts = parser.parse_args()
    print(json.dumps(main(opts.compiler.resolve(strict=True), opts.library_root.resolve(strict=True)),
                     indent=2, sort_keys=True))
