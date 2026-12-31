"""Independent logical words, event checks and synthesis for the public cases."""
import argparse
from collections import Counter
import json
from pathlib import Path
from random import Random
import shutil
from tempfile import TemporaryDirectory

from experiments.iteration.standalone import isolated_run
from experiments.stage78lang.replay import call, compare, require, word
from experiments.stage91.widths.cost import run_xumi
from experiments.stage92.delay import Case
from experiments.stage92.delay.__main__ import hardware, interpreted

HERE = Path(__file__).resolve().parent
STDLIB = HERE.parents[1] / "stdlib"
ROOTS = ["--library-root", "lib", "--library-root", "stdlib"]


def synchronous(top, banks=1, policy=2):
    pixels, typed = top == "line_cache", top in ("routing", "flags", "bitstore")
    width = {"line_cache": 5, "dma": 8, "routing": 8, "flags": 1, "bitstore": 1}[top]
    count = 1 if typed else 3
    incoming = width if pixels else count * width
    outgoing = count * width if pixels else width
    inputs = dict(clk=1, rst=1, we=1, wa=2, wd=incoming, mask=incoming, re=1, ra=2)
    outputs = dict(q=outgoing)
    if top == "routing":
        outputs["drop"] = 1
    elif not typed:
        inputs["lane"] = 2
    params = {} if typed else dict(BANKS=banks, POLICY=policy)
    full = (1 << incoming) - 1
    rng = Random(132)
    # A list of logical lanes, no banking or bypass registers.
    table = [[None] * count for _ in range(3)]
    rows, stats = [], Counter()
    q = None

    def pins_out():
        if q is None:
            return {pin: "x" * size for pin, size in outputs.items()}
        value = dict(q=word(q, outgoing))
        if top == "routing":
            value["drop"] = str(int(q < 128 or q % 16 >= 8))
        return value

    def cycle(rst, we, wa, wd, mask, re, ra, lane):
        nonlocal q
        pins = dict(clk=0, rst=rst, we=we, wa=wa, wd=wd, mask=mask, re=re, ra=ra)
        if not typed:
            pins["lane"] = lane
        rows.append((pins, pins_out()))
        old = [row.copy() for row in table]
        if not rst and we and wa < 3 and (not pixels or lane < count) and mask:
            stats["writes"] += 1
            if re and wa == ra:
                stats["same_row"] += 1
            for bit in range(incoming):
                if mask >> bit & 1:
                    i, k = divmod(bit, width)
                    index = lane if pixels else i
                    prior = table[wa][index] or 0
                    table[wa][index] = (prior & ~(1 << k)) | (((wd >> bit) & 1) << k)
        if rst:
            q = 0
        elif not re:
            stats["held"] += 1
        elif ra == 3 or (not pixels and lane >= count):
            stats["invalid_read"] += 1
            q = 0
        else:
            values = (old if policy == 1 else table)[ra]
            q = sum(v << (i * width) for i, v in enumerate(values)) if pixels else values[lane]
        rows.append((dict(pins, clk=1), pins_out()))

    cycle(1, 1, 0, full, full, 1, 0, 0)
    for a in range(3):
        for lane in range(count if pixels else 1):
            cycle(0, 1, a, rng.getrandbits(incoming), full, 0, a, lane)
    for i in range(256):
        cycle(int(i % 61 == 54), int(i % 5 != 4), i % 4, rng.getrandbits(incoming),
              rng.choice([0, full, rng.getrandbits(incoming)]), int(i % 7 != 2),
              (i // 4) % 4, 0 if typed else (i // 16) % 4)
    for i in range(9):
        cycle(0, 0, 0, 0, 0, 1, i // 3, i % count)
    return Case(f"{top}-{banks}-{policy}", top, (HERE/f"{top}.xum").read_text(),
                inputs, outputs, params, rows, dict(stats), notice=not typed)


def coefficients():
    top = "coefficients"
    widths = dict(clk=1, clear=1, enable=1, addr=3, cfg_clk=1, cfg_rst=1,
                  update=1, row=2, pair=10, mask=10)
    rows, stats = [], Counter()
    store = [None] * 6
    q = "xxxxx"
    rng = Random(1325)
    for i in range(270):
        row = (i - 1) % 4
        addr = (i // 4) % 8
        # Return clocks to inactive levels, then advance either clock or both.
        rd = i == 0 or (i > 3 and i % 5 != 1)
        wr = i < 4 or (i < 260 and i % 7 != 2)
        mask = 1023 if i < 4 else rng.getrandbits(10)
        read_reset = i in (0, 76, 161)
        write_reset = i in (0, 111, 163)
        enable = int(i % 11 != 10)
        update = int(not (rd and enable and addr // 2 == row))
        data = rng.getrandbits(10)
        pins = dict(clk=1, clear=int(not read_reset), enable=enable, addr=addr,
                    cfg_clk=0, cfg_rst=int(write_reset), update=update, row=row,
                    pair=data, mask=mask)
        rows.append((pins, {"value": q}))
        if rd and read_reset:
            q = "00000"
        elif rd and enable:
            stats["reads"] += 1
            q = word(store[addr] if addr < 6 else 0, 5)
        if wr and update and row < 3 and mask and not write_reset:
            stats["writes"] += 1
            for lane in (0, 1):
                k = row * 2 + lane
                use = mask >> (5 * lane) & 31
                store[k] = ((store[k] or 0) & ~use) | ((data >> (5 * lane)) & use)
            if rd and enable and not read_reset:
                stats["simultaneous"] += 1
        rows.append((dict(pins, clk=int(not rd), cfg_clk=int(wr)), {"value": q}))
    return Case(top, top, (HERE/f"{top}.xum").read_text(), widths, dict(value=5),
                {}, rows, dict(stats))


def exercise(compiler, job):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        cmd = [compiler, HERE/f"{job.top}.xum", "--library-root", HERE/"lib",
               "--library-root", STDLIB]
        for key, value in job.params.items():
            cmd.extend(["-P", f"{key}={value}"])
        fault = compare(job.rows, interpreted(work, cmd, job))
        require(not fault, (job.name, fault))
        report = json.loads(run_xumi(work, compiler, "memory", *cmd[1:], notice=job.notice))
        require(len(report["banks"]) == job.params.get("BANKS", 1), report)
        require(report["ram_bits"] == dict(line_cache=45, dma=72,
                    routing=24, coefficients=30, flags=3, bitstore=3)[job.top], report)
        if job.top in ("bitstore", "flags"):
            bank, = report["banks"]
            require(bank["word"] == {"type": "bit"} and bank["write"]["mask_bits"] == 1, bank)
        for fmt, language in (("sv", "-g2012"), ("v", "-g2005")):
            source = run_xumi(work, *cmd, "--emit", fmt, notice=job.notice)
            (work/"unit").write_text(source)
            call(work, "iverilog", language, "-tnull", "-s", job.top, "unit")
        return dict(events=len(job.rows), **job.counts,
                    state={k: report[k] for k in ("ram_bits", "read_register_bits", "register_bits")},
                    costs=hardware(work, cmd, job))


def isolated(compiler):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name in ("routing", "dual_capture"):
            for ext in ("xum", "jsonl"):
                shutil.copy(HERE/f"{name}.{ext}", root)
        shutil.copy(HERE/"line_cache.xum", root)
        for name in ("arbitrated", "dual_port"):
            shutil.copy(HERE/"physical"/f"{name}.xum", root)
        shutil.copytree(HERE/"lib", root/"lib")
        shutil.copytree(STDLIB/"std", root/"stdlib/std")
        run = isolated_run(root, compiler)
        run("memory", "routing.xum", error="E_IMPORT")
        report = json.loads(run("memory", "routing.xum", *ROOTS))
        bank, = report["banks"]
        require(bank["word"]["layout"]["name"] == "Route" and bank["width"] == 8, bank)
        expect = run("routing.xum", *ROOTS, "--sim", "routing.jsonl")
        require(json.loads(expect.splitlines()[-1])["checked"] == 6, expect)
        bank, = json.loads(run("memory", "dual_capture.xum"))["banks"]
        require(bank["read"]["control"]["clock"] == "rc" and
                bank["write"]["control"]["clock"] == "wc", bank)
        for fmt in ("sv", "v", "rtlil", "gates"):
            for top in ("routing", "dual_capture"):
                require(run(f"{top}.xum", *ROOTS, "--emit", fmt), (top, fmt))
        for name, writers in (("arbitrated", 1), ("dual_port", 2)):
            info = json.loads(run("memory", f"{name}.xum"))
            groups = info["shared_write_buses"]
            require(len(groups) == writers and all(len(g) == 2 for g in groups), info)
            require(info["ram_bits"] == writers * 8192, info)
        run("memory", "line_cache.xum", *ROOTS, "-P", "BANKS=2", error="E_DIV")
        edits = [json.dumps(dict(version=1, top="line_cache.xum", library_roots=["lib", "stdlib"],
                                 params=dict(BANKS=b), emit=["ir", "sv", "v", "rtlil", "gates"]))
                 for b in (1, 3, 2, 1)]
        result = run("--session-v1", data=("\n".join(edits) + "\n").encode(), status=1)
        replies = list(map(json.loads, result.splitlines()))
        require(replies[2]["diagnostic"]["code"] == "E_DIV", replies[2])
        for i in (0, 1, 3):
            cold = json.loads(run("--session-v1", data=(edits[i] + "\n").encode()))
            require(replies[i]["artifacts"] == cold["artifacts"], ("edit", i))
        require(replies[0]["artifacts"] == replies[3]["artifacts"], "bank recovery")
        cmd = ("dual_capture.xum", "--events", "dual_capture.jsonl")
        recovered = run(*cmd)
        require(json.loads(recovered.splitlines()[-1])["checked"] == 8, recovered)
        source = root/"dual_capture.xum"
        text = source.read_text()
        source.write_text(text.replace("read_disjoint", "read_old"))
        run(*cmd, error="E_CDC")
        source.write_text(text)
        require(run(*cmd) == recovered, "reader recovery")
        return dict(typed_samples=6, mixed_events=8, bank_edits=4, recovered=True)


def main(compiler):
    jobs = [synchronous(name, banks, policy)
            for name in ("line_cache", "dma") for banks in (1, 3) for policy in (1, 2)]
    jobs.extend((synchronous("routing"), synchronous("flags"), coefficients()))
    return dict(isolated=isolated(compiler), runs={job.name: exercise(compiler, job) for job in jobs})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    print(json.dumps(main(parser.parse_args().compiler.resolve(strict=True)), sort_keys=True, indent=2))
