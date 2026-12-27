"""Schedule the audited R3 commitments without a CPU model or DUT trace."""
from hashlib import sha256
import json
from pathlib import Path

from ...interrupts import local
from ...rv32.contract import BASE
from ...rv32.core.oracle import Memory, request, retirement
from ...rv32.isa import cases
from ...rv32.isa.__main__ import programs

ARCHIVE = Path(__file__).resolve().parents[3] / "docs/measurements/rv32-r3.json"
QUIET = dict.fromkeys(local.OUTPUTS, 0) | local.RESET
INPUTS = dict.fromkeys(local.INPUTS, 0)
# Extra cycles before acceptance and response, error on discarded fetch.
PROFILES = {
    "fast": (0, 0, False),
    "held": (2, 3, True),
    "wait21": (0, 21, False),
    "wait22": (0, 22, False),
    "late": (0, 32, False),
}


def workloads(work, linker):
    archive = json.loads(ARCHIVE.read_text())
    inputs, info, _, counts = programs(work, linker, None)
    if (counts != archive["retirements_per_instruction"] or len(counts) != 38
            or info.keys() != archive["programs"].keys()):
        raise ValueError("R3 instruction or program inventory changed")
    for name, fields in info.items():
        for key, value in fields.items():
            if value != archive["programs"][name][key]:
                raise ValueError(f"R3 {name} changed: {key}")
    failures = list(cases.stops())
    if {c.name for c in failures} != {k for k, v in archive["cases"].items() if v["fault"]}:
        raise ValueError("R3 stop inventory changed")
    for case in failures:
        want = archive["cases"][case.name]
        if (case.fault, len(case.commits), sha256(case.image).hexdigest()) != (
                want["fault"], want["commits"], want["ram_sha256"]):
            raise ValueError(f"R3 stop changed: {case.name}")
    return [c for c in inputs if not c.seed] + failures, counts


def exception(case):
    """Translate the R3 stopping points into M-only trap observations."""
    pc = case.commits[-1].next_pc if case.commits else BASE
    word = cases.STOPS[case.name][1]
    if case.fault == 1:  # illegal instruction
        cause, value = 2, word
    elif case.fault == 2:
        cause, value = 0, BASE + (14 if case.name == "jalr_align" else 2)
    elif case.fault == 3:
        cause = 4 if case.name.startswith("l") else 6
        value = BASE + (1 if case.name[1] == "h" else 2)
    elif case.fault == 4:
        cause, value = 1, pc
    elif case.fault == 5:
        cause = 7 if case.failed_request["write_en"] else 5
        value = case.failed_request["addr"]
    elif case.fault == 6:  # ECALL
        cause, value = 11, 0
    elif case.fault == 7:  # EBREAK
        cause, value = 3, pc
    else:
        raise ValueError(case.name)
    return dict(trap=1, pc=pc, insn=word), dict(mepc=pc, mcause=cause, mtval=value)


def phases(case, pipe):
    """Before-edge states at zero wait. The final offer is visible only."""
    success = [retirement(c) for c in case.commits]
    if case.fault:
        trap, saved = exception(case)
        success.append(trap)
    fetched = False
    for event in success:
        pc = event["pc"]
        if not fetched:
            yield request(pc, fetch=1)
            yield dict(rsp_ready=1)
        fetched = False
        if not pipe and not (event.get("trap") and case.fault == 4):
            yield {}  # Original IrqCore32 decode and execute cycles.
            yield {}
        if event.get("trap"):
            if case.failed_request:
                yield case.failed_request
                yield dict(rsp_ready=1)
            elif pipe and case.fault != 4:
                yield {}  # Local rejection in EX.
            yield trap
            yield request(BASE, fetch=1) | saved
            return
        mask = event["rmask"] or event["wmask"]
        if mask:
            store = int(bool(event["wmask"]))
            yield request(event["mem_addr"], write=store, mask=mask,
                          value=event["mem_data"] if store else 0)
            yield dict(rsp_ready=1)
        op = event["insn"] & 127
        if pipe and op in (0x13, 0x17, 0x33, 0x37, 0x63, 0x67, 0x6f) and BASE <= pc < BASE+1020:
            # A branch with an unexpected target also pays the full response.
            offered = request(pc+4, fetch=1)
            yield event | {k: v for k, v in offered.items() if v}
            yield dict(rsp_ready=1)
            fetched = event["next_pc"] == pc+4
        else:
            yield event
    # All five successful programs finish with the acknowledged exit store.
    if fetched or case.commits[-1].memory != ("W", BASE+0xf00, 15, 1):
        raise ValueError(f"{case.name}: expected serializing exit")
    yield request(case.commits[-1].next_pc, fetch=1)


class Port(Memory):
    """Keep R3 byte lanes, invalid input noise and error policy, fix wait costs."""

    def __init__(self, case, profile):
        self.request_wait, self.response_wait, self.poison = PROFILES[profile]
        self.discard = False
        super().__init__(case)

    def delay(self):
        return self.request_wait if self.pending is None else self.response_wait

    def drive(self, before):
        if before["retire"] and before["fetch"]:
            self.discard = before["next_pc"] != before["addr"]
        # Retirement can disappear while the blocked request stays unchanged.
        fields = ("req_valid", "fetch", "write_en", "addr", "size_code", "strb", "wdata", "rsp_ready")
        pins = super().step({k: before[k] for k in fields})
        if pins["rsp_valid"]:
            if self.discard and self.poison:
                pins.update(rsp_error=1, rdata=0xffffffff)
            self.discard = False
        return INPUTS | pins


def schedule(case, pipe, profile, previous=None):
    port = Port(case, profile)
    states = [QUIET | activity for activity in phases(case, pipe)]
    rows = [(INPUTS | {"rst": 1}, states[0], previous or QUIET)]
    for before, after in zip(states, states[1:]):
        while True:
            pins = port.drive(before)
            if before["req_valid"] and not pins["req_ready"]:
                held = QUIET | request(before["addr"], fetch=before["fetch"], write=before["write_en"],
                                       mask=before["strb"], value=before["wdata"])
            elif before["rsp_ready"] and not pins["rsp_valid"]:
                held = before
            else:
                rows.append((pins, after, before))
                break
            rows.append((pins, held, before))
            before = held
    port.finish()
    return rows
