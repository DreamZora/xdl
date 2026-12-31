"""Native MCU with a single core swap, observed at the R5 bus and device boundaries."""
from dataclasses import replace
import json

from .. import r5
from ..interrupts import bus as devices
from ..interrupts.audit import boundaries
from ..mcu import bridge, replay
from ..mcu.audit import EXIT, ROM, _accesses, _compare, _equal, _transactions
from ..r5 import ahb, generate, retirement
from ..r5.system import IDLE, memory_events
from ..stage5.runner import edit
from ..stage6a.oracle import vectors_text
from ..stage8b import mcu, system as storage
from . import board


def prepare(work, bus, profile, *, rebuild=False):
    if bus not in board.BUSES or profile not in ("poll", "irq"):
        raise ValueError(f"unknown firmware or bus {profile}/{bus}")
    case = storage.prepare(work, "r6a2", profile, rebuild=rebuild)
    if bus != "axi":
        generate.replace(work, case, fast=bus == "fast")
    wrapper = "CoreAxi" if bus == "axi" else "CoreAhb"
    path = work / f"{wrapper}.xdl"
    path.write_text(edit(path.read_text(), "inst cpu = IrqCore32(", "inst cpu = PipeCore32("))
    (work / "IrqCore32.xdl").unlink()
    core = storage.EXAMPLES / "rv32" / "PipeCore32.xdl"
    (work / core.name).write_bytes(core.read_bytes())
    case.graph["PipeCore32"] = case.graph.pop("IrqCore32")
    case.graph[wrapper] = dict(case.graph[wrapper], cpu="PipeCore32")
    manifest = work / "project.json"
    config = json.loads(manifest.read_bytes())
    sources = replay.files(work)
    _equal("MCU sources", set(sources), {name.split("$")[0]+".xdl" for name in case.graph})
    top = case.ports.name
    config.update(top=top, sources=sources,
                  libraries=sorted(p.stem for p in work.glob("*.xdl") if p.stem != top))
    manifest.write_text(json.dumps(config, indent=2, sort_keys=True)+"\n")
    case.record = dict(case.record, bus=bus)
    case.args = replay.command(work, top)
    for key, path in storage.IMAGES.items():
        case.args.extend(["--image", f"{key}={path}"])
    execution = board.trace(case.reference.rom, bus)
    case.samples = len(execution)
    case.ports.vectors = storage._rows(execution, case.reference)
    case.reference = replace(case.reference, samples=case.samples,
                             events=tuple(memory_events(case.rows[:case.samples])))
    (work / "vectors.jsonl").write_text(vectors_text(case.ports))
    return case


def scan_memory(case, rows):
    body, scan = rows[:case.samples], rows[case.samples:]
    _equal("memory scan", len(scan), mcu.SIZE // 4)
    if any(pins["scan"] for pins, _, _ in body):
        raise ValueError("scan during execution")
    blocks = {key: bytearray() for key in storage.PROBES}
    for index, (pins, post, pre) in enumerate(scan):
        label = f"scan word {index}"
        _equal(label, (pins["rst"], pins["scan"], pins["scan_addr"]), (1, 1, index))
        for view in (pre, post):
            for key, value in view.items():
                if key in IDLE or key.endswith("valid"):
                    _equal(f"{label} {key}", value, IDLE.get(key, 0))
        for key, block in blocks.items():
            _equal(f"{label} {key}", pre[key], post[key])
            block.extend(post[key].to_bytes(4, "little"))
    rom, ram = bytes(blocks["probe_rom"]), bytes(blocks["probe_ram"])
    events = tuple(memory_events(body))
    if events != case.reference.events:
        raise ValueError("unexpected leaf memory schedule or data")
    mcu.replay(replace(case.reference, events=events), rom=rom, final=ram)
    return rom, ram


def _axi(body, done, ram):
    cpu = list(done.values())
    leaves = {k: list(_transactions(k, body)) for k in ("s0", "s1", "s2")}
    _compare("ROM", leaves["s0"], (t for t in cpu if t[0] == "F"))
    _compare("RAM", leaves["s1"], (t for t in cpu if EXIT <= t[1] < EXIT+mcu.SIZE))
    _compare("MMIO", leaves["s2"], (t for t in cpu if 0x1000 <= t[1] < 0x2000))
    _equal("all requests routed", sum(map(len, leaves.values())), len(cpu))
    events = list(_accesses(body))
    _compare("s2 to APB", leaves["s2"], (t for _, t in events))
    return dict(apb=bridge.check_apb(body), devices=devices._devices(body, events, 0x1000),
                ram_sha256=devices._ram(leaves["s1"], ram, cpu),
                ports=dict(m0=len(cpu), m1=0, **{k: len(v) for k, v in leaves.items()}))


def _issues(body, axi):
    """The registered local bridge presents a fresh address one edge after acceptance.

    In these six runs there is no backpressure on the *address* channel. Fail
    on a wait rather than confusing address acceptance with the local issue.
    """
    for n, (_, _, pre) in enumerate(body[1:], 2):
        if axi:
            for ch in ("ar", "aw"):
                if pre[f"m0_{ch}valid"]:
                    _equal(f"sample {n} {ch}ready", pre[f"m0_{ch}ready"], 1)
                    yield n-1, pre[f"m0_{ch}addr"], ch == "aw"
        elif pre["htrans"]:
            _equal(f"sample {n} hready", pre["hready"], 1)
            yield n-1, pre["haddr"], bool(pre["hwrite"])


def project(body, done, rom, axi):
    """Remove only fully matched, wrong-path instruction reads from the useful trace."""
    useful = {}
    discarded, overlaps, required = [], [], []
    for n, (_, _, pre) in enumerate(body[1:], 2):
        if (pre["retire"] and pre["insn"] & 127 in (0x37, 0x17, 0x33, 0x13, 0x63, 0x6f, 0x67)
                and ROM <= pre["pc"] < ROM+mcu.SIZE-4):
            required.append(n)
    last = 1
    for (issue, address, write), (response, transfer) in zip(_issues(body, axi), done.items(), strict=True):
        label = f"sample {issue}..{response}"
        if not last < issue < response-1:
            raise ValueError(f"{label}: overlapping or unpaired request")
        last = response
        op = transfer[0]
        _equal(label + " address", (address, write), (transfer[1], op == "W"))
        if op == "F":
            if address % 4 or not ROM <= address < ROM+mcu.SIZE:
                raise ValueError(f"{label}: invalid instruction read")
            offset = address - ROM
            _equal(label + " ROM", transfer[2:], (0, int.from_bytes(rom[offset:offset+4], "little"), 0))
        pre = body[issue-1][2]
        if pre["retire"]:
            overlaps.append(issue)
            _equal(label + " sequential prefetch", (op, address), ("F", pre["pc"]+4))
            interrupt = body[issue][2]["interrupt"]
            if interrupt or address != pre["next_pc"]:
                discarded.append(dict(issue=issue, response=response, address=address,
                                      reason="interrupt" if interrupt else "redirect"))
                continue
        useful[response] = transfer
    _equal("retire and prefetch", overlaps, required)
    return useful, dict(overlap=len(overlaps), discarded=discarded)


def _retired(body, useful, image):
    """Reconstruct each retired instruction from the firmware and preceding transfers."""
    regs, pending = [0]*32, []
    for n, (_, _, pre) in enumerate(body[1:], 2):
        label = f"sample {n}"
        _equal(label + " fault", pre["fault"], 0)
        if n in useful:
            pending.append(useful[n])
        if not pre["retire"] and not pre["trap"]:
            for pin in ("rd_we", "csr_read", "csr_write", "rmask", "wmask", "interrupt"):
                _equal(f"{label} {pin} without retirement", pre[pin], 0)
            continue
        if n in useful:
            raise ValueError(f"{label}: unexpected simultaneous response and retirement")
        before = tuple(regs)
        expected = devices.retired_accesses(n, pre, image, regs)
        if pre["retire"]:
            retirement._commit(label, pre, before)
        _equal(label + " completed accesses", pending, expected)
        pending.clear()
        if n == len(body):
            _equal("exit store", expected[-1:], [("W", EXIT, 15, 1, 0)])
    _equal("committed exit", body[-1][2]["retire"], 1)


def audit(case, rows):
    body = rows[:case.samples]
    rom, ram = scan_memory(case, rows)
    axi = case.record["bus"] == "axi"
    if axi:
        done, stores = r5.axi(body), r5.axi_stores(body)
        checks = _axi(body, done, ram)
        requests = ("m0_arvalid", "m0_awvalid", "m0_wvalid")
    else:
        done, stores = ahb.decode(body)
        checks = ahb.device_audit(body, ram)
        requests = ("htrans",)
    checks.update(boundaries(body, case.profile == "poll", requests=requests))
    useful, activity = project(body, done, rom, axi)
    _retired(body, useful, rom[:case.record["firmware"]["image_bytes"]])
    return r5.capture(body, useful, stores, rom=rom, ram=ram), checks | activity


def main():
    import argparse
    from pathlib import Path
    import shlex

    cli = argparse.ArgumentParser(description="Materialize a standalone R6b project and print its replay command.")
    cli.add_argument("bus", choices=board.BUSES)
    cli.add_argument("profile", choices=("poll", "irq"))
    cli.add_argument("directory", type=Path)
    cli.add_argument("--compiler", type=Path, help="path to the Xumi binary, default xumi from PATH")
    cli.add_argument("--rebuild", action="store_true", help="rebuild and verify the firmware")
    args = cli.parse_args()
    compiler = str(args.compiler.resolve(strict=True)) if args.compiler else "xumi"
    args.directory.mkdir(exist_ok=True, parents=True)
    if any(args.directory.iterdir()):
        cli.error("expected an empty output directory")
    case = prepare(args.directory, args.bus, args.profile, rebuild=args.rebuild)
    audit(case, case.rows)
    print(shlex.join(["cd", "--", str(args.directory.resolve())]))
    print(shlex.join([compiler, *case.args, "--sim", "vectors.jsonl", "--batch-size", "64"]))


if __name__ == "__main__":
    main()
