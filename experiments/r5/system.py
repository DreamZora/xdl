"""AHB version of the native R6a.2 MCU and dual firmware workload."""
from dataclasses import replace

from ..interrupts.audit import boundaries
from ..stage6a.oracle import vectors_text
from ..stage8b import mcu, system as storage
from . import ahb, capture, generate, model, retirement


def prepare(work, profile, *, rebuild=False, fast=False):
    if profile not in ("irq", "poll"):
        raise ValueError(f"unknown R5 firmware {profile}")
    case = storage.prepare(work, "r6a2", profile, rebuild=rebuild)
    generate.replace(work, case, fast=fast)
    execution = model.trace(case.reference.rom, fast=fast)
    case.samples = len(execution)
    case.ports.vectors = storage._rows(execution, case.reference)
    events = tuple(memory_events(case.rows[:case.samples]))
    case.reference = replace(case.reference, samples=case.samples, events=events)
    (work / "vectors.jsonl").write_text(vectors_text(case.ports))
    return case


def memory_events(rows):
    """Record the memory issue edge from the leaf, not the CPU response edge."""
    for n, (_, _, pins) in enumerate(rows[1:], 2):
        if pins["s0_arvalid"] and pins["s0_arready"]:
            if n == len(rows):
                raise ValueError("missing final ROM response")
            yield mcu.Event(n, "s0", "F", pins["s0_araddr"], 0, rows[n][2]["s0_rdata"], 0)
        if pins["s1_awvalid"] and pins["s1_awready"]:
            yield mcu.Event(n, "s1", "W", pins["s1_awaddr"], pins["s1_wstrb"], pins["s1_wdata"], 0)


IDLE = dict(hready=1, hresp=0, htrans=0, psel=0, penable=0, retire=0, trap=0)
IDLE.update({f"s{i}_{ch}valid": 0 for i in range(3) for ch in ("ar", "aw", "w", "r", "b")})


def idle(sample, pins):
    for name, value in IDLE.items():
        if pins[name] != value:
            raise ValueError(f"sample {sample}: expected idle {name}={value}, got {pins[name]}")


def audit(case, rows):
    """Rebuild the memory contents and source windows independently of the DUT."""
    body, scan = rows[:case.samples], rows[case.samples:]
    if len(scan) != mcu.SIZE // 4 or any(pins["scan"] for pins, _, _ in body):
        raise ValueError("incomplete execution or scan")
    idle(1, body[0][1])
    blocks = {key: bytearray() for key in storage.PROBES}
    for index, (pins, post, pre) in enumerate(scan):
        if pins["rst"] != 1 or pins["scan"] != 1 or pins["scan_addr"] != index:
            raise ValueError(f"invalid reset scan for word {index}")
        idle(case.samples + index + 1, pre)
        idle(case.samples + index + 1, post)
        for pin, block in blocks.items():
            if pre[pin] != post[pin]:
                raise ValueError(f"reset changed {pin} word {index}")
            block.extend(post[pin].to_bytes(4, "little"))
    rom, ram = bytes(blocks["probe_rom"]), bytes(blocks["probe_ram"])
    done, stores = ahb.decode(body)
    retirement.check(body, done, rom[:case.record["firmware"]["image_bytes"]])
    events = tuple(memory_events(body))
    if events != case.reference.events:
        raise ValueError("unexpected leaf memory schedule")
    mcu.replay(replace(case.reference, events=events), rom=rom, final=ram)
    checks = boundaries(body, case.profile == "poll", requests=("htrans",))
    checks.update(ahb.device_audit(body, case.reference.final))
    return capture(body, done, stores, rom=rom, ram=ram), checks


def main():
    import argparse
    from pathlib import Path
    import shlex

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=("poll", "irq"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("--fast", action="store_true", help="return successful responses without buffering")
    args = parser.parse_args()
    args.directory.mkdir(exist_ok=True, parents=True)
    if any(args.directory.iterdir()):
        parser.error("expected an empty output directory")
    case = prepare(args.directory, args.profile, fast=args.fast)
    audit(case, case.rows)
    print(shlex.join(["cd", str(args.directory)]))
    print(shlex.join(["xumi", *case.args, "--sim", "vectors.jsonl", "--batch-size", "64"]))


if __name__ == "__main__":
    main()
