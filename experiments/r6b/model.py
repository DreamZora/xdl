"""Independent cycle reference for the R6b split request/response port.

Drive Core().step(pins) once per rising edge, starting with rst=1. Use the
complete interrupts.local.INPUTS. The return is (pins, post, pre), both
observations under these same inputs. For an attached board, call outputs(pins)
again after updating peripheral lines. It recomputes mip and arbitration
without advancing the clock. Only a sampled handshake can consume a reply.
"""
from ..interrupts import local
from ..interrupts.core import Processor
from ..machine.core import Trap
from ..rv32.contract import BASE, Commit
from ..rv32.core.oracle import request, retirement

IDLE = dict.fromkeys(local.OUTPUTS, 0)
RESPONSE = dict(rsp_ready=1)


class Core(Processor):
    """Reuse architectural execution, register updates and M-mode trap rules."""

    def outputs(self, pins):
        # pending models the live wires, overwritten on every observation,
        # including the one immediately before advancing the coroutine.
        self.pending = pins["meip"] << 11 | pins["msip"] << 3 | pins["mtip"] << 7
        out = IDLE | self.state | {"mip": self.pending}
        if self.arbitrate():
            if self.speculative:
                out.update(self._pins)  # The younger fetch still owns the port.
            out.update(trap=1, interrupt=1, pc=self.boundary)
        else:
            out.update(self._pins)
            if out["csr_read"] and out["insn"] >> 20 == 0x344 and out["rd_we"]:
                out["rd_data"] = self.pending
        return out

    def step(self, pins):
        before = self.outputs(pins)
        super().step(pins)
        return pins, self.outputs(pins), before

    @staticmethod
    def _finish(req, pins, accepted=False):
        if not accepted:
            while not pins["req_ready"]:
                pins = yield req
            pins = yield RESPONSE
        while not pins["rsp_valid"]:
            pins = yield RESPONSE
        return pins["rsp_error"], pins["rdata"]

    def _transfer(self, op, addr, mask=15, data=0):
        req = request(addr, fetch=int(op == "F"), write=int(op == "W"),
                      mask=mask, value=data if op == "W" else 0)
        pins = yield req
        return (yield from self._finish(req, pins))

    def _fetch(self, pc, offered):
        # Exactly one arbitration opportunity per boundary, including when
        # the younger request is stalled or its response is already valid.
        self.speculative = offered is not None
        req, accepted = offered if offered else (request(pc, fetch=1), False)
        self.boundary = pc
        pins = yield RESPONSE if accepted else req
        cause = self.arbitrate()
        self.boundary = None
        if cause:
            pc = self._enter(pc, cause, 0)
            if not offered:
                return pc, None  # Fresh offer suppressed, no traffic to drain.
        response = yield from self._finish(req, pins, accepted)
        if cause or req["addr"] != pc:
            # Even an error is discarded. Refetch the redirected PC without
            # sampling another interrupt at this same instruction boundary.
            response = yield from self._transfer("F", pc)
        return pc, response

    def _run(self):
        regs = [0]*32
        pc, order, offered = BASE, 0, None
        while True:
            pc, reply = yield from self._fetch(pc, offered)
            offered = None
            if reply is None:
                continue
            error, insn = reply
            try:
                if error:
                    insn = 0
                    raise Trap(1, pc)
                target, write, memory, changes, strobes = yield from self._execute(pc, insn, regs)
            except Trap as exc:
                # A local decode/alignment exception spends one execution
                # cycle before entry. A bus error already spent its reply cycle.
                if exc.cause not in (1, 5, 7):
                    yield {}
                yield dict(trap=1, pc=pc, insn=insn)
                pc = self._enter(pc, exc.cause, exc.value)
                continue

            record = retirement(Commit(order, pc, insn, target, write, memory)) | strobes
            if not memory and (insn & 127) not in (0x73, 0x0F) and BASE <= pc < BASE+1020:
                req = request(pc+4, fetch=1)
                record.update({k: v for k, v in req.items() if v})
                pins = yield record
                offered = req, pins["req_ready"]
            else:
                pins = yield record
            if write:
                regs[write[0]] = self.outputs(pins)["rd_data"]
            self.state.update(changes)
            pc, order = target, order + 1
