"""Independent reference for the R7 pipeline, bridge, shared RAM and DMA."""
from ..mcu.system import lines
from ..r6c import board, firmware as fw, system as soc
from ..stage6a.oracle import vectors_text
from . import DEVICE, HOST, generate
from .model import Cache


class _Cached:
    """Present the cached CPU on the same registered bridge as the plain core."""
    def __init__(self, core, mode):
        self.core, self.mode = core, mode
        self.cache = Cache()

    def upstream(self, pins):
        cpu = self.core.outputs(pins)
        host = {p: cpu[p] for p in board._BUS}
        host["req_data"] = host.pop("wdata")
        return host | {p: self.cache.out[p] for p in DEVICE}

    def outputs(self, pins):
        arch = self.core.outputs(pins)
        cache = {p: self.cache.out["m_"+p] for p in HOST}
        cache.update(wdata=cache.pop("req_data"), size_code=2, strb=15)
        return arch | cache

    def step(self, pins):
        local = self.upstream(pins)
        request = {p: local[p] for p in HOST}
        target = {"m_"+p: pins["rdata" if p == "rsp_data" else p] for p in DEVICE}
        command = local["write_en"] and local["addr"] == 0x200c
        policy = generate.config(self.mode) | dict(
            clean=int(command and local["req_data"] == 1 and self.mode != "stale-dma"),
            invalidate=int(command and local["req_data"] == 2 and self.mode != "stale-cpu"))
        self.cache.step(request | target | policy | dict(rst=pins["rst"]))
        self.core.step(pins | dict(req_ready=local["req_ready"], rsp_valid=local["rsp_valid"],
                                   rsp_error=local["rsp_error"], rdata=local["rsp_data"]))


class _Board(board._Board):
    def __init__(self, mode, profile):
        super().__init__("pipe", profile)
        if mode != "off":
            self.cpu = _Cached(self.cpu, mode)
        self.rom = generate.image(profile)
        self.shared.memory[:] = generate.data()

    def sample(self, pins):
        # Snapshot the bridge-facing pins independently of the CPU-facing pins.
        out = self.observe(pins)
        if not isinstance(self.cpu, _Cached):
            return out, out
        lower = {"lower_"+k[6:]: v for k, v in out.items() if k.startswith("local_")}
        local = self.cpu.upstream(dict(meip=out["meip"], msip=0, mtip=0))
        return out, out | lower | lines("local_", local)


def reference(mode, profile):
    machine = _Board(mode, profile)
    pins = dict(rst=1, inject=int(profile == "retry"), scan=0, scan_addr=0)
    device, pre = machine.sample(pins)
    rows = []
    for n in range(1, 15001):
        machine.advance(pins, device)
        device, post = machine.sample(pins)
        rows.append((pins, post, pre if n > 1 else None))
        if pre["trap"] and not pre["interrupt"]:
            raise ValueError(f"sample {n}: CPU exception at {pre['pc']:#x}")
        if pre["retire"] and pre["wmask"] and pre["mem_addr"] == fw.EXIT:
            want = 4 if mode in generate.NEGATIVE else 1
            if pre["mem_data"] != want or machine.shared.word(fw.EXIT-fw.DATA) != want:
                raise ValueError(f"sample {n}: expected exit {want}, got {pre['mem_data']}")
            break
        pins, pre = dict(pins, rst=0), post
    else:
        raise ValueError(f"{mode}/{profile}: execution timeout")
    for i in range(0, fw.SIZE, 4):
        probes = dict(probe_rom=int.from_bytes(machine.rom[i:i+4], "little"),
                      probe_ram=machine.shared.word(i))
        rows.append((dict(rows[0][0], scan=1, scan_addr=i//4),
                     rows[0][1] | probes, rows[-1][1] | probes))
    return [(ins, dict(sorted(post.items())), dict(sorted(pre.items())) if pre else None)
            for ins, post, pre in rows]


def prepare(work, mode, profile, *, source_root=generate.ROOT):
    ports, graph, args = generate.materialize(work, mode, profile, source_root=source_root)
    ports.vectors = reference(mode, profile)
    (work/"vectors.jsonl").write_text(vectors_text(ports))
    return soc.Case("pipe", profile, ports, graph, args, len(ports.vectors)-fw.SIZE//4)
