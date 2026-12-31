"""Native two-master DMA system, from CPU reset to the final ROM and RAM scans."""
from dataclasses import dataclass
import json
from pathlib import Path
from types import SimpleNamespace

from ..axi_lite.live import _finish, replay
from ..stage6a.oracle import vectors_text
from . import arbiter, board, cpu, firmware
from .protocol import task
from .generate import materialize

DEFAULT = Path(__file__).resolve().parents[2] / "target/release/xumi"


@dataclass
class Case:
    core: str
    profile: str
    ports: SimpleNamespace
    graph: dict
    args: list
    samples: int

    @property
    def rows(self):
        return self.ports.vectors


def live(work, command, profile):
    def exchange(process, engine):
        rows = []
        def tick(**changes):
            pins = dict(rst=0, inject=int(profile == "retry"), scan=0, scan_addr=0) | changes
            process.stdin.write(json.dumps(dict(inputs=pins))+"\n")
            process.stdin.flush()
            line = process.stdout.readline()
            if not line:
                raise ValueError(f"sample {len(rows)+1}: {process.stderr.read(500)}")
            sample = json.loads(line)
            if sample["sample"] != len(rows)+1:
                raise ValueError("sample out of order")
            rows.append((pins, sample["after"], sample["before"]))
            return sample["before"]

        tick(rst=1)
        for _ in range(15000):
            before = tick()
            if before["trap"] and not before["interrupt"]:
                raise ValueError(f"sample {len(rows)}: synchronous exception at {before['pc']:#x}")
            if before["retire"] and before["wmask"] and before["mem_addr"] == firmware.EXIT:
                if before["pc"] != firmware.FINISH or before["mem_data"] != 1:
                    raise ValueError(f"sample {len(rows)}: firmware failure {before['mem_data']}")
                break
        else:
            raise ValueError(f"{profile}: execution timeout")
        for index in range(256):
            tick(rst=1, scan=1, scan_addr=index)
        _finish(process, engine, len(rows))
        return rows

    return replay(work, command, "interpreter", exchange)


def reference(core, profile):
    """Derive every sample, including the reset-time scan, without executing Xumi."""
    rows = board.trace(core, profile)
    rom, ram = firmware.image(profile), bytearray(firmware.data())
    for pins, _, pre in rows:
        if pins["rst"] or not pre["wr_fire"]:
            continue
        offset = pre["grant_addr"] - firmware.DATA
        if offset % 4 or not 0 <= offset <= len(ram)-4:
            raise ValueError(f"invalid physical write offset {offset}")
        for i, byte in enumerate(pre["wr_data"].to_bytes(4, "little")):
            if pre["wr_strb"] & (1 << i):
                ram[offset+i] = byte
    # The first pre-reset observation retains the CPU and bridge state at exit.
    # Neither memory changes during the scan. Both probes are asynchronous.
    for i in range(0, firmware.SIZE, 4):
        probes = dict(probe_rom=int.from_bytes(rom[i:i+4], "little"),
                      probe_ram=int.from_bytes(ram[i:i+4], "little"))
        rows.append((dict(rows[0][0], scan=1, scan_addr=i//4),
                     rows[0][1] | probes, rows[-1][1] | probes))
    # Keep the deterministic ordering of the simulator's serialized outputs.
    return [(pins, dict(sorted(post.items())), dict(sorted(pre.items())) if pre else None)
            for pins, post, pre in rows]


def prepare(work, core, profile, *, rebuild=False, compiler=None):
    ports, graph, args = materialize(work, core, profile, rebuild=rebuild)
    ports.vectors = reference(core, profile)
    (work/"vectors.jsonl").write_text(vectors_text(ports))
    case = Case(core, profile, ports, graph, args, len(ports.vectors)-firmware.SIZE//4)
    if compiler:
        simulate(work, compiler, case)
    return case


def simulate(work, compiler, case):
    actual = live(work, [compiler, *case.args], case.profile)
    for n, (expected, measured) in enumerate(zip(case.rows, actual, strict=True), 1):
        for side, want, got in zip(("inputs", "after", "before"), expected, measured, strict=True):
            if want == got:
                continue
            if got is None or want is None or got.keys() != want.keys():
                raise ValueError(f"sample {n} {side}: different observation set")
            key = next(k for k in want if want[k] != got[k])
            raise ValueError(f"sample {n} {side} {key}: expected {want[key]}, got {got[key]}")
    return actual


def audit(case, rows):
    """Reconstruct CPU and DMA events and check the complete terminal images."""
    body, scan = rows[:case.samples], rows[case.samples:]
    if len(scan) != firmware.SIZE//4:
        raise ValueError("incomplete memory scan")
    blocks = {"probe_rom": bytearray(), "probe_ram": bytearray()}
    for i, (pins, post, pre) in enumerate(scan):
        if pins != dict(rst=1, inject=int(case.profile == "retry"), scan=1, scan_addr=i):
            raise ValueError(f"invalid scan inputs at {i}")
        # Reset cancels the core's combinational fetch offer at both endpoints.
        # The first pre-edge still names STOP. No bus transfer may escape.
        for edge, addr in ((pre, firmware.STOP if i == 0 else firmware.BASE), (post, firmware.BASE)):
            if (edge["local_req_valid"], edge["local_fetch"], edge["local_addr"],
                    edge["local_write_en"]) != (1, 1, addr, 0):
                raise ValueError(f"scan word {i}: wrong reset offer")
            for k, val in edge.items():
                if val and k != "local_req_valid" and (
                        k.endswith("valid") or k in ("wr_fire", "rd_fire", "retire", "trap", "irq", "grant")):
                    raise ValueError(f"scan word {i}: active {k}")
        for k, data in blocks.items():
            if pre[k] != post[k]:
                raise ValueError(f"scan word {i}: changed {k}")
            data.extend(post[k].to_bytes(4, "little"))
    if blocks["probe_rom"] != firmware.image(case.profile):
        raise ValueError("unexpected boot image")
    program = cpu.audit(body, case.profile)
    grants = arbiter.audit(body, case.profile, bytes(blocks["probe_ram"]))
    transfers = task.check(board._dma_rows(body))
    retry = int(case.profile == "retry")
    if (program["scratch"] != grants["scratch"] or program["irq_count"] != 1+retry
            or transfers["write_errors"] != retry or transfers["done"] != 1
            or transfers["starts"] != 1+retry or transfers["acks"] != 1+retry
            or bool(program["overlap"]) != (case.core == "pipe")):
        raise ValueError("inconsistent instruction, memory or DMA counts")
    return program, grants, transfers


def main():
    import argparse
    import shlex

    from .generate import CORES

    cli = argparse.ArgumentParser(description="Generate a standalone SoC with independently checked vectors.")
    cli.add_argument("core", choices=CORES)
    cli.add_argument("profile", choices=firmware.PROFILES)
    cli.add_argument("directory", type=Path)
    cli.add_argument("--compiler", type=Path, help="also verify with this Xumi executable")
    cli.add_argument("--rebuild", action="store_true", help="rebuild and verify the firmware")
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True) if args.compiler else None
    args.directory.mkdir(parents=True, exist_ok=True)
    if any(args.directory.iterdir()):
        cli.error("expected an empty project directory")
    case = prepare(args.directory, args.core, args.profile, rebuild=args.rebuild, compiler=compiler)
    audit(case, case.rows)
    print(shlex.join(["cd", "--", str(args.directory.resolve())]))
    print(shlex.join([str(compiler or "xumi"), *case.args, "--sim", "vectors.jsonl", "--batch-size", "64"]))


if __name__ == "__main__":
    main()
