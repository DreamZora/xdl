"""Transaction-level coroutine. All state advances from the sampled handshake."""
from . import OUTPUTS, ROM


class Cache:
    def __init__(self):
        self.lines = {}
        self.process = self._serve()
        self.out = next(self.process)

    def step(self, pins):
        before = self.out
        if pins["rst"]:
            self.__init__()
        else:
            self.out = self.process.send(pins)
        return pins, self.out, before

    @staticmethod
    def _transfer(op, addr, value=0):
        request = dict(m_req_valid=1, m_addr=addr, m_req_data=value,
                       m_fetch=int(op == "F"), m_write_en=int(op == "W"))
        while not (yield _view(**request))["m_req_ready"]:
            pass
        while True:
            reply = yield _view(m_rsp_ready=1)
            if reply["m_rsp_valid"]:
                if reply["m_rsp_error"]:
                    raise OSError("target error")
                return reply["m_rsp_data"]

    def _access(self, pins):
        addr = pins["addr"]
        op = "F" if pins["fetch"] else "W" if pins["write_en"] else "R"
        base, word = addr & ~15, (addr % 16)//4
        bank = (addr//16 ^ addr//64) % 2
        if not (op == "F" and pins["i_on"] and ROM <= addr < ROM+1024):
            return (yield from self._transfer(op, addr, pins["req_data"] if op == "W" else 0))
        slot = op, bank
        if slot not in self.lines or self.lines[slot][0] != base:
            words = []
            for i in range(4):
                words.append((yield from self._transfer(op, base + i*4)))
            self.lines[slot] = base, words
        return self.lines[slot][1][word]

    def _serve(self):
        while True:
            request = yield _view(req_ready=1)
            if not request["req_valid"]:
                continue
            if request["addr"] % 4 or request["fetch"] and request["write_en"]:
                raise ValueError("expected aligned word or instruction read")
            try:
                result = yield from self._access(request)
                reply = _view(rsp_valid=1, rsp_data=0 if request["write_en"] else result)
            except OSError:
                reply = _view(rsp_valid=1, rsp_error=1)
            while not (yield reply)["rsp_ready"]:
                pass


def _view(**signals):
    return dict.fromkeys(OUTPUTS, 0) | signals
