"""Audit complete local traces without exporting their licensed payloads."""
from collections import Counter, deque
from hashlib import sha256
import json
import subprocess
from zlib import crc32

from .build import BASE, BLOB, BLOCKS, OUT, RTL, XUMI, verify, digest
from .reference.__main__ import inputs, conv, bus, stages
from .reference import FEATURE_BASE, WEIGHT_BASE, OUTPUT_BASE, OUTPUT_SIZE


def require(ok, tick, message):
    if not ok:
        raise ValueError(f"tick {tick}: {message}")


def select(addr):
    return 1 << ((addr >> 9)*2 + (addr & 1))


def inspect(path, plain, features, weights):
    """The responder samples requests, then presents replies to the RTL edge."""
    raw = sha256()
    memory = {}
    counters = Counter()
    words, answers, mask = deque(), deque(), deque()
    pending = {"data": deque(), "weight": deque()}
    writes, irq, output = [], [], bytearray(OUTPUT_SIZE)
    config, release, previous, sync = [], None, None, None
    with path.open("rb") as stream:
        for line in stream:
            if not line.startswith(b"N5 "):
                raw.update(line)
                if line.startswith(b"CMD: write_reg "):
                    config.append(tuple(int(x, 16) for x in line.split()[2:]))
                elif b") syncpt " in line:
                    sync = int(line.split(b")")[0][1:])
                continue
            if line.startswith((b"N5 dot ", b"N5 sum ")):
                continue
            _, kind, tick, *other = line.split()
            t = int(tick)
            if kind == b"Q":
                require(previous is None or t == previous+2, t, "discontinuous AXI request trace")
                previous = t
                counters["request_samples"] += 1
                (aw, ardy, aid, alen, address, w, wrdy, last, strobe, data, ar, rrdy, rid, rlen,
                 src, valid, ready, write, reg, value, intr) = (int(i, 16) for i in other)
                if valid and ready and write:
                    writes.append((reg, value))
                    clear = t
                if intr:
                    irq.append(t)
                if ar and rrdy:
                    require(not rlen and rid in (8, 9), t, "read length/id")
                    buf, off = (features, src-FEATURE_BASE) if rid == 8 else (weights, src-WEIGHT_BASE)
                    require(0 <= off <= len(buf)-8 and not off % 8, t, "source address")
                    words.append((rid, int.from_bytes(buf[off:off+8], "little")))
                if aw and ardy:
                    off = address-OUTPUT_BASE
                    require((aid, alen) == (1, 0) and 0 <= off <= OUTPUT_SIZE-8 and not off % 8,
                            t, "store address")
                    require((w, wrdy, last, strobe) == (1, 1, 1, 255), t, "expected full matching W")
                    output[off:off+8] = data.to_bytes(8, "little")
                    answers.append(aid)
                else:
                    require(not (w and wrdy), t, "unexpected W without AW in this workload")
            elif kind == b"R":
                require(t == previous, t, "unpaired response trace")
                counters["response_samples"] += 1
                v, ready, last, rid, data, b, brdy, bid = (int(i, 16) for i in other)
                if v:
                    require(ready and last and words and words.popleft() == (rid, data), t, "read reply")
                    counters["replies"] += 1
                if b:
                    require(brdy and answers and answers.popleft() == bid, t, "write reply")
                    release = t
                    counters["acknowledgements"] += 1
            elif kind == b"mask":
                count, lanes, addr = (int(i, 16) for i in other[1:])
                require(count in (7, 8) and lanes == (1 << count)-1, t, "weight mask")
                mask.append((t+2, addr))
                counters[f"weight_mask_{count}"] += 1
            elif kind == b"bank":
                fields = [int(i, 16) for i in other[1:]]
                for port in (0, 1):
                    idx = port*4
                    enable, addr, data, banks = fields[idx:idx+4]
                    require(banks == (select(addr) if enable else 0), t, "write bank")
                    if enable:
                        memory[addr] = data
                        counters[f"writes_{port}"] += 1
                for name, idx in (("data", 8), ("weight", 12)):
                    enable, addr, valid, data = fields[idx:idx+4]
                    if enable:
                        if name == "weight":
                            require(mask and mask.popleft() == (t, addr), t, "CSC to CBUF address")
                        require(addr in memory, t, "unwritten buffer entry")
                        pending[name].append((t+12, memory[addr]))
                    if valid:
                        queue = pending[name]
                        require(queue and queue.popleft() == (t, data), t, f"CBUF {name} read")
                        counters[name+"_reads"] += 1
            else:
                raise ValueError(f"unknown event {kind}")
    require(raw.hexdigest() == digest(plain), previous, "observation changed upstream event log")
    require(not (words or answers or any(pending.values()) or mask), previous, "incomplete transfer")
    require(len(config) == 160 and writes == config+[(0x403, 1)], previous, "CSB configuration")
    require(counters["request_samples"] == counters["response_samples"] and
            counters["replies"] == 9848 and counters["acknowledgements"] == 336, previous, "coverage")
    require(release < irq[0] <= sync < clear <= irq[-1], previous, "completion order")
    return dict(counters, register_writes=len(config), clear_tick=clear, last_b=release,
                first_irq=irq[0], last_irq=irq[-1], sync=sync, crc=f"{crc32(output):08x}")


def audit():
    verify()
    data, weight = inputs(BASE)
    expected = conv(data, weight)
    require(crc32(expected) == 0x3d870ff3, 0, "independent golden CRC")
    names = [*BLOCKS.values(), "N5Bank", "N5Partial", "N5Cursor",
             "N5ReadData", "N5ReadWeight", "N5Feature"]
    report = dict(trace=digest(BLOB), compiler=digest(XUMI),
                  sv={n: digest(RTL/f"{n}.sv") for n in names},
                  verilator=subprocess.check_output(["verilator", "--version"], text=True).strip(),
                  models={})
    for model, original, joined in (("obs", "plain", "joined"),
                                     ("fpga", "fpga_plain", "fpga_joined")):
        path = BASE/(model+".log")
        plain = BASE/(original+".log")
        transfers = bus(plain, data, weight, expected)
        checks = inspect(path, plain, data, weight)
        require(checks["crc"] == transfers["crc"], 0, "observer vs transactions")
        intermediate = stages(path, data, weight)
        match = model == "fpga"
        require(digest(path) == digest(BASE/(joined+".log")), 0, f"{model} replacement changed events")
        end = plain.read_text().splitlines()[-2:]
        require(end[0] == "done at 175172 ticks" and (end[1] == "*** PASS") == match, 0, "upstream exit")
        if match:
            require(not intermediate["first_cacc"] and not intermediate["final_mismatches"]
                    and not transfers["mismatches"], 0, "FPGA RAM baseline")
        else:
            require(intermediate["first_cacc"]["tick"] == 56904 and transfers["mismatches"] == 939
                    and checks["crc"] == "532dc722", 0, "macro divergence moved")
        report["models"][model] = dict(contract=checks, output=transfers, stages=intermediate,
                                        plain=digest(plain), paired=digest(path), matched=match)
    report["integrations"] = {}
    for name, count in (("extended", 7), ("fetched", 10)):
        local = OUT/name
        paired = digest(BASE/(name+".log"))
        require(paired == report["models"]["fpga"]["paired"], 0, f"{name} altered trace")
        manifest = (local/"VNV_nvdla__verFiles.dat").read_text().splitlines()
        files = {line.split('"')[-2] for line in manifest if line.startswith("S ")}
        selected = ["NV_NVDLA_CSC_wl", "NV_NVDLA_cbuf", "NV_NVDLA_CMAC_CORE_mac",
                    "NV_NVDLA_CACC_CALC_int8", "nv_ram_rws_256x64", "nv_ram_rws_16x272"]
        if name == "fetched":
            selected.extend(["NV_NVDLA_CDMA_dc", "NV_NVDLA_CDMA_wt", "NV_NVDLA_CSC_dl"])
        for path in [*(RTL/(unit+".sv") for unit in names[:count]),
                     *(local/(module+".v") for module in selected)]:
            require(str(path) in files, 0, f"{name} did not load {path.name}")
        report["integrations"][name] = dict(paired=paired, modules=names[:count])
    return report


if __name__ == "__main__":
    from .build import environment
    environment()
    print(json.dumps(audit(), indent=2, sort_keys=True))
